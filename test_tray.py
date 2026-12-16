import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
import threading
import time
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import main
import tray_app


def wait_for(predicate, timeout=12.0, interval=0.02, message="timeout"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(message)


def wait_snapshot(control, predicate, timeout=12.0):
    return wait_for(lambda: (lambda snap: snap if predicate(snap) else None)(
        control.snapshot()), timeout,
        message=f"snapshot timeout: {control.snapshot()}")


def synthetic(color, width=160, height=120):
    return ["-re", "-f", "lavfi", "-i",
            f"color={color}:s={width}x{height}:r=5"]


def processes_with(run):
    found = []
    if not run:
        return found
    import psutil
    for process in psutil.process_iter(["cmdline"]):
        try:
            cmdline = " ".join(process.info["cmdline"] or [])
        except (psutil.Error, OSError):
            continue
        if run in cmdline:
            found.append(process.pid)
    return found


class TrayStatusTests(unittest.TestCase):
    def test_colors_and_status_follow_counts_and_state(self):
        cases = [
            ({"state": "recording", "total": 2, "recording": 2, "failed": 0},
             "green", "正在录制"),
            ({"state": "recording", "total": 2, "recording": 1, "failed": 1},
             "yellow", "部分失败重试"),
            ({"state": "recording", "total": 2, "recording": 0, "failed": 1},
             "yellow", "部分失败重试"),
            ({"state": "recording", "total": 2, "recording": 0, "failed": 2},
             "red", "全部失败重试"),
            ({"state": "starting", "total": 2, "recording": 0, "failed": 0},
             "yellow", "正在启动"),
            ({"state": "paused", "total": 2, "recording": 0, "failed": 0},
             "gray", "已暂停"),
            ({"state": "pausing", "total": 2, "recording": 2, "failed": 0},
             "gray", "正在暂停"),
            ({"state": "waiting", "total": 0, "recording": 0, "failed": 0},
             "gray", "等待显示器"),
            ({"state": "blocked", "total": 2, "recording": 0, "failed": 0},
             "red", "已禁止录屏（有7天前录像）"),
            ({"state": "error", "total": 0, "recording": 0, "failed": 0},
             "gray", "异常退出"),
        ]
        for snapshot, color, text in cases:
            with self.subTest(snapshot=snapshot):
                self.assertEqual(tray_app.tray_color(snapshot), color)
                self.assertEqual(tray_app.status_text(snapshot), text)

    def test_tooltip_contains_all_fields_and_fits_windows_limit(self):
        snapshot = {"state": "recording", "total": 3, "recording": 2,
                    "failed": 1}
        tooltip = tray_app.format_tooltip(snapshot, 3661, 12.34)
        for text in ("全天录屏", "部分失败重试", "录制：2/3 屏",
                     "已运行：01:01:01", "12.3 GB"):
            self.assertIn(text, tooltip)
        self.assertLessEqual(len(tooltip), 127)
        self.assertEqual(tray_app.format_uptime(90061), "1天 01:01:01")
        self.assertIn("未知", tray_app.format_tooltip(snapshot, 0, None))
        blocked_tip = tray_app.format_tooltip(
            {"state": "blocked", "total": 2, "recording": 0, "failed": 0},
            3600, 10.0)
        self.assertIn("已禁止录屏（有7天前录像）", blocked_tip)
        self.assertLessEqual(len(blocked_tip), 127)


class FakeIcon:
    def __init__(self):
        self.visible = False
        self.title = ""
        self.icon = None
        self.stopped = 0

    def update_menu(self):
        pass

    def stop(self):
        self.stopped += 1


class TrayAppTests(unittest.TestCase):
    def test_refresh_updates_mock_icon_and_toggle_label(self):
        control = main.Control(started=time.monotonic() - 5)
        control.publish(state="recording", total=2, recording=2, failed=0)
        icon = mock.Mock()
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            app = tray_app.TrayApp(control, base=Path(tmp), icon=icon)
            self.assertEqual(app.refresh(), "green")
            self.assertIn("全天录屏", icon.title)
            self.assertIn("2/2", icon.title)
            self.assertIsNotNone(icon.icon)
            self.assertFalse(icon.update_menu.called)
            self.assertEqual(app.pause_label(), "暂停录制")
            app.toggle_pause()
            self.assertTrue(icon.update_menu.called)
            self.assertTrue(control.pause_requested)
            self.assertEqual(app.pause_label(), "恢复录制")
            app.toggle_pause()
            self.assertFalse(control.pause_requested)
            self.assertEqual(app.pause_label(), "暂停录制")

    def test_open_directories_use_local_today_and_logs(self):
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            base = Path(tmp)
            app = tray_app.TrayApp(main.Control(), base=base)
            with mock.patch.object(tray_app.os, "startfile") as startfile:
                app.open_recordings()
                today = base / "recordings" / datetime.now().strftime("%Y-%m-%d")
                startfile.assert_called_once_with(str(today))
                self.assertTrue(today.is_dir())
                startfile.reset_mock()
                app.open_logs()
                startfile.assert_called_once_with(str(base / "logs"))
                self.assertTrue((base / "logs").is_dir())

    def test_duplicate_instance_mutex_is_exclusive(self):
        name = (f"Local\\RecordScreenTrayTest-{os.getpid()}-"
                f"{time.monotonic_ns()}")
        first = tray_app._create_mutex(name)
        self.assertTrue(first)
        try:
            self.assertIsNone(tray_app._create_mutex(name))
        finally:
            tray_app._close_mutex(first)
        third = tray_app._create_mutex(name)
        self.assertTrue(third)
        tray_app._close_mutex(third)

    def test_worker_failure_stops_icon_and_is_logged(self):
        def boom(*args, **kwargs):
            raise RuntimeError("synthetic worker failure")

        control = main.Control()
        icon = FakeIcon()
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            app = tray_app.TrayApp(control, base=Path(tmp), cfg={}, icon=icon,
                                   record_factory=boom)
            with mock.patch.object(tray_app, "log") as log:
                app.start_recording()
                self.assertTrue(app._worker_done.wait(5))
                self.assertTrue(control.stop_requested())
                snapshot = control.snapshot()
                self.assertEqual(snapshot["state"], "error")
                self.assertIn("synthetic worker failure", snapshot["error"])
                self.assertEqual(icon.stopped, 1)
                messages = [str(call.args[0]) for call in log.call_args_list]
                self.assertTrue(any("录制线程异常" in item for item in messages))

    def test_setup_shows_icon_before_recording_starts(self):
        control = main.Control()
        icon = FakeIcon()
        seen = []
        started = threading.Event()

        def fake_record(*args, **kwargs):
            seen.append(icon.visible)
            started.set()
            control = kwargs["control"]
            while not control.stop_requested():
                time.sleep(0.02)

        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            app = tray_app.TrayApp(control, base=Path(tmp), cfg={}, icon=icon,
                                   record_factory=fake_record,
                                   refresh_seconds=60)
            app.setup(icon)
            self.assertTrue(started.wait(5))
            self.assertEqual(seen, [True])
            app.request_quit()
            wait_for(lambda: icon.stopped == 1, timeout=5)
            app.shutdown(timeout=5)
            self.assertEqual(icon.stopped, 1)
            self.assertFalse(app.record_thread.is_alive())

    def test_fallback_log_records_startup_failure(self):
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            try:
                raise RuntimeError("模拟启动失败")
            except RuntimeError:
                tray_app._fallback_log(Path(tmp))
            text = (Path(tmp) / "logs" / "tray.log").read_text(
                encoding="utf-8")
            self.assertIn("模拟启动失败", text)

    def test_logging_works_when_stdio_is_missing(self):
        code = "\n".join([
            "import sys",
            "from pathlib import Path",
            "import tray_app",
            "sys.stdout = None",
            "sys.stderr = None",
            "tray_app.setup_logging(Path(sys.argv[1]))",
            'print("pythonw 模拟输出")',
            'tray_app.log("模拟异常")',
        ])
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            env = dict(os.environ, PYTHONPATH=str(main.ROOT),
                       PYTHONIOENCODING="utf-8")
            subprocess.run([sys.executable, "-c", code, tmp],
                           cwd=main.ROOT, env=env, check=True, timeout=20)
            text = (Path(tmp) / "logs" / "tray.log").read_text(
                encoding="utf-8")
            self.assertIn("pythonw 模拟输出", text)
            self.assertIn("模拟异常", text)


class RecordHarness(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory(dir=main.ROOT, prefix=".test-run-")
        self.base = Path(self._tmp.name)
        self.control = main.Control()
        self.thread = None
        self.errors = []
        self.run = None

    def tearDown(self):
        self.control.request_stop()
        if self.thread is not None:
            self.thread.join(20)
        self._tmp.cleanup()
        self.assertEqual(self.errors, [])

    def start(self, screens, cfg, sources, provider=None):
        def worker():
            try:
                self.run = main.record(screens, cfg, self.base, None, sources,
                                       screen_provider=provider,
                                       control=self.control)
            except BaseException as exc:
                self.errors.append(exc)

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()
        wait_snapshot(self.control, lambda snap: snap.get("run") is not None)
        self.run = self.control.snapshot()["run"]
        return self.thread

    def stop_and_join(self, timeout=20):
        self.control.request_stop()
        if self.thread is not None:
            self.thread.join(timeout)
        self.assertFalse(self.thread.is_alive())
        return self.run

    def assert_no_leftovers(self):
        self.assertEqual(processes_with(self.run), [])


class PauseResumeTests(RecordHarness):
    def test_pause_stops_all_and_suppresses_retry_then_resume_restarts(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("A", 0, 0, 160, 120),
                   main.Screen("B", 160, 0, 160, 120)]
        ready = {"value": False}
        calls = {"A": 0, "B": 0}

        def source(name, color):
            def make():
                calls[name] += 1
                if not ready["value"]:
                    return ["-f", "lavfi", "-i", "no_such_source=1"]
                return synthetic(color)
            return make

        sources = {"A": source("A", "red"), "B": source("B", "blue")}
        with mock.patch.multiple(main, START_SETTLE=0.15, RETRY_MIN=0.15,
                                 RETRY_MAX=0.2, DETECT_INTERVAL=0.05):
            self.start(screens, cfg, sources)
            wait_for(lambda: calls["A"] >= 2 and calls["B"] >= 2)
            failed = wait_snapshot(
                self.control,
                lambda snap: (snap["state"] == "recording"
                              and snap["failed"] == 2
                              and snap["recording"] == 0))
            self.assertEqual(tray_app.tray_color(failed), "red")

            self.control.request_pause()
            paused = wait_snapshot(self.control,
                                   lambda snap: snap["state"] == "paused")
            self.assertEqual(paused["recording"], 0)
            self.assertEqual(tray_app.tray_color(paused), "gray")
            frozen = dict(calls)
            time.sleep(0.6)
            self.assertEqual(calls, frozen)
            self.assertEqual(self.control.snapshot()["state"], "paused")
            self.assert_no_leftovers()

            ready["value"] = True
            self.control.request_resume()
            resumed = wait_snapshot(
                self.control,
                lambda snap: (snap["state"] == "recording"
                              and snap["recording"] == 2
                              and snap["total"] == 2))
            self.assertEqual(tray_app.tray_color(resumed), "green")
            self.assertGreater(calls["A"], frozen["A"])
            self.assertGreater(calls["B"], frozen["B"])
            self.assertNotEqual(resumed["session"], resumed["run"])

        self.stop_and_join()
        self.assert_no_leftovers()
        for name in ("A", "B"):
            self.assertTrue(list(
                self.base.glob(f"recordings/*/{name}/*_{self.run}*.mkv")))

    def test_pause_blocks_provider_then_resume_rechecks_layout(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        initial = [main.Screen("A", 0, 0, 160, 120),
                   main.Screen("B", 160, 0, 160, 120)]
        moved = [main.Screen("A", 320, 200, 320, 240),
                 main.Screen("B", 160, 0, 160, 120)]
        state = {"screens": initial, "calls": 0}

        def provider():
            state["calls"] += 1
            return list(state["screens"])

        sources = {"A": synthetic("red"), "B": synthetic("blue")}
        with mock.patch.multiple(main, START_SETTLE=0.15, RETRY_MIN=0.15,
                                 RETRY_MAX=0.2, DETECT_INTERVAL=0.05):
            with mock.patch.object(main, "command",
                                   wraps=main.command) as command:
                self.start(initial, cfg, sources, provider)
                wait_snapshot(self.control,
                              lambda snap: (snap["state"] == "recording"
                                            and snap["recording"] == 2))
                self.control.request_pause()
                wait_snapshot(self.control,
                              lambda snap: snap["state"] == "paused")
                calls = state["calls"]
                state["screens"] = moved
                time.sleep(0.4)
                self.assertEqual(state["calls"], calls)

                self.control.request_resume()
                resumed = wait_snapshot(
                    self.control,
                    lambda snap: (snap["state"] == "recording"
                                  and snap["recording"] == 2))
                new_session = f"{self.run}-r1"
                self.assertEqual(resumed["session"], new_session)
                geometry = [(call.args[1].name, call.args[1].x, call.args[1].y,
                             call.args[1].width, call.args[1].height,
                             call.args[4]) for call in command.call_args_list]
                self.assertIn(("A", 0, 0, 160, 120, self.run), geometry)
                self.assertIn(("A", 320, 200, 320, 240, new_session), geometry)
                for item in geometry:
                    if item[0] == "A" and item[1:5] == (320, 200, 320, 240):
                        self.assertEqual(item[5], new_session)

        self.stop_and_join()
        self.assert_no_leftovers()
        wait_for(lambda: list(
            self.base.glob(f"recordings/*/A/*_{self.run}-r1.mkv")))
        for session in (self.run, f"{self.run}-r1"):
            self.assertTrue(list(
                self.base.glob(f"recordings/*/A/*_{session}.mkv")))


class ExitCleanupTests(RecordHarness):
    def test_exit_while_recording_cleans_processes(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("A", 0, 0, 160, 120)]
        with mock.patch.multiple(main, START_SETTLE=0.15):
            self.start(screens, cfg, {"A": synthetic("red")})
            wait_snapshot(self.control,
                          lambda snap: snap["recording"] == 1)
        self.stop_and_join()
        self.assertEqual(self.control.snapshot()["state"], "stopped")
        self.assert_no_leftovers()

    def test_exit_while_paused_cleans_processes(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("A", 0, 0, 160, 120)]
        with mock.patch.multiple(main, START_SETTLE=0.15):
            self.start(screens, cfg, {"A": synthetic("red")})
            wait_snapshot(self.control,
                          lambda snap: snap["recording"] == 1)
            self.control.request_pause()
            wait_snapshot(self.control, lambda snap: snap["state"] == "paused")
            self.assert_no_leftovers()
        elapsed = time.monotonic()
        self.stop_and_join()
        self.assertLess(time.monotonic() - elapsed, 5)
        self.assertEqual(self.control.snapshot()["state"], "stopped")
        self.assert_no_leftovers()

    def test_exit_while_waiting_for_display_cleans_processes(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        with mock.patch.multiple(main, DETECT_INTERVAL=0.05):
            self.start([], cfg, None, provider=lambda: [])
            wait_snapshot(self.control, lambda snap: snap["state"] == "waiting")
        self.stop_and_join()
        self.assertEqual(self.control.snapshot()["state"], "stopped")
        self.assert_no_leftovers()

    def test_exit_while_retrying_cleans_processes(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("A", 0, 0, 160, 120)]
        calls = {"n": 0}

        def bad():
            calls["n"] += 1
            return ["-f", "lavfi", "-i", "no_such_source=1"]

        with mock.patch.multiple(main, START_SETTLE=0.15, RETRY_MIN=0.15,
                                 RETRY_MAX=0.2):
            self.start(screens, cfg, {"A": bad})
            wait_for(lambda: calls["n"] >= 2)
        self.stop_and_join()
        self.assertEqual(self.control.snapshot()["state"], "stopped")
        self.assert_no_leftovers()

    def test_exit_during_launch_settle_is_prompt(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="auto")
        screens = [main.Screen("A", 0, 0, 160, 120)]
        calls = {"n": 0}

        def bad():
            calls["n"] += 1
            return ["-f", "lavfi", "-i", "no_such_source=1"]

        with mock.patch.multiple(main, START_SETTLE=3.0):
            self.start(screens, cfg, {"A": bad})
            wait_for(lambda: calls["n"] >= 1)
            begin = time.monotonic()
            self.stop_and_join(timeout=6)
            self.assertLess(time.monotonic() - begin, 2.5)
        self.assertEqual(self.control.snapshot()["state"], "stopped")
        self.assert_no_leftovers()

    def test_pause_during_launch_settle_is_prompt_and_blocks_retry(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="auto")
        screens = [main.Screen("A", 0, 0, 160, 120)]
        calls = {"n": 0}

        def bad():
            calls["n"] += 1
            return ["-f", "lavfi", "-i", "no_such_source=1"]

        with mock.patch.multiple(main, START_SETTLE=3.0):
            self.start(screens, cfg, {"A": bad})
            wait_for(lambda: calls["n"] >= 1)
            begin = time.monotonic()
            self.control.request_pause()
            wait_snapshot(self.control, lambda snap: snap["state"] == "paused")
            self.assertLess(time.monotonic() - begin, 2.5)
            frozen = calls["n"]
            time.sleep(0.4)
            self.assertEqual(calls["n"], frozen)
        self.stop_and_join()
        self.assertEqual(self.control.snapshot()["state"], "stopped")
        self.assert_no_leftovers()


if __name__ == "__main__":
    unittest.main()