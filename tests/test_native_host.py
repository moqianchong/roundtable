"""WinForms regression checks on a private Windows desktop with a temporary backend."""

import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
import sandbox_tmp  # noqa: E402,F401  （Windows 沙箱下让 tempfile 建的临时目录可写）


@unittest.skipUnless(os.name == "nt", "requires Windows PowerShell")
class StagedUninstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.install = base / "old installation"
        self.install.mkdir()
        scripts = base / "new installer"
        (scripts / "tools").mkdir(parents=True)
        for name in ["uninstall.ps1", "tools/install_paths.ps1", "PUBLIC_FILES.txt"]:
            shutil.copyfile(ROOT / name, scripts / name)
        self.command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(scripts / "uninstall.ps1"), "-InstallRoot", str(self.install), "-Quiet"]

    def put(self, paths, data):
        for name in paths:
            file = self.install / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)

    def test_old_package_and_source_use_their_own_file_lists(self):
        # The staged uninstall script and public list are both from the newer installer.
        for manifest, wipe in [("MANIFEST.txt", True), ("PUBLIC_FILES.txt", False)]:
            with self.subTest(manifest=manifest):
                owned = ["server.py", "agents.py", "host/SanfangHost.cs", "static/gpt.ico", "tools/open_app.cs"]
                generated = ["app/三方会谈.exe", "tools/open_app.exe", "app/WebView2Loader.dll"]
                personal = ["LICENSE", "SECURITY.md", "uninstall.ps1", "app/圆桌.exe"]
                if manifest == "PUBLIC_FILES.txt":
                    owned.append(manifest)
                self.put(owned + generated, b"old program")
                self.put(personal, b"my personal file")
                (self.install / manifest).write_text("\n".join(owned), encoding="utf-8")
                result = subprocess.run(self.command + (["-DeleteData"] if wipe else []),
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                for name in owned + generated + [manifest]:
                    self.assertFalse((self.install / name).exists(), name)
                for name in personal:
                    self.assertEqual((self.install / name).read_bytes(), b"my personal file", name)

    def test_without_ownership_evidence_refuses_before_changing_install(self):
        files = ["server.py", "agents.py", "LICENSE", "uninstall.ps1", "app/圆桌.exe"]
        self.put(files, b"unchanged")
        result = subprocess.run(self.command + ["-DeleteData"], capture_output=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.install / "data").exists())
        for name in files:
            self.assertEqual((self.install / name).read_bytes(), b"unchanged", name)


