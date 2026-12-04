"""独立桌面窗口：用系统自带的 WebView2（Edge 内核）把圆桌显示成一个普通的 Windows 程序窗口，
不依赖浏览器。需要 pywebview（pip install pywebview）；没装时由 server.py 退回浏览器窗口。

窗口就是程序本身：关窗口 = 退出圆桌。关之前如果还有任务在跑，会先问一句。"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
TITLE = "圆桌"
APP_ID = "Roundtable.Desktop"  # 任务栏按这个分组，用我们自己的图标，而不是 Python 的


def available() -> bool:
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def _set_app_id():
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


# 只认这些窗口类：pywebview 的 WinForms 窗口、Chrome / Edge 的应用窗口。
# 按标题找不够：资源管理器里打开的“圆桌”文件夹窗口标题也叫“圆桌”。
APP_WINDOW_CLASSES = ("WindowsForms10.", "Chrome_WidgetWin_")


def find_window(title=TITLE, own_process=False):
    """找标题是“圆桌”、并且是我们的窗口类的顶层可见窗口。own_process=True 时只找本进程的。"""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value != title or not user32.IsWindowVisible(hwnd):
                return True
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            if not cls.value.startswith(APP_WINDOW_CLASSES):
                return True
            if own_process:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value != os.getpid():
                    return True
            found.append(hwnd)
            return False
        user32.EnumWindows(cb, 0)
        return found[0] if found else 0
    except Exception:
        return 0


def _set_icon(title=TITLE):
    """给窗口换上圆桌的图标（标题栏和任务栏）。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = find_window(title, own_process=True)
        ico = os.path.join(ROOT, "static", "icon.ico")
        if not hwnd or not os.path.exists(ico):
            return
        LR_LOADFROMFILE, IMAGE_ICON, WM_SETICON = 0x10, 1, 0x80
        for which, size in ((0, 16), (1, 32)):  # ICON_SMALL / ICON_BIG
            h = user32.LoadImageW(None, ico, IMAGE_ICON, size, size, LR_LOADFROMFILE)
            if h:
                user32.SendMessageW(hwnd, WM_SETICON, which, h)
    except Exception:
        pass


def focus_existing(title=TITLE) -> bool:
    """已经开着一个圆桌窗口：把它调到前面。找到了返回 True。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = find_window(title)
        if not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def ask_close(running: int) -> bool:
    """还有任务在跑时，关窗口前问一句。返回 True = 确定关闭。"""
    msg = (f"还有 {running} 个任务在跑。现在关闭会取消它们（各家的子进程会一起结束）。\n\n"
           "确定关闭吗？选“否”可以等它们跑完再关。")
    if os.name != "nt":
        return True
    try:
        import ctypes
        MB_YESNO, MB_ICONWARNING, IDYES = 0x4, 0x30, 6
        return ctypes.windll.user32.MessageBoxW(None, msg, TITLE, MB_YESNO | MB_ICONWARNING) == IDYES
    except Exception:
        return True


def run(url, running_jobs, on_closed, size=(1280, 860)):
    """在主线程打开窗口，直到窗口关掉才返回。
    running_jobs() -> 正在跑的任务数；on_closed() 在窗口关掉后调用（关服务）。"""
    import webview
    try:
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True  # 回复里的网址用系统浏览器打开
        webview.settings["ALLOW_DOWNLOADS"] = True
    except Exception:
        pass
    _set_app_id()
    window = webview.create_window(TITLE, url, width=size[0], height=size[1], min_size=(760, 520),
                                   text_select=True)

    def closing():
        n = running_jobs()
        if n and not ask_close(n):
            return False  # 取消关闭
        return True

    window.events.closing += closing
    shown = []
    window.events.shown += lambda: (shown.append(True), _set_icon())
    try:
        # 本机数据放在 data/webview（登录状态、本地存储等），不碰浏览器的配置
        webview.start(private_mode=False, storage_path=os.path.join(ROOT, "data", "webview"))
    except Exception as e:
        if not shown:
            raise WindowFailed(str(e)) from e  # 窗口根本没打开：交给调用方改用浏览器
        raise
    on_closed()


class WindowFailed(RuntimeError):
    """独立窗口没能打开（比如缺 WebView2）。"""


if __name__ == "__main__":
    print("请运行 server.py（桌面图标会自动用独立窗口打开）", file=sys.stderr)
