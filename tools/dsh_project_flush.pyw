"""后台小助手：把圆桌开的 DeepSeek 对话挂进 DeepSeek Harness 桌面版的“圆桌deepseek”项目。

难点：桌面版开着时，项目列表在它内存里，它自己改项目（新建对话、置顶、退出时等）会把整份写回
~/.dsh/storages/workspace.json，把外面加的内容覆盖掉；而它只在启动时读这个文件。
桌面版重启往往一两秒就完成，光靠“等它关掉的空档再写”很容易错过。

所以这里不等空档：每 0.5 秒看一眼文件，发现我们的对话不在里面（还没写，或者被桌面版覆盖了）就马上补上。
桌面版下次启动时读到的文件里就有这些对话。确认桌面版是在我们写好之后才启动、并且启动后
30 秒文件里还在，才算挂好，清掉待登记清单后退出。

和圆桌本身无关：圆桌关了它也继续工作。同一时间只跑一个（data/dsh_project_flush.pid）。
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import agents  # noqa: E402

PID_FILE = os.path.join(ROOT, "data", "dsh_project_flush.pid")
INTERVAL = 0.5          # 看文件的间隔（只是读一下文件的修改时间，很便宜）
START_CHECK = 15        # 多久查一次桌面版的启动时间（要起 PowerShell，慢一些）
SETTLE = 30             # 桌面版启动后，文件里还在这么久才算挂好
MAX_HOURS = 24 * 7
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                             creationflags=NO_WINDOW).stdout
        return str(pid) in out
    except OSError:
        return False


def desktop_started_at():
    """桌面版主进程（不算圆桌自己起的 headless 命令行）的启动时间（秒）；没开返回 None。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "$p = Get-CimInstance Win32_Process -Filter \"Name='DeepSeek Harness.exe' OR Name='DSH NEXT.exe'\" | "
             "Where-Object { $_.CommandLine -notmatch '--type=|--profile\\s+headless' } | "
             "Sort-Object CreationDate | Select-Object -First 1; "
             "if ($p) { [int64](($p.CreationDate.ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds) }"],
            capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        v = (r.stdout or "").strip()
        return int(v) if v else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def configured_projects(config_file):
    try:
        with open(config_file, encoding="utf-8-sig") as f:
            cfg = agents.json.load(f)
    except (OSError, ValueError):
        cfg = {}
    agent = agents.DeepSeekAgent(cfg.get("agents", {}).get("deepseek", {}))
    agent.app_config = cfg
    return agent.projects(agent.project_path())


def run(pr, clock=time.time, sleep=time.sleep, started_at=desktop_started_at, config_file=None):
    deadline = clock() + MAX_HOURS * 3600
    last_m, written_at, next_check = object(), None, 0
    last_config = mtime(config_file) if config_file else None
    while clock() < deadline:
        if config_file and mtime(config_file) != last_config:
            last_config = mtime(config_file)
            pr = configured_projects(config_file)
            last_m, written_at = object(), None
        if not pr._pending():
            if "(title)" not in pr.missing():
                return 0
            # 只有标题待更新时，等客户端退出再写，不改会话列表。
            if pr.flush():
                return 0
            sleep(START_CHECK)
            continue
        # 项目列表文件变了（可能被桌面版覆盖）或者待登记清单变了（圆桌又开了新对话），都要再看一次
        m = (mtime(pr.file), mtime(pr.pending_file))
        if m != last_m:
            if pr.missing():
                if pr.flush(running=False, keep_pending=True):
                    written_at = clock()
                m = (mtime(pr.file), mtime(pr.pending_file))
            elif written_at is None:
                written_at = clock()          # 早就在里面了（比如上次写的）
            last_m = m
        now = clock()
        if written_at is not None and now >= next_check:
            next_check = now + START_CHECK
            st = started_at()
            if st is not None and st > written_at and now - st >= SETTLE and not pr.missing():
                pr._save_pending([])          # 桌面版读到了，完事
                pr.clear_relocation()
                return 0
        sleep(INTERVAL)
    return 0


def main():
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            old = int(f.read().strip() or 0)
        if old and old != os.getpid() and alive(old):
            return 0
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    try:
        config_file = os.path.join(ROOT, "config.json")
        return run(configured_projects(config_file), config_file=config_file)
    finally:
        try:
            os.remove(PID_FILE)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
