"""Run the complete Windows suite against an isolated copy of the public source."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from prepare_source import preview


ROOT = Path(__file__).resolve().parents[1]
# Keep operating-system and executable discovery settings. Provider credentials,
# project selectors, Git overrides and the contributor's home are not inherited.
SYSTEM_ENV = set("""
SYSTEMROOT WINDIR COMSPEC SYSTEMDRIVE PATH PATHEXT PROGRAMFILES PROGRAMFILES(X86)
PROGRAMW6432 NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE PROCESSOR_IDENTIFIER OS
PUBLIC USERNAME USERDOMAIN COMPUTERNAME PROGRAMDATA ALLUSERSPROFILE COMMONPROGRAMFILES
COMMONPROGRAMFILES(X86) COMMONPROGRAMW6432 PSModulePath
""".upper().split())


def test_environment(work):
    home = work / "home"
    temp = work / "tmp"
    local = home / "AppData/Local"
    roaming = home / "AppData/Roaming"
    for directory in (temp, local, roaming):
        directory.mkdir(parents=True)
    config = home / ".gitconfig"
    config.write_text("[user]\n name = Roundtable Test\n email = roundtable@example.invalid\n"
                      "[credential]\n helper =\n[core]\n autocrlf = false\n"
                      "[init]\n defaultBranch = master\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.upper() in SYSTEM_ENV}
    env.update(HOME=str(home), USERPROFILE=str(home), HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):],
               TEMP=str(temp), TMP=str(temp), LOCALAPPDATA=str(local), APPDATA=str(roaming),
               GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
               GCM_INTERACTIVE="never", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9", NO_PROXY="localhost,127.0.0.1,::1")
    # Child scripts invoke "python" by name; use the same virtual environment.
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    return env


def run_suite(test, snapshot, work, browser):
    work.mkdir()
    src = work / "src"
    shutil.copytree(snapshot, src)
    args = [sys.executable, "-X", "utf8", "-B", str(Path("tests") / test.name)]
    if test.stem == "test_delete_page":
        args += ["--headless"]
        if browser:
            args += ["--browser", browser]
    result = subprocess.run(args, cwd=src, env=test_environment(work), capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=1200)
    if result.returncode:
        raise RuntimeError((result.stdout + "\n" + result.stderr).strip())
    if test.stem == "test_delete_page":
        rows = json.loads(result.stdout.split("\n", 1)[1])
        if not rows or any(row.get("passed") is not True for row in rows):
            raise RuntimeError("网页测试有未通过的场景")
        return f"{len(rows)} browser cases"
    count = re.search(r"^Ran (\d+) tests? in ", result.stderr, re.MULTILINE)
    if not count or int(count[1]) == 0 or "skipped=" in result.stderr:
        raise RuntimeError(result.stderr.strip() + "\nFull verification requires every test and its Windows dependencies.")
    return f"{count[1]} tests"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="path to a Chrome or Edge executable")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("the complete test suite requires Windows")
    for tool in ("git", "node", "powershell.exe"):
        if not shutil.which(tool):
            parser.error(f"required executable missing from PATH: {tool}")
    browser = str(Path(args.browser).resolve(strict=True)) if args.browser else None
    failed = False
    with tempfile.TemporaryDirectory(prefix="roundtable-tests-") as directory:
        work = Path(directory)
        snapshot = work / "public"
        preview(ROOT, snapshot)
        suites = sorted((snapshot / "tests").glob("test_*.py"))
        if not suites:
            raise RuntimeError("no public tests were found")
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(run_suite, test, snapshot, work / test.stem, browser): test.name for test in suites}
            for completed in as_completed(futures):
                label = futures[completed]
                try:
                    print(f"PASS {label} ({completed.result()})", flush=True)
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    print(f"FAIL {label}\n{exc}", file=sys.stderr, flush=True)
                    failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
