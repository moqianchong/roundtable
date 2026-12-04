"""把整个圆桌文件夹搬到新位置，并更新各处保存的安装路径。

用法（先退出圆桌）：python tools\\move_root.py --to D:\\Apps\\Roundtable [--dry-run]

做法是“复制 + 改路径”。已登记的 Git 工作树留在原位置，仍需取回的工作树必须随旧文件夹一起保留。
  1. 把整个文件夹复制到新位置（含 .git、对话记录、工作区、各家的项目文件夹）
  2. 新位置里的 config.json、对话记录（data\\jobs\\*.json）里的旧路径改成新路径
  3. Claude Code：~/.claude/projects 里按旧路径命名的会话目录复制一份到新路径的名字（--resume 接得上）
  4. DeepSeek：~/.dsh/sessions 里按旧路径命名的会话目录复制一份；桌面版项目列表里的路径交给后台小助手改
  5. Codex：桌面版里根目录在旧位置的项目，改成新位置（app-server 的 project/update）
  6. Antigravity：项目文件（~/.gemini/config/projects）里的文件夹地址改成新位置
  7. 指向旧位置的快捷方式（桌面、开始菜单、文件夹里的）、“已安装的应用”登记、Winstep 程序坞改成新位置
不读、不改任何登录凭据。"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from urllib.parse import quote

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
log = []


def say(msg):
    log.append(msg)
    print(msg, flush=True)


def make_replacer(old, new, kept_worktrees=()):
    """把文本里的旧路径换成新路径：反斜杠、正斜杠、URL 编码（冒号编码或不编码）、盘符大小写，各按原写法换。"""
    pairs = []
    for src, dest in [(old, new), *((p, p) for p in kept_worktrees)]:
        for case in (str.upper, str.lower):
            ob, nb = case(src[0]) + src[1:], case(dest[0]) + dest[1:]
            of, nf = ob.replace("\\", "/"), nb.replace("\\", "/")
            pairs += [(ob, nb), (of, nf), (quote(of, safe="/:"), quote(nf, safe="/:")), (quote(of, safe="/"), quote(nf, safe="/"))]
    table = dict(pairs)
    keys = sorted(table, key=len, reverse=True)
    rx = re.compile("(?:" + "|".join(re.escape(k) for k in keys) + r")(?=[\\/\"'`)\]>\s,;:#?]|%2F|%5C|$)")
    return lambda s: rx.sub(lambda m: table[m.group(0)], s)


def retained_worktree_roots(old):
    """Git 在源仓库中登记的是原物理位置，复制安装目录不能将它改成一个新的 Git 工作树。"""
    roots = {os.path.join(old, "worktrees"), os.path.join(old, "workspace", ".roundtable", "worktrees")}
    for path in glob.glob(os.path.join(old, "data", "jobs", "*.json")):
        try:
            with open(path, encoding="utf-8-sig") as f:
                job = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(job, dict):
            continue
        registered = list(job.get("kept_dirs") or []) + list((job.get("opts") or {}).get("kept_dirs") or [])
        dirs = [row["path"] for row in registered if isinstance(row, dict) and row.get("path")]
        for card in job.get("board") or []:
            if isinstance(card, dict):
                dirs.extend(card.get("dirs") or [])
        for directory in dirs:
            if not isinstance(directory, str) or not os.path.isabs(directory):
                continue
            parent = os.path.dirname(directory)
            while parent != os.path.dirname(parent):
                if os.path.normcase(os.path.basename(parent)) == "worktrees":
                    if os.path.normcase(os.path.basename(os.path.dirname(parent))) == ".roundtable":
                        roots.add(parent)
                    break
                parent = os.path.dirname(parent)
    return roots


def walk_replace(v, rep):
    if isinstance(v, str):
        return rep(v)
    if isinstance(v, list):
        return [walk_replace(x, rep) for x in v]
    if isinstance(v, dict):
        return {k: walk_replace(x, rep) for k, x in v.items()}
    return v


def rewrite_json(path, rep, dry):
    with open(path, encoding="utf-8-sig") as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    new = walk_replace(data, rep)
    if new == data:
        return False
    if not dry:
        ascii_only = not re.search(r"[^\x00-\x7f]", raw)
        indent = 2 if re.match(r"\{\s*\n\s+\"", raw) else None
        tmp = path + ".move-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=ascii_only, indent=indent)
        os.replace(tmp, path)
    return True


def claude_name(p):
    return re.sub(r"[^A-Za-z0-9]", "-", p)


def dsh_name(p):
    s = p.replace(":", "")
    out = "".join(c if c.isascii() and (c.isalnum() or c in "._") else ("-" if c in "\\/" else "~%04X" % ord(c)) for c in s)
    return "--" + out + "--"


def subdirs(root, depth=2):
    out = [root]
    for cur, dirs, _ in os.walk(root):
        rel = os.path.relpath(cur, root)
        lvl = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", "webview", "webview2")]
        if lvl >= depth:
            dirs[:] = []
        for d in dirs:
            out.append(os.path.join(cur, d))
    return out


def copy_keyed_dirs(base, namefn, old, new, what, dry):
    if not os.path.isdir(base):
        return
    for d in subdirs(old):
        src = os.path.join(base, namefn(d))
        if not os.path.isdir(src):
            continue
        dst = os.path.join(base, namefn(new + d[len(old):]))
        if os.path.exists(dst):
            say(f"  {what}：{os.path.basename(dst)} 已经有了，跳过")
            continue
        say(f"  {what}：{os.path.basename(src)} -> {os.path.basename(dst)}")
        if not dry:
            shutil.copytree(src, dst)


def rewrite_dsh_session(path, rep):
    """DeepSeek Harness 的会话记录：第一帧是会话头（里面有 cwd，必须和所在目录对得上），后面是事件。
    把里面的旧路径换成新路径，按“头一帧 + 其余一帧”重新压缩写回。"""
    with open(path, "rb") as f:
        raw = f.read()
    packed = path.endswith(".zstd")
    if packed:
        from compression import zstd       # Python 3.14 自带
        raw = zstd.decompress(raw)
    text = raw.decode("utf-8")
    new = rep(text)
    if new == text:
        return False
    lines = new.splitlines()
    if not lines or not lines[0].startswith('{"type":"session"'):
        raise ValueError(f"会话头不对：{path}")
    head, rest = lines[0] + "\n", "\n".join(lines[1:]) + ("\n" if len(lines) > 1 else "")
    tmp = path + ".move-tmp"
    with open(tmp, "wb") as f:
        if packed:
            f.write(zstd.compress(head.encode("utf-8")))
            if rest:
                f.write(zstd.compress(rest.encode("utf-8")))
        else:
            f.write((head + rest).encode("utf-8"))
    os.replace(tmp, path)
    return True


def move_dsh_sessions(old, new, backup, dry):
    """DeepSeek 的会话目录不能复制（同一个会话 ID 出现在两个目录里它会报错），只能整个挪过去，
    再把每个会话头里的 cwd 改成新路径。挪之前先在圆桌的 backups 里留一份。"""
    base = os.path.expanduser(r"~\.dsh\sessions")
    if not os.path.isdir(base):
        return
    jrep = make_json_replacer(old, new)
    for d in subdirs(old):
        src = os.path.join(base, dsh_name(d))
        if not os.path.isdir(src):
            continue
        dst = os.path.join(base, dsh_name(new + d[len(old):]))
        if os.path.exists(dst):
            say(f"  DeepSeek：{os.path.basename(dst)} 已经有了，跳过")
            continue
        say(f"  DeepSeek：{os.path.basename(src)} -> {os.path.basename(dst)}（先备份到 {backup}）")
        if dry:
            continue
        shutil.copytree(src, os.path.join(backup, os.path.basename(src)))
        os.rename(src, dst)
        n = 0
        for f in glob.glob(os.path.join(dst, "*", "session*.jsonl*")):
            if rewrite_dsh_session(f, jrep):
                n += 1
        say(f"    改好了 {n} 个会话的路径")


def make_json_replacer(old, new):
    """JSON 文本里的路径：反斜杠转义一次（\\）或两次（JSON 里套 JSON）的写法都换。"""
    pairs = []
    for k in (1, 2):
        o, n = old, new
        for _ in range(k):
            o, n = json.dumps(o, ensure_ascii=False)[1:-1], json.dumps(n, ensure_ascii=False)[1:-1]
        pairs.append((o, n))
    table = dict(pairs)
    rx = re.compile("(?:" + "|".join(re.escape(o) for o in sorted(table, key=len, reverse=True)) + r")(?!\w)")
    return lambda s: rx.sub(lambda m: table[m.group(0)], s)


def ps(script):
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                       capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def service_running(root):
    lock = os.path.join(root, "data", "jobs.lock")
    if not os.path.exists(lock):
        return False
    try:
        import msvcrt
        with open(lock, "a+b") as f:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    except OSError:
        return True


def codex_projects(old, new, dry):
    sys.path.insert(0, HERE)
    import agents
    exe = agents.CodexAgent({}).find()
    if not exe:
        return
    rpc = agents._JsonRpc([exe, "app-server"], os.path.expanduser("~"), None)
    try:
        rpc.request("initialize", {"clientInfo": {"name": "roundtable", "title": "圆桌", "version": "2.0.0"},
                                   "capabilities": {"experimentalApi": True}}, 60)
        rpc.notify("initialized")
        cursor, projects = None, []
        for _ in range(50):
            r = rpc.request("project/list", {"cursor": cursor} if cursor else {}, 30) or {}
            projects += r.get("data") or []
            cursor = r.get("nextCursor")
            if not cursor:
                break
        o = os.path.normcase(old)
        for p in projects:
            roots = p.get("roots") or []
            if not any(os.path.normcase(x.get("path", "")).startswith(o + os.sep) or os.path.normcase(x.get("path", "")) == o for x in roots):
                continue
            nr = [dict(x, path=new + x["path"][len(old):]) if os.path.normcase(x.get("path", "")).startswith(o) else x for x in roots]
            say(f"  Codex 项目「{p.get('name')}」：{roots[0].get('path')} -> {nr[0].get('path')}")
            if not dry:
                rpc.request("project/update", {"projectId": p["id"], "roots": [{"path": x["path"]} for x in nr]}, 30)
    finally:
        rpc.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    old, new, dry = os.path.abspath(HERE).rstrip("\\"), os.path.abspath(a.to).rstrip("\\"), a.dry_run
    say(f"从 {old} 搬到 {new}{'（只演练，不改任何东西）' if dry else ''}")
    if os.path.exists(new):
        sys.exit(f"{new} 已经存在，停止（不会覆盖）")
    if not dry and service_running(old):
        sys.exit("圆桌还开着：先在托盘菜单里退出圆桌，再运行")
    kept_worktrees = retained_worktree_roots(old)
    rep = make_replacer(old, new, kept_worktrees)

    say("1. 复制文件夹")
    if not dry:
        ignored = shutil.ignore_patterns("__pycache__", "jobs.lock", "dsh_project_flush.pid", "*.move-tmp")
        kept_names = {os.path.normcase(p) for p in kept_worktrees}
        def skip(directory, names):
            return ignored(directory, names) | {name for name in names if os.path.normcase(os.path.join(directory, name)) in kept_names}
        shutil.copytree(old, new, ignore=skip)
    say("  既有 Git 工作树保留在原位置；搬迁后新建的工作树使用新安装目录。")
    root = old if dry else new

    say("2. 设置和对话记录里的路径")
    n = 0
    for f in [os.path.join(root, "config.json")] + glob.glob(os.path.join(root, "data", "jobs", "*.json")) \
            + glob.glob(os.path.join(root, "data", "*.json")):
        if os.path.exists(f) and rewrite_json(f, rep, dry):
            n += 1
    say(f"  改了 {n} 个文件")

    say("3. Claude Code 的会话目录")
    copy_keyed_dirs(os.path.expanduser(r"~\.claude\projects"), claude_name, old, new, "Claude", dry)

    say("4. DeepSeek 的会话目录和桌面版项目")
    move_dsh_sessions(old, new, os.path.join(root, "backups", "dsh-sessions-before-move"), dry)
    ws = os.path.expanduser(r"~\.dsh\storages\workspace.json")
    try:
        with open(ws, encoding="utf-8") as f:
            table = json.load(f)["tables"]["workspaces"]
        o = os.path.normcase(old)
        for w in table.values():
            p = w.get("path", "")
            if os.path.normcase(p).startswith(o + os.sep):
                to = new + p[len(old):]
                say(f"  桌面版项目「{w.get('title')}」：{p} -> {to}（交给后台小助手改，桌面版重启后生效）")
                if not dry:
                    with open(os.path.join(root, "data", "deepseek_relocate.json"), "w", encoding="utf-8") as f:
                        json.dump({"from": p, "to": to}, f, ensure_ascii=False)
                    pend = os.path.join(root, "data", "deepseek_projects_pending.json")
                    try:
                        ids = json.load(open(pend, encoding="utf-8"))
                    except (OSError, ValueError):
                        ids = []
                    ids = list(dict.fromkeys((ids or []) + list(w.get("sessionIds") or [])[:1]))
                    with open(pend, "w", encoding="utf-8") as f:
                        json.dump(ids, f, ensure_ascii=False)
    except (OSError, ValueError, KeyError, TypeError) as e:
        say(f"  没有 DeepSeek 桌面版项目列表（{e.__class__.__name__}），跳过")

    say("5. Codex 桌面版的项目")
    try:
        codex_projects(old, new, dry)
    except Exception as e:
        say(f"  没改成：{e}（下次在新位置用 Codex 时会自动建一个新项目）")

    say("6. Antigravity 的项目文件")
    for f in glob.glob(os.path.expanduser(r"~\.gemini\config\projects\*.json")):
        if rewrite_json(f, rep, dry):
            say(f"  {os.path.basename(f)}")

    say("7. 快捷方式、已安装的应用、Winstep 程序坞")
    o, nw = old.replace("'", "''"), new.replace("'", "''")
    script = rf"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$old = '{o}'; $new = '{nw}'; $dry = ${'true' if dry else 'false'}
$sh = New-Object -ComObject WScript.Shell
$dirs = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'), (Join-Path $new 'tools'))
foreach ($d in $dirs) {{ if (-not (Test-Path -LiteralPath $d)) {{ continue }}
  Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | ForEach-Object {{
    $l = $sh.CreateShortcut($_.FullName); $hit = $false
    foreach ($p in 'TargetPath', 'WorkingDirectory', 'Arguments', 'IconLocation') {{
      $v = [string]$l.$p
      if ($v.IndexOf($old, [StringComparison]::OrdinalIgnoreCase) -ge 0) {{ $l.$p = [regex]::Replace($v, [regex]::Escape($old), $new.Replace('$', '$$'), 'IgnoreCase'); $hit = $true }}
    }}
    if ($hit) {{ "  快捷方式：" + $_.FullName; if (-not $dry) {{ $l.Save() }} }}
  }}
}}
foreach ($k in 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Roundtable', 'HKCU:\Software\WinSTEP2000\NeXuS\Docks') {{
  if (-not (Test-Path $k)) {{ continue }}
  $item = Get-ItemProperty $k
  foreach ($p in $item.PSObject.Properties) {{
    if ($p.Name -like 'PS*' -or -not ($p.Value -is [string])) {{ continue }}
    $v = $p.Value
    if ($v.IndexOf($old, [StringComparison]::OrdinalIgnoreCase) -ge 0) {{
      $nv = [regex]::Replace($v, [regex]::Escape($old), $new.Replace('$', '$$'), 'IgnoreCase').Replace('\app\三方会谈.exe', '\app\圆桌.exe')
      "  登记：$k :: $($p.Name) = $nv"; if (-not $dry) {{ Set-ItemProperty $k -Name $p.Name -Value $nv }}
    }} elseif ($v -eq '三方会谈') {{ "  登记：$k :: $($p.Name) = 圆桌"; if (-not $dry) {{ Set-ItemProperty $k -Name $p.Name -Value '圆桌' }} }}
  }}
}}
"""
    for line in ps(script).splitlines():
        if line.strip():
            say(line)
    say("完成。" + ("" if dry else f"旧文件夹 {old} 原样保留。回收旧位置登记的工作树前，请保留该目录。"))


if __name__ == "__main__":
    main()
