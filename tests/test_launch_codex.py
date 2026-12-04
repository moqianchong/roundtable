"""Codex 启动器的等待逻辑（不真的启动 Codex）。运行方式：python tests/test_launch_codex.py"""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "launch_codex", Path(__file__).resolve().parents[1] / "tools" / "launch_codex.pyw")
lc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lc)


class Fake:
    """按脚本给出每次查询时的 (进程集合, 有没有主窗口)。"""
    def __init__(self, states):
        self.states, self.t, self.i = states, 0.0, 0

    def clock(self):
        return self.t

    def sleep(self, dt):
        self.t += dt
        self.i = min(self.i + 1, len(self.states) - 1)

    def pids(self):
        return self.states[self.i][0]

    def window(self, _):
        return self.states[self.i][1]

    def run(self):
        return lc.wait_until_ready(self.clock, self.sleep, self.pids, self.window)


class WaitUntilReady(unittest.TestCase):
    def test_not_running_launches_now(self):
        self.assertEqual(Fake([(set(), False)]).run(), 0.0)

    def test_running_or_in_tray_launches_now(self):
        self.assertEqual(Fake([({1, 2}, True)]).run(), 0.0)

    def test_quitting_waits_until_processes_gone(self):
        # 主窗口已销毁、进程还在 9 个持续 5 秒，然后退完：要等到退完才启动
        states = [({1, 2, 3}, False)] * 20 + [(set(), False)]
        f = Fake(states)
        waited = f.run()
        self.assertGreaterEqual(waited, 5.0)
        self.assertEqual(f.pids(), set())

    def test_starting_up_waits_for_window(self):
        f = Fake([({1}, False)] * 4 + [({1, 2}, True)])
        self.assertAlmostEqual(f.run(), 1.0)

    def test_gives_up_after_max_wait(self):
        f = Fake([({1}, False)])
        self.assertLessEqual(f.run(), lc.MAX_WAIT + 0.3)


if __name__ == "__main__":
    unittest.main()
