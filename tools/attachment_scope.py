"""Give a directory-scoped adapter a private copy of each individually selected file."""
import hashlib
import os
import shutil
import stat
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path


_publish_lock = threading.Lock()


def _regular(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or path.resolve(strict=True) != path):
        raise ValueError(f"附件路径已改变或不是普通文件：{path.name}")
    return info


def _digest(path):
    with path.open("rb") as stream:
        value = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
        return value.digest()


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _replacement(source, temp):
    if os.name == "nt":
        # Keep the destination's security descriptor and alternate streams.
        import ctypes
        if not ctypes.windll.kernel32.ReplaceFileW(str(source), str(temp), None, 0, None, None):
            raise ctypes.WinError()
    else:
        os.replace(temp, source)


def _temp_beside(source, cleanup):
    fd, name = tempfile.mkstemp(dir=source.parent, prefix=".roundtable-", suffix=".tmp")
    os.close(fd)
    temp = Path(name)
    cleanup.callback(temp.unlink, missing_ok=True)
    return temp


class SelectedFiles:
    def __init__(self, paths):
        self.paths = list(dict.fromkeys(Path(p) for p in paths))
        self.copies = {}
        self.stack = ExitStack()

    def __enter__(self):
        try:
            if self.paths:
                root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="roundtable-files-"))).resolve()
                for i, source in enumerate(self.paths):
                    before = _regular(source)
                    copy = root / str(i) / source.name
                    copy.parent.mkdir()
                    shutil.copyfile(source, copy)
                    digest = _digest(copy)
                    if _identity(_regular(source)) != _identity(before):
                        raise ValueError(f"准备附件时原件已改变，请重试：{source.name}")
                    self.copies[source] = (copy, _identity(before), digest)
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *exc):
        return self.stack.__exit__(*exc)

    @property
    def directories(self):
        return [str(copy.parent) for copy, _, _ in self.copies.values()]

    def translate(self, text, *, back=False):
        if not text or not self.copies:
            return text
        for source in sorted(self.copies, key=lambda p: len(str(p)), reverse=True):
            copy = self.copies[source][0]
            old, new = (copy, source) if back else (source, copy)
            text = text.replace(str(old), str(new)).replace(old.as_posix(), new.as_posix())
        return text

    def publish(self):
        """Detect conflicting edits, then replace only the selected regular files."""
        with _publish_lock, ExitStack() as temps:
            pending = []
            for source, (copy, original_id, original_digest) in self.copies.items():
                if _regular(copy).st_nlink != 1:
                    raise ValueError(f"附件副本已被替换为链接，已取消回写：{source.name}")
                new_digest = _digest(copy)
                if new_digest == original_digest:
                    continue
                if _identity(_regular(source)) != original_id or _digest(source) != original_digest:
                    raise ValueError(f"附件原件在执行期间已改变，已取消回写：{source.name}")
                temp = _temp_beside(source, temps)
                shutil.copyfile(copy, temp)
                shutil.copymode(source, temp)
                backup = _temp_beside(source, temps)
                shutil.copy2(source, backup)
                pending.append((source, original_id, temp, backup, new_digest))
            applied = []
            try:
                for source, original_id, temp, backup, new_digest in pending:
                    if _identity(_regular(source)) != original_id:
                        raise ValueError(f"附件原件在执行期间已改变：{source.name}")
                    _replacement(source, temp)
                    applied.append((source, backup, new_digest))
            except (OSError, ValueError) as error:
                remaining = []
                for source, backup, new_digest in reversed(applied):
                    try:
                        _regular(source)
                        if _digest(source) != new_digest:
                            raise ValueError("附件在回写后已改变")
                        _replacement(source, backup)
                    except (OSError, ValueError):
                        remaining.append(source.name)
                if remaining:
                    raise ValueError("附件回写中断，以下文件未能恢复，请核对：" + "、".join(remaining)) from error
                raise ValueError(f"附件回写中断，此次改动未保留：{error}") from error
