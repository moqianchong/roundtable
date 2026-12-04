"""Exercise the read-only patch generated for a real adapter call without contacting a model."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agents


class DeepSeekReadScope(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.workspace, self.project, self.reference, self.other = [
            self.base / name for name in ("workspace", "project", "selected reference", "other")
        ]
        for folder in (self.workspace, self.project, self.reference, self.other):
            folder.mkdir()
            (folder / "README.md").write_text(folder.name, encoding="utf-8")
        self.file = self.other / "selected.md"
        self.file.write_text("selected", encoding="utf-8")

    def launch_patch(self, write):
        agent = agents.DeepSeekAgent({"project_dir": str(self.project), "register_project": False})
        captured = {}
        def capture(cmd, prompt, cwd, *args, **kwargs):
            captured["cmd"] = cmd
            captured["patch"] = Path(cmd[cmd.index("--patch") + 1]).read_text(encoding="utf-8")
            return "result"
        with mock.patch.object(agent, "find", return_value="test-dsh"), \
                mock.patch.object(agent, "_paths", return_value=("test-dsh", "test-cli")), \
                mock.patch.object(agent, "_run_events", side_effect=capture):
            agent.ask("review", str(self.workspace), write, 60, model="deepseek-flash@max",
                      sessions=agents.ConversationSessions({}, lambda: None), extra_dirs=[str(self.reference)],
                      read_paths=[str(self.file)])
        return captured

    def test_write_preserves_native_mode_and_registration(self):
        launch = self.launch_patch(True)
        self.assertNotIn("roundtableReadScope", launch["patch"])
        self.assertIn("workspace-write", launch["cmd"])
        self.assertIn(str(self.reference), launch["cmd"])

    def test_read_only_adapter_enforces_actual_selected_scope(self):
        launch = self.launch_patch(False)
        self.assertIn("read-only", launch["cmd"])
        self.assertNotIn("--add-dir", launch["cmd"])  # Native DSH treats this as a writable grant.
        self.assertIn("inject: [headlessStartup, roundtableReadScope]", launch["patch"])
        for row in ("agent-instructions", "skill-filesystem", "tool-executor-ptc"):
            self.assertIn(f"- id: {row}\n  disabled: true", launch["patch"])
        roots = json.loads(next(line.split("roots: ", 1)[1] for line in launch["patch"].splitlines()
                                if line.strip().startswith("roots: ")))
        self.assertEqual(set(map(Path, roots)), {self.workspace, self.project, self.reference, self.file})
        plugin = (ROOT / "tools/dsh_read_scope.mjs").as_uri()
        self.assertIn(plugin, launch["patch"])
        code = r"""
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { symlinkSync } from 'node:fs'
const [moduleURL, config, cwd, workspace, selected, file, other] = process.argv.slice(1)
const { apply } = await import(moduleURL)
let guard, created, ready = false
const ctx = {
  tools: {
    guard(check) { guard = check },
    get(name) { return ['read','grep','glob','web_search','pwsh','workflow'].includes(name) }
  },
  workingDirectory: { get(session) { return session.cwd } },
  on(event, callback) { if (event === 'agent/created') created = callback },
  provide(key) { assert.equal(key, 'roundtableReadScope'); assert.equal(typeof guard, 'function'); ready = true }
}
apply(ctx, {roots:JSON.parse(config)})
assert(ready)
let allow
created({agent:{ctx:{tools:{restrict(mask) { allow = mask.allow }}}}})
assert.deepEqual(allow.sort(), ['glob','grep','read','web_search'])
let unsafeReady = false
assert.throws(() => apply({...ctx, tools:{}, provide() { unsafeReady = true }}, {roots:JSON.parse(config)}))
assert.equal(unsafeReady, false)
const check = (name, args, dir = cwd) => guard({name, arguments:args, agent:{session:{cwd:dir}}})
for (const name of ['read','read_image']) {
  for (const p of [file, join(workspace,'README.md'), join(selected,'README.md'), 'README.md']) {
    assert.equal(check(name,{file_path:p}), undefined, name+' '+p)
  }
  assert(check(name,{file_path:join(other,'README.md')}))
  assert(check(name,{file_path:'README.md'}, other)) // Resumed session with a different working directory.
}
for (const name of ['grep','glob']) {
  assert.equal(check(name,{pattern:'README', path:selected}), undefined)
  assert(check(name,{pattern:'README', path:other}))
  assert(check(name,{pattern:'README'},other))
}
const link = join(selected,'link')
symlinkSync(other, link, process.platform==='win32' ? 'junction' : 'dir')
assert(check('read',{file_path:join(link,'README.md')}))
assert(check('grep',{pattern:'README',path:link}))
assert(check('read',{file_path:'../other/README.md'}))
assert(check('working_directory',{cd:other}))
assert.equal(check('working_directory',{}), undefined)
for (const name of ['pwsh','bash','write','subagent','workflow','future_file_tool']) assert(check(name,{}), name)
assert.equal(check('web_search',{query:'fixture'}),undefined)
assert.equal(check('web_fetch',{url:'https://example.org/'}),undefined)
assert(check('web_fetch',{url:'file://'+file}))
"""
        run = subprocess.run(["node", "--input-type=module", "-e", code, plugin, json.dumps(roots),
                              str(self.project), str(self.workspace), str(self.reference), str(self.file),
                              str(self.other)], cwd=self.base, capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
