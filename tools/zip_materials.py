"""Prepare short-lived ZIP reading material for seats that can only read ordinary files."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
from xml.etree import ElementTree
import zipfile

from tools import docreader_mcp as reader


# Bound automatic preparation across both uploaded and local attachments in one turn.
MAX_ARCHIVES = 16
MAX_MEMBERS = 256
MAX_BYTES = 128 * 1024 * 1024
MAX_TEXT_BYTES = 16 * 1024 * 1024
_pdf_lock = threading.Lock()
_upload_name = re.compile(r"uploads/([^/\\:\x00-\x1f`]+\.zip)", re.I)


def _sources(job, workspace):
    uploads = list(job.files or [])
    with job.lock:
        user_events = [e for e in job.events if e.get("kind") == "user"]
    for event in user_events:
        uploads.extend(event.get("zip_uploads") or [])
    # In old meetings the first user event retained the decorated attachments, and
    # job.prompt retained the *undecorated* user message. Only parse the suffix.
    if user_events and "zip_uploads" not in user_events[0]:
        prefix = job.prompt + "\n\n"
        first = user_events[0]["text"]
        if first.startswith(prefix):
            for line in first[len(prefix):].splitlines():
                match = re.fullmatch(r"📎 `(uploads/[^`]+)`", line)
                if match:
                    uploads.append(match[1])
    updir = workspace / "uploads"
    sources = {}
    for filename in uploads:
        match = _upload_name.fullmatch(filename) if isinstance(filename, str) else None
        if match:
            sources[updir / match[1]] = True
    for name in job.opts.get("paths") or []:
        path = Path(name)
        if path.suffix.lower() == ".zip" and path.is_absolute() and not path.is_dir():
            sources.setdefault(path, False)
    return sources


def _member_text(path, suffix, raw):
    if suffix in reader.OOXML:
        # Retain all rows in ordinary workbooks (FFT data often needs > 4,096).
        return reader.ooxml_text(str(path), suffix, max_rows=16384)
    if suffix == ".pdf":
        # PDFium is not thread-safe across documents opened in the same process.
        with _pdf_lock:
            return reader.pdf_text(str(path))
    if suffix == ".xls":
        return reader.xls_text(str(path))
    return reader.decode_text(raw)


def _prepare_archive(source, folder, lines, remaining, handle):
    info = source.lstat()
    if (not stat.S_ISREG(info.st_mode) or source.resolve(strict=True) != source
            or getattr(info, "st_file_attributes", 0) & 0x400 or reader.protected(str(source))):
        raise ValueError("附件路径不可读或已改变")
    if info.st_size > MAX_BYTES:
        raise ValueError("压缩包超过自动准备大小上限")
    with source.open("rb") as opened:
        if not os.path.samestat(info, os.fstat(opened.fileno())) or source.resolve(strict=True) != source:
            raise ValueError("附件路径已改变")
        with zipfile.ZipFile(opened) as archive:
            entries = archive.infolist()
            for seq, entry in enumerate(entries):
                if handle.cancelled:
                    return
                if seq >= MAX_MEMBERS:
                    lines.append(f"已达自动预览上限，另有 {len(entries) - seq} 个条目。")
                    break
                if entry.is_dir():
                    continue
                item = f"- 条目 {seq + 1}"
                try:
                    name = reader.zip_member_name(entry)
                    suffix = Path(name).suffix.lower()
                    item = f"- {name!r}"
                    if suffix not in reader.TEXT_EXTS | reader.IMAGE_EXTS | reader.OOXML | {".pdf", ".xls"}:
                        lines.append(item + "：此格式仅列目录")
                        continue
                    if entry.file_size > remaining[0]:
                        lines.append(item + "：超出本轮自动准备大小上限")
                        continue
                    remaining[0] -= entry.file_size
                    raw = reader.zip_member_bytes(archive, entry)
                    # Archive names are labels only. Use generated names for disk
                    # paths; source code/scripts are materialized only as .txt.
                    original = folder / f"original-{seq:03d}{suffix}"
                    if suffix not in reader.TEXT_EXTS:
                        original.write_bytes(raw)
                        item += f"；原件 `{folder.name}/{original.name}`"
                    if suffix not in reader.IMAGE_EXTS:
                        text = _member_text(original, suffix, raw)
                        content = text.encode("utf-8")
                        limit = min(MAX_TEXT_BYTES, remaining[1])
                        if len(content) > limit:
                            content = content[:limit].decode("utf-8", "ignore").encode("utf-8")
                            item += "；正文达到预览大小上限"
                        if content:
                            output = folder / f"text-{seq:03d}.txt"
                            output.write_bytes(content)
                            remaining[1] -= len(content)
                            item += f"；正文 `{folder.name}/{output.name}`"
                    lines.append(item)
                except (reader.ReadError, OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile,
                        ElementTree.ParseError, subprocess.SubprocessError) as err:
                    lines.append(f"{item}；无法生成预览：{err}")


@contextmanager
def prepare_zip_materials(job, workspace):
    """Grant only generated folders. Release them after all participants finish."""
    workspace = Path(workspace).resolve()
    sources = _sources(job, workspace)
    with ExitStack() as stack:
        roots = {}
        remaining = [MAX_BYTES, MAX_BYTES]
        for seq, (source, uploaded) in enumerate(sources.items()):
            if job.handle.cancelled:
                break
            if uploaded not in roots:
                parent = workspace if uploaded else None
                root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=parent, prefix=".roundtable-zip-"))).resolve()
                roots[uploaded] = (root, ["# ZIP 附件索引", "下列路径相对于本索引。正文为 UTF-8；原件保留 PDF 页面、表格或图像。"])
            root, lines = roots[uploaded]
            if seq >= MAX_ARCHIVES:
                lines.append(f"另有 {len(sources) - seq} 份压缩包超出本轮自动准备数量上限。")
                break
            lines.append(f"\n## {source.name!r}")
            folder = root / f"archive-{seq:03d}"
            folder.mkdir()
            try:
                _prepare_archive(source, folder, lines, remaining, job.handle)
            except (reader.ReadError, OSError, ValueError, zipfile.BadZipFile) as err:
                lines.append(f"未能读取压缩包：{err}")
        for root, lines in roots.values():
            (root / "INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        yield [str(root) for root, _ in roots.values()]

