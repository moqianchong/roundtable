"""打开 Codex（ChatGPT）桌面版的启动器，桌面快捷方式指向它（不弹黑色窗口）。

为什么需要：Codex 正在退出的那几秒里再点快捷方式，启动请求会交给那个正在退出的实例，
它的本地连接已经关掉，于是弹出 “Connection for host ID local not found” 的报错并退出；
下一次点又正常——表现成“一次弹一次不弹”。这是 Codex 自己的问题，这里的做法是：
如果 Codex 正在退出，就等它完全退出后再启动。

- 没有 Codex 进程：直接启动。
- 有 Codex 的主窗口（开着，或者缩到托盘后隐藏着）：直接启动，Codex 会把窗口调出来。
- 进程还在但主窗口已经没了：正在退出（实测窗口约 1 秒内先销毁，进程还要再过几秒才退完），
  等进程退完再启动；最多等 15 秒。刚启动、窗口还没建好时也会等到窗口出现。
"""
import ctypes
import subprocess
import time
from ctypes import wintypes

APP_ID = r"shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App"
EXE = "ChatGPT.exe"
MAX_WAIT = 15.0
MAIN_TITLES = ("Codex", "ChatGPT")


def codex_pids():
    k32 = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    arr = (wintypes.DWORD * 8192)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(needed)):
        return set()
    pids = set()
    buf = ctypes.create_unicode_buffer(1024)
    for pid in arr[:needed.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            continue
        size = wintypes.DWORD(len(buf))
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            p = buf.value.lower()
            if p.endswith("\\" + EXE.lower()) and "openai.codex_" in p:
                pids.add(pid)
        k32.CloseHandle(h)
    return pids


def has_window(pids):
    """这些进程有没有主窗口：可见的任何带标题窗口，或者隐藏着的 Codex 主窗口（缩到托盘时）。"""
    u = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        buf = ctypes.create_unicode_buffer(64)
        u.GetWindowTextW(hwnd, buf, 64)
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(hwnd, cls, 64)
        visible = u.IsWindowVisible(hwnd) and buf.value
        hidden_main = buf.value in MAIN_TITLES and cls.value == "Chrome_WidgetWin_1"
        if visible or hidden_main:
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                found.append(hwnd)
                return False
        return True
    u.EnumWindows(cb, 0)
    return bool(found)


def wait_until_ready(clock=time.monotonic, sleep=time.sleep, pids=codex_pids, window=has_window):
    """返回等了多少秒。"""
    start = clock()
    current = pids()
    if not current or window(current):
        return 0.0
    while clock() - start < MAX_WAIT:
        sleep(0.25)
        current = pids()
        if not current:
            break                      # 已经完全退出
        if window(current):
            break                      # 有主窗口了（正常运行中）
    if not pids():
        sleep(0.5)                     # 刚退干净，留一点时间给系统收尾
    return clock() - start


def main():
    wait_until_ready()
    subprocess.Popen(["explorer.exe", APP_ID])


if __name__ == "__main__":
    main()
