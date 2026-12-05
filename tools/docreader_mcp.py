"""只读的“读任意文件”工具（MCP 服务，给 Claude Code 用）。

为什么需要：Claude 在只读模式下（比如当审查者）只有读文件工具、没有命令行。它的读文件工具能读文本、图片、PDF，
但读不了 Word / Excel / PowerPoint（其实是压缩包）、视频、压缩包等；Codex、Gemini 能在沙箱里跑小脚本解开，Claude 不行。
这个工具把这些文件转成 Claude 能看的文字或图片——只读：不会修改、移动或删除任何文件，也不能跑任意命令。

能读：
- Word / Excel / PowerPoint（.docx .xlsx .pptx 等）：直接解析成文字，表格保留成 | 分隔；
  旧 .xls：用 xlrd 提取单元格的已存值；旧 .doc、.ppt 及无法解析的 .xls 提示转换为对应新格式
- PDF：用 Poppler 的 pdftotext 取文字，没有时用 pypdfium2（扫描版没有文字时，请用 Read 工具看页面）
- 图片：缩放后直接作为图片返回
- 视频：基本信息 + 均匀抽取的几帧画面（需要 ffmpeg；没有时只给基本信息并说明怎么装）
- 音频：基本信息
- 压缩包（.zip）：列出成员，用 member 选择文档、图片或文本，直接读取内容
- 文本、代码、数据文件：按编码自动识别
- 其他任何文件：大小、类型和其中能认出的文字片段

安全：只允许读环境变量 ROUNDTABLE_DOC_ROOTS（用 os.pathsep 分隔）里的文件夹及其子目录——也就是这一轮 Claude 本来就能读的
共享工作区、它的项目文件夹和用户指定的路径。文档读取不会启动 Office。
通过标准输入输出说 MCP（JSON-RPC，一行一条消息）。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import PureWindowsPath
import xml.etree.ElementTree as ET

MAX_DEFAULT = 60000
ZIP_MEMBER_LIMIT = 64 * 1024 * 1024
OFFICE_EXPANDED_LIMIT = 128 * 1024 * 1024
OFFICE_ENTRY_LIMIT = 10000
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
TEXT_EXTS = {".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".log", ".py", ".js", ".ts", ".css", ".html", ".htm", ".xml",
             ".tex", ".bib", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".bat", ".ps1", ".sh", ".c", ".h", ".cpp", ".cs",
             ".java", ".go", ".rs", ".sql", ".m", ".r", ".rtf", ".srt", ".vtt"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".ico"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".3gp", ".ts"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".opus"}
OOXML = {".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm"}



class ReadError(Exception):
    pass


# ---------------- 范围 ----------------
def roots():
    if "ROUNDTABLE_DOC_ROOTS_JSON" in os.environ:
        paths = json.loads(os.environ["ROUNDTABLE_DOC_ROOTS_JSON"])
        if not isinstance(paths, list) or not all(isinstance(p, str) and os.path.isabs(p) for p in paths):
            raise ValueError("附件读取范围无效")
        return [canonical(p) for p in paths]
    return [os.path.normcase(os.path.realpath(p)) for p in os.environ.get("ROUNDTABLE_DOC_ROOTS", "").split(os.pathsep) if p.strip()]


# Credential filenames only. Neither the rule builder nor the hook opens these files.
CREDENTIAL_PATHS = (".claude.json", ".claude/.credentials.json", ".codex/auth.json",
                    ".gemini/oauth_creds.json", ".ssh/**", ".dsh/.credentials.yaml",
                    ".dsh/*auth*", ".dsh/*token*", ".dsh/**/*auth*", ".dsh/**/*token*",
                    ".aws/**", ".azure/**", ".kube/config", ".docker/config.json", ".git-credentials",
                    ".npmrc", ".netrc", "_netrc", ".config/gh/hosts.yml")


def canonical(path):
    return os.path.normcase(os.path.realpath(os.path.expanduser(path)))


def within(path, root):
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def protected(path, recursive=False):
    from fnmatch import fnmatchcase
    home = canonical("~")
    rp = canonical(path)
    # Search tools may start at a directory containing a protected file.
    if recursive and within(home, rp):
        return True
    if not within(rp, home):
        return False
    relative = os.path.relpath(rp, home).replace(os.sep, "/")
    for pattern in CREDENTIAL_PATHS:
        if fnmatchcase(relative, pattern):
            return True
        if recursive:
            static = pattern.split("*", 1)[0].rstrip("/")
            root = canonical(os.path.join(home, static))
            if within(root, rp) or ("*" in pattern and within(rp, root)):
                return True
    return relative == ".ssh"


# 只读模式下 Claude 能跑的命令：只有下面这些只读的 git 子命令（看提交历史、已跟踪文件、改动）
GIT_READ_SUBCOMMANDS = {"log", "show", "status", "diff", "ls-files", "ls-tree", "rev-parse", "rev-list",
                        "cat-file", "blame", "grep", "shortlog", "describe", "count-objects", "whatchanged"}
# 会写文件、调外部程序或读仓库外文件的选项（按前缀匹配）
GIT_BLOCKED_OPTIONS = ("--output", "--no-index", "--contents", "--ext-diff", "--textconv", "--open-files-in-pager",
                       "-O", "--exec", "--upload-pack", "--receive-pack", "--git-dir", "--work-tree", "--config-env",
                       "--batch-command")
# 管道、重定向、串联、变量和子命令展开、换行（Bash 和 PowerShell 都算上）
SHELL_META = re.compile(r"[;&|<>`$()\r\n]")


def check_git_command(command, cwd, read_roots=None):
    """只放行一条只读 git 命令：不能串联 / 重定向 / 展开，子命令在白名单里，不带会写文件或读仓库外文件的选项，
    也不能指向登录凭据。"""
    if not isinstance(command, str) or SHELL_META.search(command):
        return False
    try:
        words = [w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"" else w
                 for w in shlex.split(command, posix=False)]
    except ValueError:
        return False
    if not words or words[0].lower() not in ("git", "git.exe"):
        return False
    i, where = 1, cwd
    while i < len(words) and words[i].startswith("-"):
        opt = words[i]
        if opt in ("--no-pager", "-P"):
            i += 1
        elif opt == "-C" and i + 1 < len(words):
            where = os.path.join(where, os.path.expanduser(words[i + 1]))
            if protected(where, recursive=True):
                return False
            i += 2
        else:
            return False   # 其他全局选项（-c、--git-dir、--exec-path……）一律不放行
    if i >= len(words) or words[i] not in GIT_READ_SUBCOMMANDS:
        return False
    if read_roots is not None:
        # A git command in an allowed subdirectory could otherwise walk up to an unauthorized repository.
        repo = canonical(where)
        while any(within(repo, root) for root in read_roots) and not protected(repo, recursive=True):
            if os.path.exists(os.path.join(repo, ".git")):
                break
            parent = os.path.dirname(repo)
            if repo == parent:
                return False
            repo = parent
        else:
            return False
    # 路径参数只在仓库内生效（pathspec / 提交:路径），读仓库外文件的 --no-index、--contents 已在上面拦掉
    return not any(w.startswith(GIT_BLOCKED_OPTIONS) for w in words[i + 1:])


def check_claude_tool(event, write_root=None):
    name, args = event["tool_name"], event["tool_input"]
    cwd = event.get("cwd") or os.getcwd()
    scope = roots() or [canonical(cwd)]
    def readable(path, recursive=False):
        return any(within(canonical(path), root) for root in scope) and not protected(path, recursive)
    if name in ("Bash", "PowerShell") and not write_root:
        return check_git_command(args.get("command"), cwd, scope)
    if write_root:
        target = args.get("notebook_path") if name == "NotebookEdit" else args.get("file_path")
        if not target:
            return False
        if write_root == "--write-scoped-files":
            write_roots = json.loads(os.environ.get("ROUNDTABLE_WRITE_ROOTS_JSON", "[]"))
            if not isinstance(write_roots, list) or not all(isinstance(r, str) and os.path.isabs(r) for r in write_roots):
                return False
        else:
            write_roots = [write_root]
        return any(within(canonical(os.path.join(cwd, target)), canonical(r)) for r in write_roots)
    if name == "Read":
        path = args.get("file_path")
        return bool(path and readable(os.path.join(cwd, os.path.expanduser(path))))
    base = os.path.join(cwd, os.path.expanduser(args.get("path") or "."))
    if name == "Glob":
        query = args.get("pattern") or "*"
        if ".." in re.split(r"[/\\]", query):
            return False
        pattern = os.path.join(base, os.path.expanduser(query))
        prefix = re.split(r"[*?\[]", pattern, maxsplit=1)[0]
        if prefix == pattern:
            return readable(prefix)
        base = os.path.dirname(prefix)
    return readable(base, recursive=True)


def run_claude_hook(write_root=None):
    raw = b""
    try:
        raw = sys.stdin.buffer.read()
        ok = check_claude_tool(json.loads(raw), write_root)
    except (ValueError, KeyError, TypeError, OSError):
        ok = False
    if not ok:
        try:
            shell = json.loads(raw).get("tool_name") in ("Bash", "PowerShell")
        except Exception:
            shell = False
        msg = ("圆桌只读模式下只能运行单条只读 git 命令（log、show、status、diff、ls-files 等），不能串联、重定向或写文件。"
               if shell else "圆桌限制了此工具的文件范围。")
        sys.stderr.buffer.write((msg + "\n").encode("utf-8"))
        raise SystemExit(2)


def allowed(path):
    rp = os.path.normcase(os.path.realpath(path))
    if protected(rp):
        return False
    for r in roots():
        try:
            if os.path.commonpath([rp, r]) == r:
                return True
        except ValueError:   # 不同盘符
            continue
    return False


# ---------------- Office（新格式） ----------------
def _w(tag):
    return "{%s}%s" % (NS["w"], tag)


def docx_text(z):
    def para(p):
        out = []
        for node in p.iter():
            if node.tag == _w("t") and node.text:
                out.append(node.text)
            elif node.tag == _w("tab"):
                out.append("\t")
            elif node.tag in (_w("br"), _w("cr")):
                out.append("\n")
        return "".join(out)

    def block(el, lines):
        for child in el:
            if child.tag == _w("p"):
                style = child.find("w:pPr/w:pStyle", NS)
                text = para(child)
                val = style.get(_w("val"), "") if style is not None else ""
                m = re.search(r"(?i)(?:heading|見出し|标题)\s*(\d)", val)
                lines.append(("#" * int(m.group(1)) + " " + text) if m and text.strip() else text)
            elif child.tag == _w("tbl"):
                for tr in child.findall("w:tr", NS):
                    cells = []
                    for tc in tr.findall("w:tc", NS):
                        inner = []
                        block(tc, inner)
                        cells.append(" ".join(x for x in inner if x).replace("|", "\\|"))
                    lines.append("| " + " | ".join(cells) + " |")
                lines.append("")
            elif child.tag == _w("sdt"):
                content = child.find("w:sdtContent", NS)
                if content is not None:
                    block(content, lines)

    lines = []
    body = ET.fromstring(z.read("word/document.xml")).find("w:body", NS)
    if body is not None:
        block(body, lines)
    for extra, title in (("word/footnotes.xml", "脚注"), ("word/endnotes.xml", "尾注")):
        if extra in z.namelist():
            notes = ["".join(t.text or "" for t in n.iter(_w("t"))) for n in ET.fromstring(z.read(extra))]
            notes = [n for n in notes if n.strip()]
            if notes:
                lines += ["", f"## {title}"] + notes
    images = [n for n in z.namelist() if n.startswith("word/media/")]
    if images:
        lines += ["", f"（文档里有 {len(images)} 张图片，这里只给出文字）"]
    return "\n".join(lines)


def _col_index(ref):
    m = re.match(r"[A-Z]+", ref or "")
    if m and (len(m[0]) > 3 or (len(m[0]) == 3 and m[0] > "XFD")):
        raise ReadError("工作表列号超出 Excel 的有效范围")
    n = 0
    for ch in (m.group(0) if m else ""):
        n = n * 26 + ord(ch) - 64
    return max(n - 1, 0)


def xlsx_text(z, max_rows=2000):
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("s:si", NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["s"])))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in z.namelist():
        for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
            rels[rel.get("Id")] = rel.get("Target")
    out, used = [], 0
    for sheet in wb.findall("s:sheets/s:sheet", NS):
        target = rels.get(sheet.get("{%s}id" % NS["r"]), "")
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        if path not in z.namelist():
            continue
        out.append(f"## 工作表：{sheet.get('name')}")
        rows = ET.fromstring(z.read(path)).findall("s:sheetData/s:row", NS)
        for row in rows[:max_rows]:
            cells = {}
            for c in row.findall("s:c", NS):
                t, v = c.get("t"), c.find("s:v", NS)
                if t == "s" and v is not None and v.text and v.text.isdigit():
                    val = shared[int(v.text)] if int(v.text) < len(shared) else ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["s"]))
                else:
                    val = v.text if v is not None and v.text is not None else ""
                    f = c.find("s:f", NS)
                    if f is not None and f.text:
                        val = f"{val}（={f.text}）" if val else f"={f.text}"
                cells[_col_index(c.get("r"))] = val
            if cells:
                used += sum(len(value) for value in cells.values()) + max(cells) + 1
                if used > 16 * 1024 * 1024:
                    out.append("……（工作表文字达到读取上限，后续行未显示）")
                    return "\n".join(out)
                out.append("\t".join(cells.get(i, "") for i in range(max(cells) + 1)))
        if len(rows) > max_rows:
            out.append(f"……（共 {len(rows)} 行，只显示前 {max_rows} 行）")
        out.append("")
    return "\n".join(out)


def pptx_text(z):
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    out = []
    for i, name in enumerate(slides, 1):
        paras = ["".join(t.text or "" for t in p.iter("{%s}t" % NS["a"])) for p in ET.fromstring(z.read(name)).iter("{%s}p" % NS["a"])]
        out.append(f"## 第 {i} 页")
        out += [p for p in paras if p.strip()]
        notes = name.replace("slides/slide", "notesSlides/notesSlide")
        if notes in z.namelist():
            nt = ["".join(t.text or "" for t in p.iter("{%s}t" % NS["a"])) for p in ET.fromstring(z.read(notes)).iter("{%s}p" % NS["a"])]
            nt = [x for x in nt if x.strip() and not x.strip().isdigit()]
            if nt:
                out += ["（备注）"] + nt
        out.append("")
    return "\n".join(out)


def ooxml_text(path, ext, *, max_rows=2000):
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if len(infos) > OFFICE_ENTRY_LIMIT or sum(i.file_size for i in infos) > OFFICE_EXPANDED_LIMIT:
            raise ReadError("Office 文档内部文件数量或展开大小超过读取上限")
        if ext.startswith(".doc"):
            return docx_text(z)
        if ext.startswith(".xls"):
            return xlsx_text(z, max_rows=max_rows)
        return pptx_text(z)


# ---------------- 旧 Excel（二进制工作表，只读已存值） ----------------
def xls_text(path):
    hint = "无法解析这个旧版 .xls 工作簿，请先将它转换为 .xlsx，再重新添加附件。"
    try:
        import xlrd
    except ImportError:
        raise ReadError("当前安装缺少 xlrd 解析器。" + hint) from None

    out = []
    try:
        # xlrd 只解析工作表数据，忽略宏和嵌入对象。诊断输出不得进入 MCP 标准输出。
        with open(os.devnull, "w") as log, xlrd.open_workbook(path, on_demand=True, logfile=log) as book:
            for i, name in enumerate(book.sheet_names()):
                sheet = book.sheet_by_index(i)
                out.append(f"## 工作表：{name}")
                for row in range(min(sheet.nrows, 2000)):
                    out.append("\t".join(str(value) for value in sheet.row_values(row)))
                if sheet.nrows > 2000:
                    out.append(f"……（共 {sheet.nrows} 行，只显示前 2000 行）")
                out.append("")
                book.unload_sheet(i)
    except Exception as exc:
        # 损坏文件、加密文件和不支持的 BIFF 版本都给出同一个转换入口。
        raise ReadError(hint) from exc
    return "\n".join(out)


# ---------------- PDF / 文本 / 其他 ----------------
def find_tool(name):
    return shutil.which(name) or shutil.which(name + ".exe")


def pdf_text_pdfium(path):
    """没有 pdftotext 时的备用办法：pypdfium2（pip 包，自带 PDF 引擎）。"""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise ReadError("这台电脑没有 pdftotext，也没装 pypdfium2（python -m pip install pypdfium2）；PDF 请直接用 Read 工具读取")
    doc = pdfium.PdfDocument(path)
    try:
        pages = []
        for i in range(len(doc)):
            page = doc[i]
            tp = page.get_textpage()
            pages.append(tp.get_text_range())
            tp.close()
            page.close()
    finally:
        doc.close()
    if not "".join(pages).strip():
        raise ReadError("这个 PDF 没有可提取的文字（可能是扫描件）；请用 Read 工具直接看页面")
    return "\n".join(f"## 第 {i} 页\n{p.strip()}" for i, p in enumerate(pages, 1) if p.strip())


def pdf_text(path):
    exe = find_tool("pdftotext")
    if not exe:
        return pdf_text_pdfium(path)
    r = subprocess.run([exe, "-layout", "-enc", "UTF-8", path, "-"], capture_output=True, timeout=120, creationflags=CREATE_NO_WINDOW)
    text = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        raise ReadError("pdftotext 读取失败：" + r.stderr.decode("utf-8", "replace")[-300:])
    if not text.strip():
        raise ReadError("这个 PDF 没有可提取的文字（可能是扫描件）；请用 Read 工具直接看页面")
    pages = text.split("\f")
    return "\n".join(f"## 第 {i} 页\n{p.strip()}" for i, p in enumerate(pages, 1) if p.strip())


def decode_text(raw):
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "gb18030", "shift_jis"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def zip_member_name(info):
    name = info.orig_filename
    if info.flag_bits & 0x800:
        return name.replace("\\", "/")
    raw = name.encode("cp437")
    # Some Windows archivers put the actual UTF-8 name in the Unicode Path extra field.
    extra = info.extra
    while len(extra) >= 4:
        tag, size = struct.unpack_from("<HH", extra)
        data, extra = extra[4:4 + size], extra[4 + size:]
        if (tag == 0x7075 and len(data) == size and size >= 5 and data[0] == 1
                and int.from_bytes(data[1:5], "little") == zlib.crc32(raw)):
            try:
                return data[5:].decode("utf-8").replace("\\", "/")
            except UnicodeDecodeError:
                pass
    if name.isascii():
        return name.replace("\\", "/")
    try:
        return raw.decode("utf-8").replace("\\", "/")
    except UnicodeDecodeError:
        pass
    # Unflagged legacy names have no authoritative code page. Prefer a Japanese
    # reading when kana are present; retain the previous GBK fallback otherwise.
    try:
        japanese = raw.decode("cp932")
    except UnicodeDecodeError:
        japanese = ""
    if re.search(r"[ぁ-ゖァ-ヺ]", japanese):
        name = japanese
    else:
        for encoding in ("gbk", "cp932"):
            try:
                name = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    return name.replace("\\", "/")


def zip_member_bytes(archive, info):
    """Return one regular member, never interpreting its name as a host path."""
    name = zip_member_name(info)
    if (info.is_dir() or PureWindowsPath(name).drive or name.startswith("/") or ".." in name.split("/")
            or ":" in name or any(ord(c) < 32 for c in name)
            or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)):
        raise ReadError("只能读取压缩包内的普通文件")
    if info.flag_bits & 1:
        raise ReadError("不支持加密的压缩包成员")
    if info.file_size > ZIP_MEMBER_LIMIT:
        raise ReadError("压缩包成员超过单文件读取上限")
    try:
        with archive.open(info) as stream:
            data = stream.read(ZIP_MEMBER_LIMIT + 1)
    except (RuntimeError, EOFError, zlib.error, zipfile.BadZipFile) as exc:
        raise ReadError("成员数据损坏或压缩方式不受支持") from exc
    if len(data) != info.file_size or len(data) > ZIP_MEMBER_LIMIT:
        raise ReadError("压缩包成员大小不符或超过读取上限")
    return data


def zip_listing(path):
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        lines = [f"压缩包里共 {len(infos)} 项："]
        for i in infos[:2000]:
            lines.append(f"{zip_member_name(i)}\t{i.file_size} 字节")
        if len(infos) > 2000:
            lines.append("仅列出前 2000 项。")
        return "\n".join(lines) + "\n（读取包内文档时，使用同一 path 并将完整成员路径传给 member。）"


def read_zip_member(path, member, offset, max_chars):
    if not isinstance(member, str) or not member:
        raise ReadError("member 需要填写压缩包列表中的完整文件名")
    with zipfile.ZipFile(path) as z:
        matches = [item for item in z.infolist() if zip_member_name(item) == member]
        if not matches:
            raise ReadError("压缩包中找不到该成员，请使用列表中的完整路径")
        if len(matches) != 1:
            raise ReadError("压缩包内存在重名成员，无法唯一选定")
        ext = os.path.splitext(member)[1].lower()
        if ext not in OOXML | IMAGE_EXTS | TEXT_EXTS | {".xls", ".pdf"}:
            raise ReadError(f"不支持直接预览该类型的压缩包成员：{ext or '无扩展名'}")
        data = zip_member_bytes(z, matches[0])
    if ext in TEXT_EXTS:
        return page(decode_text(data), member, offset, max_chars)
    # External readers take paths. Use a generated basename under a private
    # temporary directory; member names only identify entries in the archive.
    with tempfile.TemporaryDirectory(prefix="roundtable-member-") as temp:
        local = os.path.join(temp, "document" + ext)
        with open(local, "wb") as f:
            f.write(data)
        return _read_file(local, offset, max_chars, label=member, xlsx_rows=10000)


def strings_preview(path, limit=4000):
    with open(path, "rb") as f:
        raw = f.read(4 * 1024 * 1024)
    parts = re.findall(rb"[\x20-\x7e]{6,}", raw)
    try:
        parts += [s.encode("utf-8") for s in re.findall(r"[぀-ヿ一-鿿][぀-ヿ一-鿿\w，。、]{3,}", raw.decode("utf-8", "ignore"))]
    except Exception:
        pass
    text = "\n".join(p.decode("utf-8", "replace") for p in parts)
    return text[:limit]


# ---------------- 图片 / 视频 / 音频 ----------------
def image_content(data, mime="image/jpeg", max_side=1568):
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.thumbnail((max_side, max_side))
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        data, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        pass
    return {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime}


def ffmpeg_exe():
    exe = os.environ.get("ROUNDTABLE_FFMPEG") or find_tool("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def shell_media_info(path):
    """没有 ffmpeg 时，用 Windows 自带的文件属性取时长、分辨率等。"""
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        try:
            folder = win32com.client.Dispatch("Shell.Application").Namespace(os.path.dirname(path))
            item = folder.ParseName(os.path.basename(path))
            info = {}
            for key, label in (("System.Media.Duration", "时长"), ("System.Video.FrameWidth", "宽"), ("System.Video.FrameHeight", "高"),
                               ("System.Video.FrameRate", "帧率×1000"), ("System.Audio.EncodingBitrate", "音频码率"),
                               ("System.Title", "标题"), ("System.Media.SubTitle", "副标题")):
                v = item.ExtendedProperty(key)
                if v not in (None, ""):
                    if key == "System.Media.Duration":
                        v = f"{int(v) / 1e7:.1f} 秒"
                    info[label] = v
            return info
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return {}


def video_content(path, frames=6):
    exe = ffmpeg_exe()
    size = os.path.getsize(path)
    if not exe:
        info = shell_media_info(path)
        text = (f"[{os.path.basename(path)}] 视频，{size} 字节\n" +
                "\n".join(f"{k}：{v}" for k, v in info.items()) +
                "\n\n这台电脑没有 ffmpeg，看不了画面。请告诉用户：在终端运行 python -m pip install imageio-ffmpeg 之后就能抽帧查看。")
        return [{"type": "text", "text": text}]
    probe = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
    meta = probe.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", meta)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    lines = [l.strip() for l in meta.splitlines() if re.search(r"Duration|Stream #", l)]
    frames = max(1, min(int(frames or 6), 12))
    content = [{"type": "text", "text": f"[{os.path.basename(path)}] 视频，{size} 字节，时长约 {duration:.1f} 秒\n" + "\n".join(lines) +
                f"\n\n下面是均匀抽取的 {frames} 帧（标出了时间点）："}]
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(frames):
            t = duration * (i + 0.5) / frames if duration else i
            out = os.path.join(tmp, f"f{i}.jpg")
            subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                            "-vf", "scale='min(1024,iw)':-2", "-q:v", "4", out], capture_output=True, timeout=60,
                           creationflags=CREATE_NO_WINDOW)
            if os.path.exists(out):
                content.append({"type": "text", "text": f"第 {i + 1} 帧，约 {t:.1f} 秒处"})
                with open(out, "rb") as f:
                    content.append(image_content(f.read(), max_side=1024))
    return content


def audio_content(path):
    exe = ffmpeg_exe()
    text = f"[{os.path.basename(path)}] 音频，{os.path.getsize(path)} 字节\n"
    if exe:
        meta = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, timeout=60,
                              creationflags=CREATE_NO_WINDOW).stderr.decode("utf-8", "replace")
        text += "\n".join(l.strip() for l in meta.splitlines() if re.search(r"Duration|Stream #|title|artist|album", l, re.I))
    else:
        text += "\n".join(f"{k}：{v}" for k, v in shell_media_info(path).items())
    return [{"type": "text", "text": text + "\n（这里没有语音转文字，只给出基本信息）"}]


# ---------------- 入口 ----------------
def page(text, path, offset, max_chars):
    total = len(text)
    offset = max(0, int(offset or 0))
    max_chars = max(1000, min(int(max_chars or MAX_DEFAULT), 200000))
    part = text[offset:offset + max_chars]
    head = f"[{os.path.basename(path)}] 共 {total} 字，本次第 {offset}–{offset + len(part)} 字"
    if offset + len(part) < total:
        head += f"；还有后续，用 offset={offset + len(part)} 继续读"
    return [{"type": "text", "text": head + "\n\n" + part}]


def read_any(path, offset=0, max_chars=MAX_DEFAULT, frames=6, member=None):
    """返回 MCP 内容列表（文字和 / 或图片）。"""
    path = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    if path.lower().startswith("file:///"):
        path = path[8:]
    if not os.path.isabs(path):
        path = os.path.join(roots()[0] if roots() else os.getcwd(), path)
    path = os.path.normpath(path)
    if not allowed(path):
        raise ReadError(f"这个位置不在本轮允许读取的文件夹里：{path}")
    if not os.path.exists(path):
        raise ReadError(f"找不到：{path}")
    if member is not None:
        if not os.path.isfile(path) or not zipfile.is_zipfile(path):
            raise ReadError("member 只能用于 ZIP 压缩包")
        return read_zip_member(path, member, offset, max_chars)
    if os.path.isdir(path):
        entries = sorted(e for e in os.listdir(path) if not protected(os.path.join(path, e)))
        lines = [f"{'📁' if os.path.isdir(os.path.join(path, e)) else '📄'} {e}" for e in entries[:2000]]
        return page(f"文件夹 {path} 里共 {len(entries)} 项：\n" + "\n".join(lines), path, offset, max_chars)
    return _read_file(path, offset, max_chars, frames)


def _read_file(path, offset=0, max_chars=MAX_DEFAULT, frames=6, *, label=None, xlsx_rows=2000):
    label = label or path
    ext = os.path.splitext(path)[1].lower()
    if ext in OOXML:
        return page(ooxml_text(path, ext, max_rows=xlsx_rows), label, offset, max_chars)
    if ext == ".xls":
        return page(xls_text(path), label, offset, max_chars)
    if ext in (".doc", ".ppt"):
        raise ReadError(f"请先将旧版 {ext} 文件转换为 {ext}x，再重新添加附件。")
    if ext == ".pdf":
        return page(pdf_text(path), label, offset, max_chars)
    if ext in IMAGE_EXTS:
        with open(path, "rb") as f:
            data = f.read()
        return [{"type": "text", "text": f"[{os.path.basename(label)}] 图片，{len(data)} 字节"}, image_content(data)]
    if ext in VIDEO_EXTS:
        return video_content(path, frames)
    if ext in AUDIO_EXTS:
        return audio_content(path)
    if ext in (".zip",) or (ext in (".jar", ".apk", ".whl") and zipfile.is_zipfile(path)):
        return page(zip_listing(path), path, offset, max_chars)
    with open(path, "rb") as f:
        head = f.read(8192)
    if ext in TEXT_EXTS or (head and b"\x00" not in head):
        with open(path, "rb") as f:
            return page(decode_text(f.read(20 * 1024 * 1024)), label, offset, max_chars)
    if zipfile.is_zipfile(path):
        return page(zip_listing(path), path, offset, max_chars)
    size = os.path.getsize(path)
    return [{"type": "text", "text": f"[{os.path.basename(path)}] 二进制文件（{ext or '无扩展名'}），{size} 字节，没有专门的读取方式。"
                                     f"\n其中能认出的文字片段：\n{strings_preview(path) or '（没有）'}"}]


TOOL = {
    "name": "read_any_file",
    "description": ("只读地读取任意文件，转成你能看的文字或图片：Word / Excel / PowerPoint（新格式及旧版 .xls；.doc 和 .ppt 请先转换）、PDF、图片、"
                    "视频（基本信息 + 抽取几帧画面）、音频（基本信息）、ZIP（列目录，用 member 读取包内文档、图片和文本）、文本和代码，以及其他二进制文件的基本信息。"
                    "也可以传文件夹路径列出内容。不会修改任何文件。长文档分段读：结果开头会写还有多少、下一段的 offset。"),
    "inputSchema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件或文件夹的完整路径（相对路径按共享工作区算）"},
            "member": {"type": "string", "description": "ZIP 内的完整成员路径，原样使用列表中的名称；不填时列目录"},
            "offset": {"type": "integer", "description": "文字从第几个字开始（分段读长文档用），默认 0"},
            "max_chars": {"type": "integer", "description": "这次最多返回多少字，默认 60000"},
            "frames": {"type": "integer", "description": "视频抽几帧（1–12），默认 6"},
        },
        "required": ["path"],
    },
}


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None   # 通知（比如 notifications/initialized），不用回复
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or "2024-11-05"
        result = {"protocolVersion": ver, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "roundtable_files", "version": "1.0.0"}}
    elif method == "tools/list":
        result = {"tools": [TOOL]}
    elif method == "tools/call":
        params = msg.get("params") or {}
        if params.get("name") != TOOL["name"]:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "未知工具"}}
        a = params.get("arguments") or {}
        try:
            result = {"content": read_any(a.get("path", ""), a.get("offset", 0), a.get("max_chars", MAX_DEFAULT), a.get("frames", 6), a.get("member"))}
        except (ReadError, OSError, RuntimeError, EOFError, zlib.error, zipfile.BadZipFile, ET.ParseError,
                KeyError, ValueError, subprocess.SubprocessError) as e:
            result = {"content": [{"type": "text", "text": f"读取失败：{e}"}], "isError": True}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"不支持的方法：{method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    # 直接用 0 / 1 号句柄：用 pythonw 启动（不弹黑窗口）时 sys.stdin / sys.stdout 可能是 None，但管道句柄是好的
    stdin = open(0, "r", encoding="utf-8", closefd=False)
    stdout = open(1, "w", encoding="utf-8", closefd=False, newline="\n")
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle(msg)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--claude-hook"]:
        run_claude_hook(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        main()
