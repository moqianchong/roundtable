"""共享目录中运行 python -B tests/test_review_regressions.py -v。
独立的缺陷复现套件，以修复后的行为为断言；正式 55 项单独运行。
使用虚拟时钟、内存 RPC 通知、临时目录，不调用模型。删除用例模拟 Windows 文件共享冲突
与一般写入失败，均要求无法持久化时返回 500，不依赖按本地化错误字符串分流。
HTTP 夹具来自正式 tests/test_server.py，依赖 ServerTests.setUpClass、
doClassCleanups、request、app.ORCH（及其 store_dir 和 workspace）。
ROUNDTABLE_ROOT 指定待测检出目录，业务模块和 HTTP 临时站点均取自该目录。
"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import builtins
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(os.environ.get("ROUNDTABLE_ROOT") or Path(__file__).resolve().parents[1]).resolve()
if __name__ == "__main__":
    print(f"测试对象：{ROOT}", file=sys.stderr, flush=True)
sys.path.append(str(Path(__file__).resolve().parents[1]))  # 本检出根目录（sandbox_tmp 在这里）
import sandbox_tmp  # noqa: E402,F401  （Windows 沙箱下让 tempfile 建的临时目录可写）
sys.path.insert(0, str(ROOT))
import agents
import orchestrator
from orchestrator import Job, Orchestrator


def reply(content, **extra):
    return dict(source="MODEL", type="PLANNER_RESPONSE", status="DONE",
                content=content, **extra)


def wait_for_steps(steps):
    adapter = agents.AntigravityAgent({"stable_seconds": 8})
    clock = Mock()
    elapsed = 0

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    clock.time.side_effect = lambda: elapsed
    clock.sleep.side_effect = advance
    with patch.object(agents, "time", clock), patch.object(adapter, "_read_steps", return_value=steps):
        return adapter._wait_transcript("sample", 45, None, path=__file__)


class GeminiTests(unittest.TestCase):
    def test_long_prompt_keeps_receipt_in_file_only(self):
        adapter = agents.AntigravityAgent({})
        with tempfile.TemporaryDirectory() as folder:
            short, path, token = adapter._prepare_text("x" * 31000, folder, False)
            self.assertTrue(token)
            self.assertNotIn(token, short)
            self.assertNotIn(token, Path(path).name)
            self.assertIn(token, Path(path).read_text(encoding="utf-8"))

    def test_missing_receipt_fails_member(self):
        with self.assertRaises(agents.AgentError):
            agents.AntigravityAgent._check_receipt("unverified reply", "test-receipt")

    def test_custom_model_options_are_allowed(self):
        adapter = agents.AntigravityAgent({"models": ["custom"], "agentapi_model": "custom"})
        with patch.object(adapter, "find", return_value=None), patch.object(adapter, "running", return_value=(False, "test")):
            status = adapter.status(procs=[])
        options = set()
        for family in status.get("families") or []:
            sep = family.get("sep", "-")
            for level in family["levels"] or [""]:
                options.add(family["base"] + sep + level if level else family["base"])
        if not options:
            options.update(status["models"])
        self.assertEqual(options, {"custom"})

    def test_active_tool_survives_four_windows(self):
        with self.assertRaises(agents.AgentTimeout):
            wait_for_steps([{"step_index": 0, "type": "TOOL", "status": "RUNNING"},
                            reply("early", step_index=1)])

    def test_done_supersedes_running(self):
        result = wait_for_steps([{"step_index": 0, "type": "TOOL", "status": s}
                                 for s in ("RUNNING", "DONE")] + [reply("final", step_index=1)])
        self.assertEqual(result, "final")

    def test_only_tool_call_does_not_complete(self):
        with self.assertRaises(agents.AgentTimeout):
            wait_for_steps([reply("working", step_index=0, tool_calls=[{"name": "read"}])])

    def test_empty_final_never_returns_tool_preamble(self):
        try:
            result = wait_for_steps([reply("tool preamble", step_index=0, tool_calls=[{"name": "read"}]),
                                     reply("", step_index=1)])
        except agents.AgentError:
            return
        self.assertNotEqual(result, "tool preamble")

    def test_legacy_final_without_index(self):
        self.assertEqual(wait_for_steps([reply("final")]), "final")


def events(turn_id):
    return [
        {"method": "item/completed", "params": {"threadId": "thread", "turnId": turn_id,
         "completedAtMs": 0, "item": {"id": "item-" + turn_id, "type": "agentMessage", "text": turn_id}}},
        {"method": "turn/completed", "params": {"threadId": "thread",
         "turn": {"id": turn_id, "status": "completed"}}},
    ]


class CodexTests(unittest.TestCase):
    def setUp(self):
        self.ro = {"sandbox": {"type": "readOnly", "networkAccess": False}}
        self.responses = {"thread/resume": self.ro, "turn/start": {"turn": {"id": "current"}},
                          "thread/start": dict(self.ro, thread={"id": "thread"})}
        self.rpc = Mock()
        self.stats = {}

    def run_adapter(self, notes):
        def request(method, params, timeout):
            response = self.responses.get(method, {})
            if isinstance(response, Exception):
                raise response
            return response
        self.rpc.request.side_effect = request
        self.rpc.next_notification.side_effect = notes
        adapter = agents.CodexAgent({"register_project": False})
        with patch.object(adapter, "find", return_value="codex.exe"), \
                patch.object(agents, "_JsonRpc", return_value=self.rpc), \
                patch.object(agents, "_stats", return_value=self.stats), \
                patch.object(agents, "_store") as store:
            store.return_value.get.return_value = "thread"
            store.return_value.label = ""
            return adapter._ask_app_server("p", ".", False, 5, None, "m@high", "k")

    def test_stale_output_and_completion(self):
        self.assertEqual(self.run_adapter(events("previous") + events("current")), "current")

    def test_stale_error(self):
        stale = {"method": "error", "params": {"threadId": "thread", "turnId": "previous",
                 "willRetry": False, "error": {"message": "old turn failed"}}}
        self.assertEqual(self.run_adapter([stale] + events("current")), "current")

    def test_current_error_is_reported(self):
        err = {"threadId": "thread", "turnId": "current", "willRetry": False, "error": {"message": "current error"}}
        with self.assertRaisesRegex(agents.AgentError, "current error"):
            self.run_adapter([{"method": "error", "params": err}] + events("current"))

    def test_global_error_is_reported(self):
        # 兼容现有无归属错误处理；当前 v2 ErrorNotification 的两个 ID 都是必填字段。
        err = {"threadId": None, "willRetry": False, "error": {"message": "global error"}}
        with self.assertRaisesRegex(agents.AgentError, "global error"):
            self.run_adapter([{"method": "error", "params": err}] + events("current"))

    def test_stale_usage(self):
        stale = {"method": "thread/tokenUsage/updated", "params": {"threadId": "thread",
                 "turnId": "previous", "tokenUsage": {"last": {"inputTokens": 123}}}}
        self.assertEqual(self.run_adapter([stale] + events("current")), "current")
        self.assertNotEqual(self.stats.get("context_tokens"), 123)

    def test_malformed_start_is_reported(self):
        self.responses["turn/start"] = {}
        try:
            # 启动通知未给出可验证的本轮 ID，只能回收本地连接并告知调用者后台状态未知。
            with self.assertRaisesRegex(agents.AgentError, "后台.*(未知|无法确认|未确认)|未能确认.*停止"):
                self.run_adapter(events("current"))
        finally:
            self.rpc.close.assert_called_once()
            self.assertNotIn("turn/interrupt", [c.args[0] for c in self.rpc.request.call_args_list])

    def test_model_missing_preserves_thread(self):
        msg = "cannot resume thread old: model not found"
        self.responses["thread/resume"] = agents.RpcError(msg, code=-32602, message=msg)
        with self.assertRaisesRegex(agents.AgentError, "model not found"):
            self.run_adapter(events("current"))
        self.assertNotIn("thread/start", [call.args[0] for call in self.rpc.request.call_args_list])


class UsageTests(unittest.TestCase):
    def test_concurrent_failed_refresh_is_shared(self):
        adapter = agents.CodexAgent({"register_project": False})
        ready = threading.Barrier(4)

        def query():
            ready.wait(timeout=3)
            return adapter.usage()

        def unavailable():
            time.sleep(0.05)  # 同一批调用跨过屏障后，让刷新保持在途。
            return {"ok": False, "note": "offline"}

        with patch.object(agents.USAGE, "get", return_value={}), \
                patch.object(adapter, "_refresh_usage", side_effect=unavailable) as refresh, \
                ThreadPoolExecutor(4) as pool:
            requests = [pool.submit(query) for _ in range(4)]
            self.assertTrue(all(f.result(timeout=5)["ok"] is False for f in requests))
            self.assertEqual(refresh.call_count, 1)


@contextmanager
def unwritable_store(store, *, http_worker=False, sharing_violation=False):
    """拒绝修改临时 jobs 目录；HTTP 用例还需覆盖其专用服务线程。"""
    owner = threading.get_ident()
    root = Path(store).absolute()

    def guarded(fn, paths, writing):
        def call(*args, **kwargs):
            if (http_worker or threading.get_ident() == owner) and writing(*args, **kwargs):
                for p in paths(*args, **kwargs):
                    if isinstance(p, (str, os.PathLike)) and Path(p).absolute().is_relative_to(root):
                        if sharing_violation:
                            raise PermissionError(13, "record busy", str(p), 32)
                        raise PermissionError("read-only test store")
            return fn(*args, **kwargs)
        return call

    def file_path(path, *args, **kwargs):
        return (path,)

    def pair(src, dst, **kwargs):
        return (src, dst)

    def write_mode(path, mode="r", *args, **kwargs):
        return any(c in mode for c in "wax+")

    def write_flags(path, flags, *args, **kwargs):
        return flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)

    with ExitStack() as stack:
        def mutation(*args, **kwargs):
            return True

        for module, name, paths, writing in (
            (builtins, "open", file_path, write_mode), (io, "open", file_path, write_mode),
            (os, "open", file_path, write_flags),
            (os, "remove", file_path, mutation), (os, "unlink", file_path, mutation),
            (os, "rename", pair, mutation), (os, "replace", pair, mutation),
        ):
            stack.enter_context(patch.object(module, name, guarded(getattr(module, name), paths, writing)))
        yield


class DeleteTests(unittest.TestCase):
    def check_unwritable_store(self, state):
        with tempfile.TemporaryDirectory() as folder:
            store = str(Path(folder) / "jobs")
            engine = Orchestrator({}, folder, {}, store)
            job = Job("direct", "sample", [], [], {}, store)
            job.state = state
            engine.jobs[job.id] = job
            job.save()
            with unwritable_store(store), self.assertRaises(OSError) as failure:
                engine.delete(job.id)
            self.assertIsInstance(failure.exception, orchestrator.DeleteFailed)
            self.assertTrue(str(failure.exception).strip())
            self.assertFalse(job.handle.cancelled, "failed deletion cancelled the running job")
            self.assertIs(engine.jobs.get(job.id), job)
            self.assertFalse(job.deleted)
            self.assertTrue(engine.delete(job.id))
            if state == "running":
                self.assertTrue(job.handle.cancelled)
            self.assertNotIn(job.id, Orchestrator({}, folder, {}, store).jobs)

    def test_unwritable_store_keeps_job_retryable(self):
        self.check_unwritable_store("done")

    def test_missing_delete_returns_false(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = Orchestrator({}, folder, {}, str(Path(folder) / "jobs"))
            self.assertIs(engine.delete("abcdef"), False)

    def test_failed_delete_preserves_running_job(self):
        self.check_unwritable_store("running")

    def test_successful_delete_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            store = str(Path(folder) / "jobs")
            engine = Orchestrator({}, folder, {}, store)
            job = Job("direct", "sample", [], [], {}, store)
            job.state = "done"
            engine.jobs[job.id] = job
            job.save()
            with patch("orchestrator.os.remove", side_effect=PermissionError("busy")):
                try:
                    removed = engine.delete(job.id)
                except OSError:
                    removed = False
            reopened = Orchestrator({}, folder, {}, store)
            if removed:
                self.assertNotIn(job.id, reopened.jobs, "reported success but job reappeared")
            else:
                self.assertIn(job.id, engine.jobs, "deletion failed; retry must remain possible")
                self.assertFalse(job.deleted)
                job.title = "retry available"
                job.save()
                self.assertEqual(Orchestrator({}, folder, {}, store).jobs[job.id].title, job.title)
                self.assertTrue(engine.delete(job.id))


class CancelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = Orchestrator({}, folder.name, {}, str(Path(folder.name) / "jobs"))
        self.job = Job("direct", "sample", [], [], {})
        self.engine.jobs[self.job.id] = self.job
        self.assertTrue(callable(getattr(self.engine, "cancel", None)), "缺少 Orchestrator.cancel(id)")

    def test_running_requests_cancellation(self):
        self.assertIs(self.engine.cancel(self.job.id), True)
        self.assertTrue(self.job.handle.cancelled)
        self.assertEqual(self.job.state, "running")

    def test_terminal_is_an_idempotent_success(self):
        for state in ("done", "error", "partial", "cancelled"):
            with self.subTest(state=state):
                self.job.state = state
                with patch.object(self.job.handle, "cancel") as signal:
                    self.assertIs(self.engine.cancel(self.job.id), True)
                    signal.assert_not_called()
                self.assertEqual(self.job.state, state)
                self.assertEqual(self.job.events, [])

    def test_missing_returns_false(self):
        self.assertIs(self.engine.cancel("absent"), False)
        self.assertFalse(self.job.handle.cancelled)


class DeleteHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 使用正式 HTTP 测试的临时站点、令牌和随机端口。
        from importlib.util import module_from_spec, spec_from_file_location
        spec = spec_from_file_location("review_http_fixture", ROOT / "tests/test_server.py")
        fixture = module_from_spec(spec)
        with patch.dict(os.environ, ROUNDTABLE_SOURCE_DIR=str(ROOT), ROUNDTABLE_AGENTS_DIR=str(ROOT)):
            spec.loader.exec_module(fixture)
            cls.addClassCleanup(fixture.ServerTests.doClassCleanups)
            fixture.ServerTests.setUpClass()
        cls.site = fixture.ServerTests("test_host")

    def test_missing_job_is_404(self):
        code, body = self.site.request("/api/job/abcdef/delete", {})
        self.assertEqual(code, 404)
        self.assertTrue(body.get("error"))

    def saved_job(self):
        engine = self.site.app.ORCH
        job = Job("direct", "sample", [], [], {}, engine.store_dir)
        job.state = "done"
        engine.jobs[job.id] = job
        job.save()
        return engine, job

    def test_committed_delete_is_200(self):
        engine, job = self.saved_job()
        code, body = self.site.request(f"/api/job/{job.id}/delete", {})
        self.assertEqual(code, 200)
        self.assertIs(body.get("ok"), True)
        self.assertNotIn(job.id, Orchestrator({}, engine.workspace, {}, engine.store_dir).jobs)

    def check_failed_commit(self, expected_code, sharing_violation):
        engine, job = self.saved_job()
        with unwritable_store(engine.store_dir, http_worker=True, sharing_violation=sharing_violation):
            code, body = self.site.request(f"/api/job/{job.id}/delete", {})
        self.assertEqual(code, expected_code)
        self.assertIsInstance(body.get("error"), str)
        self.assertTrue(body["error"].strip())
        self.assertIs(engine.jobs.get(job.id), job)
        self.assertFalse(job.deleted)

    def test_locked_commit_is_500(self):
        self.check_failed_commit(500, True)

    def test_unwritable_commit_is_500(self):
        self.check_failed_commit(500, False)

    def test_meta_contract(self):
        engine, job = self.saved_job()
        url = f"/api/job/{job.id}/meta"
        for field, value, invalid in (("title", "new-title", 123), ("pinned", True, "yes")):
            with self.subTest(field=field):
                code, body = self.site.request(url, {field:value})
                self.assertEqual(code, 200)
                self.assertEqual(body["job"][field], value)
                code, body = self.site.request(url, {field:invalid})
                self.assertEqual(code, 400)
                self.assertTrue(body.get("error"))
                self.assertEqual(engine.jobs[job.id].summary()[field], value)
                code, body = self.site.request("/api/job/abcdef/meta", {field:value})
                self.assertEqual(code, 404)
                self.assertTrue(body.get("error"))

    def test_cancel_contract(self):
        _, job = self.saved_job()
        job.state = "running"
        code, body = self.site.request(f"/api/cancel/{job.id}", {})
        self.assertEqual(code, 200)
        self.assertIs(body.get("ok"), True)
        self.assertTrue(job.handle.cancelled)
        code, body = self.site.request("/api/cancel/abcdef", {})
        self.assertEqual(code, 404)
        self.assertTrue(body.get("error"))

    def test_busy_record_does_not_get_a_false_success_response(self):
        engine = self.site.app.ORCH
        job = Job("direct", "sample", [], [], {}, engine.store_dir)
        job.state = "done"
        engine.jobs[job.id] = job
        job.save()
        with patch("orchestrator.os.remove", side_effect=PermissionError("busy")):
            code, body = self.site.request(f"/api/job/{job.id}/delete", {})
        if code == 200 and body.get("ok"):
            reopened = Orchestrator({}, engine.workspace, {}, engine.store_dir)
            self.assertNotIn(job.id, reopened.jobs)
        else:
            self.assertGreaterEqual(code, 400)
            self.assertTrue(body.get("error"))
            self.assertIn(job.id, engine.jobs)
            self.assertFalse(job.deleted)


if __name__ == "__main__":
    unittest.main()
