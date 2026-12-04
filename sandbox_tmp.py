"""沙箱里跑测试时的临时目录兼容层（只给测试用，测试文件开头 import 一下）。

Python 3.13+ 在 Windows 上让 ``tempfile.mkdtemp()`` 建的目录只有创建者能进（切断继承）。
有的编程智能体（比如 DeepSeek Harness 的 workspace-write 沙箱）用受限令牌跑命令，
那个令牌进不了这种目录，测试连自己刚建的临时目录都读写不了：

    PermissionError: [Errno 13] Permission denied: '...\\tmp8eaar_g5\\server.py'

做法：照常用原来的 mkdtemp 建目录，然后试着往里写一个小文件；写不进去（只有在这种沙箱里才会发生）
才删掉它、改用普通方式建目录（权限从父目录继承）。平时在自己电脑上跑测试，行为和原来完全一样。
"""

import os
import random
import string
import tempfile

_original_mkdtemp = tempfile.mkdtemp


def _usable(path):
    probe = os.path.join(path, ".sandbox-probe")
    try:
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False


def _mkdtemp(suffix=None, prefix=None, dir=None):
    path = _original_mkdtemp(suffix, prefix, dir)
    if os.name != "nt" or _usable(path):
        return path
    try:
        os.rmdir(path)
    except OSError:
        pass
    parent = dir or tempfile.gettempdir()
    stem = tempfile.gettempprefix() if prefix is None else prefix
    tail = "" if suffix is None else suffix
    for _ in range(100):
        name = os.path.join(parent, stem + "".join(random.choices(string.ascii_lowercase + string.digits, k=8)) + tail)
        try:
            os.mkdir(name)
            return os.path.abspath(name)
        except FileExistsError:
            continue
    raise FileExistsError("没能建出临时目录")


if getattr(tempfile.mkdtemp, "__name__", "") != "_mkdtemp":
    tempfile.mkdtemp = _mkdtemp
