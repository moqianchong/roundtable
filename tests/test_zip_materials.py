"""ZIP attachments stay readable by all seats during a turn, including older uploaded files."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orchestrator import Job, Orchestrator


class ZipDispatchTests(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.base = Path(base.name).resolve()
        self.workspace = self.base / "workspace"
        (self.workspace / "uploads").mkdir(parents=True)
        self.seats = {}
        self.seen = []
        for seat in ("claude", "codex", "antigravity", "deepseek"):
            agent = Mock(label=seat)
            agent.default_model.return_value = "offline"
            agent.session_key.return_value = seat
            agent.ask.side_effect = self.observe
            self.seats[seat] = agent
        self.engine = Orchestrator(self.seats, str(self.workspace), {}, str(self.base / "jobs"))

    def archive(self, path, text):
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("資料/力学.txt", text.encode("utf-8"))
        return path

    def observe(self, prompt, workspace, write, timeout, handle, **kwargs):
        records = []
        for path in kwargs.get("read_paths", []):
            folder = Path(path)
            index = folder / "INDEX.md"
            if not index.is_file():
                continue
            records.append((folder, str(index) in prompt and str(index) in kwargs["fresh_prompt"],
                            index.read_text(encoding="utf-8"),
                            [p.read_text(encoding="utf-8") for p in folder.rglob("*.txt")],
                            path in kwargs["extra_dirs"]))
        self.seen.append(records)
        return "已经核对"

    def run_turn(self, files, paths, conv=None):
        job = self.engine.start("direct", "继续核对", list(self.seats), files,
                                {"write": False, "paths": paths}, conv_id=conv)
        job._thread.join(15)
        self.assertFalse(job._thread.is_alive())
        self.assertEqual(job.state, "done", [(e["kind"], e["text"]) for e in job.events if e["kind"] == "error"])
        return job

    def test_four_readonly_seats_share_one_live_upload_index_and_cleanup(self):
        path = self.archive(self.workspace / "uploads" / "２．日本語サンプル.zip", "講義の本文")
        self.run_turn(["uploads/" + path.name], [])
        self.assertEqual(len(self.seen), 4)
        self.assertTrue(all(len(rows) == 1 for rows in self.seen))
        self.assertEqual(len({rows[0][0] for rows in self.seen}), 1)
        for (directory, linked, index, texts, granted), in self.seen:
            self.assertTrue(directory.is_relative_to(self.workspace))
            self.assertTrue(linked and granted)
            self.assertIn("資料/力学.txt", index)
            self.assertTrue(any("講義の本文" in s for s in texts))
            self.assertFalse(directory.exists())

    def test_selected_local_zip_only_authorizes_private_materials_for_this_turn(self):
        path = self.archive(self.base / "private.zip", "private lesson")
        original = path.read_bytes()
        self.archive(self.workspace / "uploads" / "unrelated.zip", "unrelated")
        job = self.run_turn([], [str(path)])
        self.assertEqual(sum(map(len, self.seen)), 4)
        for (directory, linked, _, texts, granted), in self.seen:
            self.assertFalse(directory.is_relative_to(self.workspace))
            self.assertTrue(linked and granted)
            self.assertTrue(any("private lesson" in s for s in texts))
            self.assertFalse(directory.exists())
        self.assertEqual(path.read_bytes(), original)
        self.seen.clear()
        self.run_turn([], [], job.id)
        self.assertEqual(self.seen, [[], [], [], []])

    def test_legacy_followup_recovers_only_first_turn_attached_upload_chips(self):
        self.archive(self.workspace / "uploads" / "notes.zip", "selected lecture")
        self.archive(self.workspace / "uploads" / "other.zip", "unrelated lecture")
        external = self.archive(self.base / "private.zip", "private lecture")
        prompt = "这里是我讨论的示例：\n📎 `uploads/other.zip`"
        job = Job("debate", prompt, ["claude"], [], {}, self.engine.store_dir)
        job.emit("user", "user", prompt + "\n\n📎 `uploads/notes.zip`\n\n📁 `" + str(external) + "`", "辩论")
        job.finish("done", "info", "结束")
        self.engine.jobs[job.id] = Job.load(str(Path(self.engine.store_dir) / (job.id + ".json")), self.engine.store_dir)
        self.run_turn([], [], job.id)
        self.assertEqual(sum(map(len, self.seen)), 4)
        for (directory, _, index, texts, _), in self.seen:
            self.assertTrue(directory.is_relative_to(self.workspace))
            self.assertIn("notes.zip", index)
            self.assertIn("selected lecture", "\n".join(texts))
            self.assertNotIn("unrelated lecture", "\n".join(texts))
            self.assertNotIn("private lecture", "\n".join(texts))

    def test_legacy_last_turn_structured_upload_survives_reload_and_followup(self):
        archive = self.archive(self.workspace / "uploads" / "more.zip", "additional reading")
        job = Job("direct", "先讨论课题", ["codex"], ["uploads/" + archive.name], {}, self.engine.store_dir)
        job.emit("user", "user", job.prompt, "直接下达")
        job.emit("user", "user", "第二次带讲义\n\n📎 `uploads/more.zip`", "直接下达")
        job.finish("done", "info", "结束")
        self.engine.jobs[job.id] = Job.load(str(Path(self.engine.store_dir) / (job.id + ".json")), self.engine.store_dir)
        self.run_turn([], [], job.id)
        self.assertEqual(sum(map(len, self.seen)), 4)
        self.assertTrue(all("additional reading" in rows[0][3] for rows in self.seen))


if __name__ == "__main__":
    unittest.main()

