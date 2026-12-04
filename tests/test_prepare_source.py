import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import prepare_source as release


class PublicSource(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name)
        self.source = self.parent / "fixture"
        self.source.mkdir()
        self.files = {"PUBLIC_FILES.txt": b"", "VERSION.json": b'{"version":"1.0.0"}',
                      "LICENSE": b"test fixture only", "start.bat": b"@echo off\n"}
        self.files["PUBLIC_FILES.txt"] = "\n".join(self.files).encode()
        for name, content in self.files.items():
            (self.source / name).write_bytes(content)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.source), "-c", "user.name=Fixture",
                                        "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                                        *args], stderr=subprocess.PIPE)

    def test_new_preview_contains_only_named_files(self):
        (self.source / "private.txt").write_text("fixture")
        dest = self.parent / "preview"
        self.assertEqual(release.preview(self.source, dest), len(self.files))
        self.assertEqual({p.name for p in dest.iterdir()}, set(self.files))
        self.assertEqual((dest / "start.bat").read_bytes(), b"@echo off\r\n")
        for target in (dest, self.source / "out"):
            with self.assertRaises(ValueError):
                release.preview(self.source, target)

    def test_invalid_manifest_does_not_publish_partial_output(self):
        dest = self.parent / "preview"
        for bad in ("workspace/log.md", "Sessions.extra.json", "static/gpt.ico", "../outside", "START.bat",
                    ".venv/pyvenv.cfg", ".vscode/settings.json", "examples/.vscode/launch.json", "build/trace.LOG"):
            with self.subTest(bad=bad):
                (self.source / release.LIST).write_bytes(self.files[release.LIST] + b"\n" + bad.encode())
                with self.assertRaises(ValueError):
                    release.preview(self.source, dest)
                self.assertFalse(dest.exists())

    def test_verify_locates_changed_files_and_unlisted_hidden_directories(self):
        dest = self.parent / "preview"
        release.preview(self.source, dest)
        self.assertEqual(release.verify_preview(self.source, dest), len(self.files))
        (dest / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, r"清单以外.*\.git"):
            release.verify_preview(self.source, dest)
        (dest / ".git").rmdir()
        (dest / "start.bat").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "start.bat"):
            release.verify_preview(self.source, dest)
        (dest / "start.bat").unlink()
        with self.assertRaises(FileNotFoundError):
            release.verify_preview(self.source, dest)

    def test_zip_uses_commit_and_rejects_unlisted_tracked_files(self):
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "synthetic fixture")
        (self.source / "start.bat").write_text("uncommitted")
        archive = self.parent / "test.zip"
        release.package(self.source, archive, "HEAD")
        prefix = "roundtable-1.0.0/"
        with zipfile.ZipFile(archive) as result:
            self.assertEqual(set(result.namelist()), {prefix + n for n in (*self.files, "MANIFEST.txt")})
            self.assertEqual(result.read(prefix + "start.bat"), b"@echo off\r\n")
            self.assertEqual(set(result.read(prefix + "MANIFEST.txt").decode().splitlines()), set(self.files))
            self.assertEqual(json.loads(result.read(prefix + "VERSION.json"))["version"], "1.0.0")
        (self.source / "private.txt").write_text("fixture")
        self.git("add", "private.txt")
        self.git("commit", "-qm", "synthetic extra file")
        with self.assertRaises(ValueError):
            release.package(self.source, self.parent / "invalid.zip", "HEAD")
        self.assertFalse((self.parent / "invalid.zip").exists())


if __name__ == "__main__":
    unittest.main()