class JobEndpoint(http.server.BaseHTTPRequestHandler):
    jobs = [{"state": "running", "agent_state": {k: {"state": "running"} for k in ("a", "b", "c", "d")}}]

    def do_GET(self):
        body = b'"X-Roundtable-Token", "test"' if self.path == "/" else json.dumps({"jobs": self.jobs}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(os.name == "nt", "requires Windows and WinForms")
class NativeHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import win32con
            import win32service
        except ImportError:
            raise unittest.SkipTest("requires pywin32 for an isolated Windows desktop")
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not compiler.exists():
            raise unittest.SkipTest("requires .NET Framework x64 csc")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.build = Path(temp.name)
        dlls = ["Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll"]
        lib = ROOT / "app"
        if not all((lib / dll).is_file() for dll in dlls):
            spec = importlib.util.find_spec("webview")
            if not spec or not spec.origin:
                raise unittest.SkipTest("requires WebView2 components from the app or pywebview")
            lib = Path(spec.origin).parent / "lib"
        for dll in dlls:
            shutil.copy2(lib / dll, cls.build)
        source = (ROOT / "host/RoundtableHost.cs").read_text(encoding="utf-8-sig")
        (cls.build / "Host.cs").write_text(source.replace("MessageBox.Show(", "TestDialogs.Show("), encoding="utf-8")
        # The actual setup engine can extract and launch only these inert scripts.
        payload = cls.build / "probe.zip"
        with zipfile.ZipFile(payload, "w") as bundle:
            bundle.writestr("roundtable/VERSION.json", '{"version":"2.0.0"}')
            bundle.writestr("roundtable/update.ps1", "# test payload")
            bundle.writestr("roundtable/setup_gui.ps1", (
                "param([string]$Mode,[switch]$Auto,[string]$Lang,[string]$Zip,[string]$InstallRoot)\n"
                "[Environment]::CurrentDirectory = $env:SystemRoot\n"
                "if (!(Test-Path -LiteralPath $Zip) -or !(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'update.ps1'))) {exit 2}\n"
                "if ((Get-Content -LiteralPath (Join-Path $InstallRoot 'update.ps1') -Raw) -ne '# original') {exit 3}\n"
                "[IO.File]::WriteAllText((Join-Path $InstallRoot 'launched.txt'), \"$Mode/$Auto\")\n"
                "if ($env:ROUNDTABLE_SETUP_FIXTURE_FAILURE) {exit 4}\n"
                "[IO.File]::WriteAllText((Join-Path $InstallRoot 'VERSION.json'), '{\"version\":\"2.0.0\"}')"))
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(ROOT / "tools/build_setup.ps1"), "-Zip", str(payload),
                        "-Out", str(cls.build / "SetupProbe.exe")], check=True)
        cls.exe = cls.build / "NativeHostChecks.exe"
        subprocess.run([str(compiler), "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
                        "/main:NativeHostChecks", f"/out:{cls.exe}", "/r:System.Windows.Forms.dll",
                        "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll",
                        *(f"/r:{cls.build / dll}" for dll in dlls), str(cls.build / "Host.cs"),
                        str(ROOT / "tests/native_host_checks.cs")], check=True)
        cls.endpoint = http.server.ThreadingHTTPServer(("127.0.0.1", 0), JobEndpoint)
        cls.addClassCleanup(cls.endpoint.server_close)
        threading.Thread(target=cls.endpoint.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.endpoint.shutdown)
        cls.desktop_name = "roundtable-test-" + uuid.uuid4().hex
        desktop = win32service.CreateDesktop(cls.desktop_name, 0, win32con.GENERIC_ALL, None)
        cls.addClassCleanup(desktop.CloseDesktop)

    def check_case(self, case, child=""):
        import win32event
        import win32process

        with tempfile.TemporaryDirectory(dir=self.build) as tmp:
            (Path(tmp) / "server.py").write_text(child, encoding="utf-8")
            env = os.environ.copy()
            env["TEMP"] = env["TMP"] = tmp
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
            startup = win32process.STARTUPINFO()
            startup.lpDesktop = self.desktop_name
            args = [str(self.exe), case, tmp, str(self.endpoint.server_port)]
            proc, thread, _, _ = win32process.CreateProcess(
                None, subprocess.list2cmdline(args), None, None, False, 0, env, tmp, startup)
            thread.Close()
            try:
                if win32event.WaitForSingleObject(proc, 15000) == win32event.WAIT_TIMEOUT:
                    win32process.TerminateProcess(proc, 1)
                    win32event.WaitForSingleObject(proc, 3000)
                    self.fail("timed out waiting for isolated native host check")
                failure = Path(tmp) / "failure.txt"
                self.assertEqual(win32process.GetExitCodeProcess(proc), 0,
                                 failure.read_text(encoding="utf-8-sig") if failure.exists() else case)
            finally:
                proc.Close()

    def test_direct_close_explicit_exit_and_shutdown(self):
        self.check_case("close")

    def test_interrupted_conversation_with_running_member_counts_zero(self):
        before = JobEndpoint.jobs
        try:
            JobEndpoint.jobs = [{"state": "interrupted", "agent_state": {"a": {"state": "running"}}}]
            self.check_case("count_zero")
        finally:
            JobEndpoint.jobs = before

    def test_setup_close_has_no_effect_and_click_or_auto_starts_update(self):
        for case in ("setup_close", "setup_click", "setup_auto", "setup_failure"):
            with self.subTest(case=case):
                self.check_case(case)

    def test_dark_caption_before_webview_load(self):
        self.check_case("dark")

    def test_saved_position_with_unreachable_caption_falls_back(self):
        self.check_case("offscreen")

    def test_reachable_saved_position_is_restored(self):
        self.check_case("onscreen")

    def test_abnormal_backend_exit_displays_diagnostic(self):
        self.check_case("startup_error", 'import sys\n'
                        'if sys.stderr is not None: print("启动错误示例", file=sys.stderr)\n'
                        'sys.exit(37)\n')

    def test_normal_backend_handoff_is_silent(self):
        self.check_case("startup_handoff", "raise SystemExit(0)\n")


if __name__ == "__main__":
    unittest.main()
