"""按公开清单制作独立源码预览，或用指定提交制作安装 ZIP。"""
import argparse
import hashlib
import io
import json
import ntpath
from pathlib import Path, PurePosixPath, PureWindowsPath
import os
import re
import stat
import subprocess
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
LIST = "PUBLIC_FILES.txt"
PRIVATE_ROOTS = {".git", "app", "backups", "config.json", "data", "dist", "manifest.txt",
                 "plugins", "progress.md", "uploads", "workspace", "worktrees"}
PRIVATE_ROOTS.update(brand + agent for brand in ("圆桌", "三方会谈")
                     for agent in ("claude", "codex", "gemini", "deepseek"))


def reserved_part(part):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def public_paths(raw):
    paths = raw.decode("utf-8-sig").splitlines()
    seen = set()
    for name in paths:
        path = PurePosixPath(name)
        key = name.casefold()
        parts = key.split("/")
        if (not name or str(path) != name or path.is_absolute() or PureWindowsPath(name).drive
                or any(c in name for c in '\\:*?"<>|') or any(ord(c) < 32 for c in name)
                or any(p in (".", "..", ".git", ".venv", ".vscode", "__pycache__") or p.endswith((" ", "."))
                       or reserved_part(p) for p in parts)
                or parts[0] in PRIVATE_ROOTS or parts[0].startswith(".env")
                or re.fullmatch(r"sessions.*\.json", parts[0])
                or key == "static/gpt.ico" or key.endswith((".exe", ".dll", ".lnk", ".pyc", ".log"))
                or key in seen):
            raise ValueError(f"公开清单包含不适用的路径或重复项：{name!r}")
        seen.add(key)
    if LIST not in paths:
        raise ValueError("公开清单必须包含自身")
    return paths


def windows_bytes(name, data):
    if name.lower().endswith((".bat", ".cmd", ".ps1")):
        return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


def checked_file(root, name):
    current = root
    for part in PurePosixPath(name).parts:
        current = current / part
        entry = current.lstat()
        if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"清单项经过链接：{name}")
    if not current.is_file():
        raise ValueError(f"缺少程序文件：{name}")
    return current


def new_output(root, dest):
    dest = Path(dest).absolute()
    # 拒绝输出到安装目录、其任何子目录或已有文件/链接。
    if root in (dest.resolve(), *dest.resolve().parents) or os.path.lexists(dest):
        raise ValueError("请选择原仓之外尚不存在的输出路径")
    if not dest.parent.is_dir():
        raise ValueError("输出位置的父目录不存在")
    return dest


def preview(root, dest):
    dest = new_output(root, dest)
    paths = public_paths(checked_file(root, LIST).read_bytes())
    with tempfile.TemporaryDirectory(prefix=".roundtable-preview-", dir=dest.parent) as temp:
        tree = Path(temp) / "source"
        for name in paths:
            data = checked_file(root, name).read_bytes()
            target = tree / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(windows_bytes(name, data))
        tree.rename(dest)
    return len(paths)


def verify_preview(root, dest):
    """核对准备交给读者的目录，包括未在清单中列出的隐藏文件。"""
    dest = Path(dest)
    info = dest.lstat()
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("请选择普通的源码预览目录")
    paths = public_paths(checked_file(root, LIST).read_bytes())
    expected_entries = {}
    for name in paths:
        rel = Path(name)
        while rel != Path("."):
            expected_entries.setdefault(rel.parent, set()).add(rel.name)
            rel = rel.parent
        expected = windows_bytes(name, checked_file(root, name).read_bytes())
        if checked_file(dest, name).read_bytes() != expected:
            raise ValueError(f"预览内容与当前源码不一致：{name}")
    # 每个待枚举目录都经过上面的清单路径检查；不进入意外出现的目录或链接。
    for rel, entries in expected_entries.items():
        extra = {p.name for p in (dest / rel).iterdir()} - entries
        if extra:
            raise ValueError(f"预览含清单以外的条目：{rel / sorted(extra)[0]}")
    return len(paths)


def package(root, dest, ref):
    dest = new_output(root, dest)
    def git(*args, inputs=None):
        return subprocess.check_output(["git", "-C", str(root), *args], input=inputs)
    commit = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    paths = public_paths(git("show", f"{commit}:{LIST}"))
    tree = {}
    for row in git("ls-tree", "-rz", commit).split(b"\0"):
        if row:
            meta, raw = row.split(b"\t", 1)
            mode, _, blob = meta.split()
            tree[raw.decode("utf8")] = (mode, blob.decode())
    if set(paths) != tree.keys() or any(mode not in (b"100644", b"100755") for mode, _ in tree.values()):
        raise ValueError("提交树与公开清单不一致，或含链接等非普通文件")
    if "LICENSE" not in paths:
        raise ValueError("正式打包前请将权利人选定的 LICENSE 纳入提交和公开清单")
    # 直接读 Git 对象，避免 checkout 过滤器、export-subst 或未提交文件改变包内内容。
    data = {}
    query = "".join(tree[name][1] + "\n" for name in paths).encode("ascii")
    objects = io.BytesIO(git("cat-file", "--batch", inputs=query))
    for name in paths:
        oid, kind, size = objects.readline().split()
        if kind != b"blob" or oid.decode() != tree[name][1]:
            raise ValueError(f"提交中的文件对象不符：{name}")
        raw = objects.read(int(size))
        if len(raw) != int(size) or objects.read(1) != b"\n":
            raise ValueError(f"无法完整读取提交文件：{name}")
        data[name] = windows_bytes(name, raw)
    version = json.loads(data["VERSION.json"].decode("utf-8-sig"))["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("包内版本号无效")
    data["MANIFEST.txt"] = ("\r\n".join(sorted(paths)) + "\r\n").encode()
    prefix = f"roundtable-{version}/"
    with tempfile.TemporaryDirectory(prefix=".roundtable-zip-", dir=dest.parent) as temp:
        result = Path(temp) / "release.zip"
        with zipfile.ZipFile(result, "x", zipfile.ZIP_DEFLATED) as bundle:
            for name, content in sorted(data.items()):
                bundle.writestr(prefix + name, content)
        with zipfile.ZipFile(result) as bundle:
            if (set(bundle.namelist()) != {prefix + name for name in data}
                    or any(bundle.read(prefix + name) != content for name, content in data.items())):
                raise ValueError("ZIP 回读与程序清单或源文件不一致")
        digest = hashlib.sha256(result.read_bytes()).hexdigest()
        result.rename(dest)
    return f"{commit}  {version}  SHA-256 {digest}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("preview", help="复制当前审过的文件，不复制 Git 历史").add_argument("output", type=Path)
    commands.add_parser("verify", help="检查独立预览与清单，包括额外文件及内容变化").add_argument("output", type=Path)
    build = commands.add_parser("package", help="从发布仓内指定提交生成 ZIP")
    build.add_argument("output", type=Path)
    build.add_argument("--commit", required=True)
    args = parser.parse_args()
    try:
        if args.mode == "preview":
            print(f"已生成独立源码预览（{preview(ROOT, args.output)} 个文件）")
        elif args.mode == "verify":
            print(f"源码预览核对通过（{verify_preview(ROOT, args.output)} 个文件）")
        else:
            print(package(ROOT, args.output, args.commit))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
