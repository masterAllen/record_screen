import psutil
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import main


class RecorderTests(unittest.TestCase):
    def test_scaling(self):
        for w, h, target, expected in [
            (2560, 1440, 1080, (1920, 1080)), (1920, 1080, 720, (1280, 720)),
            (1440, 2560, 1080, (1080, 1920)), (1280, 800, 1080, (1280, 800)),
        ]:
            self.assertEqual(main.Screen("A", 0, 0, w, h).size(target), expected)

    def test_negative_offset_and_defaults(self):
        cfg = dict(main.settings(), segment_seconds=600, fps=5)
        args = main.command("ffmpeg", main.Screen("B", -1920, -500, 1920, 1080),
                            cfg, "cpu", "example")
        for option, value in [("-offset_x", "-1920"), ("-offset_y", "-500"),
                              ("-segment_time", "600"), ("-framerate", "5")]:
            self.assertEqual(args[args.index(option) + 1], value)
        self.assertIn("/B/", args[-1])
        self.assertIn("-n", args)
        self.assertTrue(args[-1].endswith("_example.mkv"))

    def test_calendar(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            main.prepare(root, [main.Screen("A", 0, 0, 320, 240)], datetime(2026, 12, 31))
            for date in ("2026-12-31", "2027-01-01"):
                self.assertTrue((root / date / "A").is_dir())

    def test_three_streams(self):
        # Only synthetic inputs. Decode every segment and verify its screen by colour.
        ff = main.imageio_ffmpeg.get_ffmpeg_exe()
        colors = ("red", "lime", "blue")
        screens = [main.Screen(c, 0, 0, 320, 240) for c in colors]
        sources = {c: ["-re", "-f", "lavfi", "-i", f"color={c}:s=320x240:r=5"]
                   for c in colors}
        cfg = dict(main.settings(), segment_seconds=4, fps=5, encoder="cpu")
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            root = Path(tmp)
            main.record(screens, cfg, root, 8, sources)
            for index, color in enumerate(colors):
                files = sorted(root.glob(f"recordings/*/{color}/*.mkv"))
                self.assertGreaterEqual(len(files), 2)
                frames = 0
                for file in files:
                    data = subprocess.check_output(
                        [ff, "-v", "error", "-xerror", "-i", str(file), "-vf", "scale=1:1",
                         "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
                    self.assertGreater(len(data), 0)
                    self.assertGreater(min(data[index::3]), 220)
                    frames += len(data) // 3
                self.assertGreaterEqual(frames, 35)

    def test_retry_prefers_last_successful_mode(self):
        cfg = dict(main.settings(), encoder="auto")
        self.assertEqual(main.mode_order(cfg), ["nvenc-d3d11", "nvenc", "cpu"])
        self.assertEqual(main.mode_order(cfg, "nvenc"), ["nvenc", "nvenc-d3d11", "cpu"])
        self.assertEqual(main.mode_order(cfg, "cpu"), ["cpu", "nvenc-d3d11", "nvenc"])

    def test_retry_delay_stays_finite_and_capped(self):
        self.assertEqual(main.retry_delay(1600), main.RETRY_MAX)
        self.assertEqual(main.retry_delay(1000000), main.RETRY_MAX)

    def test_one_stream_restart_does_not_restart_healthy(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("healthy", 0, 0, 160, 120),
                   main.Screen("flaky", 0, 0, 160, 120)]
        calls = {"n": 0}

        def flaky_source():
            calls["n"] += 1
            return ["-re", "-f", "lavfi", "-i", "color=lime:s=160x120:r=5:d=1"]

        sources = {
            "healthy": ["-re", "-f", "lavfi", "-i", "color=red:s=160x120:r=5"],
            "flaky": flaky_source,
        }
        with mock.patch.multiple(main, START_SETTLE=0.2, RETRY_MIN=0.15, RETRY_MAX=0.3):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                run = main.record(screens, cfg, root, 4, sources)
                healthy_log = (root / "logs" / f"{run}_healthy.log").read_text(
                    encoding="utf-8", errors="replace")
                flaky_log = (root / "logs" / f"{run}_flaky.log").read_text(
                    encoding="utf-8", errors="replace")
                self.assertEqual(healthy_log.count("start mode="), 1)
                self.assertGreater(flaky_log.count("start mode="), 1)
                self.assertGreaterEqual(calls["n"], 2)
                self.assertTrue(list(root.glob(f"recordings/*/healthy/*_{run}.mkv")))
                self.assertTrue(list(root.glob(f"recordings/*/flaky/*_{run}.mkv")))

    def test_all_streams_fail_then_recover(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("A", 0, 0, 160, 120),
                   main.Screen("B", 0, 0, 160, 120)]
        calls = {"A": 0, "B": 0}

        def source(name, color):
            def make():
                calls[name] += 1
                if calls[name] <= 4:
                    return ["-f", "lavfi", "-i", "no_such_source=1"]
                return ["-re", "-f", "lavfi", "-i", f"color={color}:s=160x120:r=5"]
            return make

        sources = {"A": source("A", "red"), "B": source("B", "blue")}
        with mock.patch.multiple(main, START_SETTLE=0.4, RETRY_MIN=0.1, RETRY_MAX=0.2):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                run = main.record(screens, cfg, root, 3, sources)
                for name in ("A", "B"):
                    self.assertGreaterEqual(calls[name], 5)
                    log = (root / "logs" / f"{run}_{name}.log").read_text(
                        encoding="utf-8", errors="replace")
                    self.assertGreaterEqual(log.count("start mode="), 5)
                    self.assertTrue(list(root.glob(f"recordings/*/{name}/*_{run}.mkv")))

    def test_persistent_failure_can_stop_without_leftovers(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("bad", 0, 0, 160, 120)
        sources = {"bad": lambda: ["-f", "lavfi", "-i", "no_such_source=1"]}
        run = None
        with mock.patch.multiple(main, START_SETTLE=0.4, RETRY_MIN=0.1, RETRY_MAX=0.2):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                begin = time.monotonic()
                run = main.record([screen], cfg, root, 1, sources)
                self.assertLess(time.monotonic() - begin, 8)
                self.assertEqual(list(root.glob("recordings/*/*/*.mkv")), [])
                log = (root / "logs" / f"{run}_bad.log").read_text(
                    encoding="utf-8", errors="replace")
                self.assertGreaterEqual(log.count("start mode="), 1)
        leftovers = []
        for process in psutil.process_iter(["cmdline"]):
            try:
                cmdline = " ".join(process.info["cmdline"] or [])
            except (psutil.Error, OSError):
                continue
            if run and run in cmdline:
                leftovers.append(process.pid)
        self.assertEqual(leftovers, [])

    def test_keyboard_interrupt_stops_retry_loop(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screens = [main.Screen("healthy", 0, 0, 160, 120),
                   main.Screen("bad", 0, 0, 160, 120)]
        sources = {
            "healthy": ["-re", "-f", "lavfi", "-i", "color=red:s=160x120:r=5"],
            "bad": lambda: ["-f", "lavfi", "-i", "no_such_source=1"],
        }
        real_sleep = time.sleep
        calls = {"n": 0}

        def interrupt(delay):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise KeyboardInterrupt
            real_sleep(delay)

        run = None
        with mock.patch.multiple(main, START_SETTLE=0.2, RETRY_MIN=0.1, RETRY_MAX=0.2):
            with mock.patch.object(main.time, "sleep", side_effect=interrupt):
                with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                    root = Path(tmp)
                    run = main.record(screens, cfg, root, None, sources)
                    self.assertGreaterEqual(calls["n"], 2)
                    self.assertTrue((root / "logs" / f"{run}_bad.log").is_file())
                    self.assertTrue((root / "logs" / f"{run}_healthy.log").is_file())
        leftovers = []
        for process in psutil.process_iter(["cmdline"]):
            try:
                cmdline = " ".join(process.info["cmdline"] or [])
            except (psutil.Error, OSError):
                continue
            if run and run in cmdline:
                leftovers.append(process.pid)
        self.assertEqual(leftovers, [])

    def test_transient_popen_error_waits_and_recovers(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("popen", 0, 0, 160, 120)
        sources = {"popen": ["-re", "-f", "lavfi", "-i", "color=red:s=160x120:r=5"]}
        real_popen = subprocess.Popen
        calls = {"n": 0}

        def flaky_popen(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise OSError(5, "simulated capture permission")
            return real_popen(*args, **kwargs)

        with mock.patch.multiple(main, START_SETTLE=0.4, RETRY_MIN=0.1, RETRY_MAX=0.2):
            with mock.patch.object(main.sp, "Popen", side_effect=flaky_popen):
                with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                    root = Path(tmp)
                    run = main.record([screen], cfg, root, 3, sources)
                    self.assertGreaterEqual(calls["n"], 3)
                    self.assertTrue(list(root.glob(f"recordings/*/popen/*_{run}.mkv")))




class DisplayIdentityTests(unittest.TestCase):
    DEVICE = r"\\?\DISPLAY#AOC2790#4&81e161&0&UID4145#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}"

    @staticmethod
    def edid(serial=None):
        data = bytearray(128)
        block = bytearray(b"\x00\x00\x00\xff\x00" + b" " * 13)
        if serial is not None:
            text = serial.encode("ascii")
            block[5:5 + len(text)] = text
        data[54:72] = block
        return bytes(data)

    def test_edid_serial_reads_0xff_text(self):
        self.assertEqual(main.edid_serial(self.edid("HAVP4HA002681")), "HAVP4HA002681")
        self.assertEqual(main.device_parts(self.DEVICE),
                         ("AOC2790", "4&81e161&0&UID4145"))
        for value in (None, "", "0", "000", "   "):
            self.assertEqual(main.edid_serial(self.edid(value)), "")

    def test_identity_uses_serial_then_edid_hash(self):
        self.assertEqual(main.physical_identity(self.DEVICE, self.edid("HAVP4HA002681")),
                         "AOC2790_HAVP4HA002681")
        fallback = main.physical_identity(self.DEVICE, self.edid(None))
        self.assertRegex(fallback, r"^AOC2790_[0-9a-f]{8}$")
        self.assertEqual(fallback, main.physical_identity(self.DEVICE, self.edid(None)))
        zero = main.physical_identity(self.DEVICE, self.edid("0"))
        self.assertRegex(zero, r"^AOC2790_[0-9a-f]{8}$")
        no_edid = main.physical_identity(self.DEVICE, b"")
        self.assertRegex(no_edid, r"^AOC2790_[0-9a-f]{8}$")
        self.assertNotEqual(no_edid, fallback)

    def test_missing_metadata_degrades_safely(self):
        first = main.physical_identity("", b"", "DISPLAY1")
        second = main.physical_identity("", b"", "DISPLAY2")
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith("DISPLAY_"))
        dirty = main.safe_component('AOC/27" A B\\C:D*E?F<G>H|I')
        for value in (first, second, dirty):
            for char in '<>:"/\\|?*':
                self.assertNotIn(char, value)

    def test_identity_conflicts_get_distinct_directories(self):
        items = [("AOC2790_HAVP4HA002681", "dev-a"),
                 ("AOC2790_HAVP4HA002681", "dev-b")]
        names = main.unique_identities(items)
        self.assertEqual(len(set(names)), 2)
        self.assertTrue(all(name.startswith("AOC2790_HAVP4HA002681_") for name in names))
        self.assertEqual(sorted(names),
                         sorted(main.unique_identities(list(reversed(items)))))
        same = main.unique_identities([("X", ""), ("X", "")])
        self.assertEqual(len(set(same)), 2)
        case_names = main.unique_identities([("AOC2790_SER", "a"),
                                             ("aoc2790_ser", "b")])
        self.assertEqual(len({name.casefold() for name in case_names}), 2)

    def test_snapshot_key_ignores_order_and_gdi(self):
        first = main.Screen("A", 0, 0, 100, 100, gdi="DISPLAY1")
        reused = main.Screen("A", 0, 0, 100, 100, gdi="DISPLAY9")
        other = main.Screen("B", 100, 0, 100, 100, gdi="DISPLAY2")
        self.assertEqual(main.snapshot_key([first]), main.snapshot_key([reused]))
        self.assertEqual(main.snapshot_key([first, other]),
                         main.snapshot_key([other, reused]))

    def test_valid_snapshot_accepts_empty_and_rejects_incomplete(self):
        self.assertEqual(main.valid_snapshot([]), [])
        self.assertIsNone(main.valid_snapshot(None))
        screen = main.Screen("A", 0, 0, 100, 100)
        self.assertIsNone(main.valid_snapshot([main.Screen("A", 0, 0, 0, 100)]))
        self.assertIsNone(main.valid_snapshot([screen, screen]))

    def test_command_and_list_use_physical_identity(self):
        cfg = dict(main.settings(), fps=5)
        screen = main.Screen("AOC2790_HAVP4HA002681", 1024, -1440, 2560, 1440,
                             gdi="DISPLAY2")
        args = main.command("ffmpeg", screen, cfg, "cpu", "run")
        self.assertIn("/AOC2790_HAVP4HA002681/", args[-1])
        self.assertNotIn("DISPLAY2", args[-1])
        line = main.screen_line(screen, cfg)
        self.assertIn("DISPLAY2", line)
        self.assertIn("AOC2790_HAVP4HA002681", line)
        self.assertIn("(1024,-1440)", line)


class DynamicDisplayTests(unittest.TestCase):
    @staticmethod
    def synthetic(color, width=160, height=120):
        return ["-re", "-f", "lavfi", "-i",
                f"color={color}:s={width}x{height}:r=5"]

    def test_move_restarts_only_changed_stream_and_ignores_order_and_number(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        first = main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY1")
        second = main.Screen("B", 160, 0, 160, 120, gdi="DISPLAY2")
        first_new = main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY9")
        second_new = main.Screen("B", 240, 80, 320, 240, gdi="DISPLAY8")
        calls = {"n": 0}

        def provider():
            calls["n"] += 1
            return [second, first] if calls["n"] <= 2 else [second_new, first_new]

        sources = {"A": self.synthetic("red"), "B": self.synthetic("blue")}
        with mock.patch.multiple(main, START_SETTLE=0.1, RETRY_MIN=0.1,
                                 RETRY_MAX=0.2, DETECT_INTERVAL=0.05):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                with mock.patch.object(main, "command", wraps=main.command) as command:
                    run = main.record([first, second], cfg, root, 2.5, sources, provider)
                first_log = (root / "logs" / f"{run}_A.log").read_text(
                    encoding="utf-8", errors="replace")
                second_log = (root / "logs" / f"{run}_B.log").read_text(
                    encoding="utf-8", errors="replace")
                self.assertEqual(first_log.count("start mode="), 1)
                self.assertGreaterEqual(second_log.count("start mode="), 2)
                geometry = [(call.args[1].name, call.args[1].x, call.args[1].y,
                             call.args[1].width, call.args[1].height)
                            for call in command.call_args_list]
                self.assertIn(("B", 160, 0, 160, 120), geometry)
                self.assertIn(("B", 240, 80, 320, 240), geometry)
                self.assertEqual([item for item in geometry if item[0] == "A"],
                                 [("A", 0, 0, 160, 120)])
                self.assertGreaterEqual(calls["n"], 4)
                self.assertTrue(list(root.glob(f"recordings/*/A/*_{run}.mkv")))

    def test_empty_screens_wait_and_recover(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY1")
        calls = {"n": 0}

        def provider():
            calls["n"] += 1
            if calls["n"] <= 3:
                return []
            if calls["n"] <= 5:
                return [screen]
            if calls["n"] <= 9:
                return []
            return [main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY7")]

        sources = {"A": self.synthetic("red")}
        with mock.patch.multiple(main, START_SETTLE=0.1, RETRY_MIN=0.1,
                                 RETRY_MAX=0.2, DETECT_INTERVAL=0.05):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                with mock.patch.object(main, "command", wraps=main.command) as command:
                    run = main.record([], cfg, root, 3, sources, provider)
                log = (root / "logs" / f"{run}_A.log").read_text(
                    encoding="utf-8", errors="replace")
                self.assertGreaterEqual(log.count("start mode="), 2)
                self.assertGreaterEqual(command.call_count, 2)
                self.assertGreaterEqual(calls["n"], 11)
                self.assertTrue(list(root.glob(f"recordings/*/A/*_{run}.mkv")))

    def test_detection_errors_and_jitter_keep_existing_stream(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY1")
        moved = main.Screen("A", 300, 100, 320, 240, gdi="DISPLAY2")
        broken = main.Screen("A", 300, 100, 0, 240, gdi="DISPLAY2")
        calls = {"n": 0}

        def provider():
            calls["n"] += 1
            call = calls["n"]
            if call == 1:
                return [main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY2")]
            if call == 2:
                return [moved]
            if call == 3:
                raise RuntimeError("enumeration failed")
            if call == 4:
                return None
            if call == 5:
                return [broken]
            if call == 6:
                return [moved, moved]
            if call == 7:
                return [moved]
            return [main.Screen("A", 0, 0, 160, 120, gdi="DISPLAY2")]

        sources = {"A": self.synthetic("red")}
        with mock.patch.multiple(main, START_SETTLE=0.1, RETRY_MIN=0.1,
                                 RETRY_MAX=0.2, DETECT_INTERVAL=0.05):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                with mock.patch.object(main, "command", wraps=main.command) as command:
                    run = main.record([screen], cfg, root, 2, sources, provider)
                log = (root / "logs" / f"{run}_A.log").read_text(
                    encoding="utf-8", errors="replace")
                self.assertEqual(command.call_count, 1)
                self.assertEqual(log.count("start mode="), 1)
                self.assertGreaterEqual(calls["n"], 9)
                self.assertTrue(list(root.glob(f"recordings/*/A/*_{run}.mkv")))

    def test_empty_startup_and_detection_errors_wait_for_timeout(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        calls = {"n": 0}

        def provider():
            calls["n"] += 1
            if calls["n"] <= 2:
                raise RuntimeError("not ready")
            return []

        with mock.patch.multiple(main, START_SETTLE=0.1, DETECT_INTERVAL=0.05):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                begin = time.monotonic()
                run = main.record([], cfg, root, 4, None, provider)
                elapsed = time.monotonic() - begin
                self.assertLess(elapsed, 8)
                self.assertGreaterEqual(calls["n"], 4)
                self.assertEqual(list(root.glob("recordings/*/*/*.mkv")), [])
                self.assertTrue((root / "recordings").is_dir())
                self.assertTrue((root / "logs").is_dir())
                self.assertTrue(run)

    def test_move_discards_old_retry_coordinates(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("A", 0, 0, 160, 120)
        moved = main.Screen("A", 320, 200, 320, 240)
        provider_calls = {"n": 0}

        def provider():
            provider_calls["n"] += 1
            return [screen] if provider_calls["n"] <= 2 else [moved]

        source_calls = {"n": 0}

        def source():
            source_calls["n"] += 1
            if source_calls["n"] <= 3:
                return ["-f", "lavfi", "-i", "no_such_source=1"]
            return self.synthetic("red")

        sources = {"A": source}
        with mock.patch.multiple(main, START_SETTLE=0.1, RETRY_MIN=0.15,
                                 RETRY_MAX=0.2, DETECT_INTERVAL=0.05):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                root = Path(tmp)
                with mock.patch.object(main, "command", wraps=main.command) as command:
                    run = main.record([screen], cfg, root, 2.5, sources, provider)
                geometry = [(call.args[1].name, call.args[1].x, call.args[1].y,
                             call.args[1].width, call.args[1].height)
                            for call in command.call_args_list]
                self.assertIn(("A", 0, 0, 160, 120), geometry)
                self.assertIn(("A", 320, 200, 320, 240), geometry)
                first_new = geometry.index(("A", 320, 200, 320, 240))
                self.assertTrue(all(item == ("A", 320, 200, 320, 240)
                                    for item in geometry[first_new:]))
                self.assertGreaterEqual(source_calls["n"], 4)
                self.assertTrue(list(root.glob(f"recordings/*/A/*_{run}.mkv")))


class ExpiredVideoPolicyTests(unittest.TestCase):
    @staticmethod
    def synthetic(color, width=160, height=120):
        return ["-re", "-f", "lavfi", "-i",
                f"color={color}:s={width}x{height}:r=5"]

    def test_expired_videos_boundary_and_empty_dirs(self):
        today = date(2026, 12, 16)
        with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
            root = Path(tmp) / "recordings"
            old8 = root / "2026-12-08" / "A" / "old.mkv"
            old7 = root / "2026-12-09" / "A" / "seven.mkv"
            keep6 = root / "2026-12-10" / "A" / "six.mkv"
            keep0 = root / "2026-12-16" / "A" / "today.mkv"
            empty_dir = root / "2026-12-07" / "A"
            non_video = root / "2026-12-07" / "A" / "notes.txt"
            non_date = root / "misc" / "old.mkv"
            for path in (old8, old7, keep6, keep0, non_video, non_date):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"data")
            empty_dir.mkdir(parents=True, exist_ok=True)

            found = main.expired_videos(root, today=today)
            self.assertEqual(found, sorted([old8, old7]))

            old8.unlink()
            old7.unlink()
            self.assertEqual(main.expired_videos(root, today=today), [])

    def test_blocks_recording_at_startup_and_reminds_periodically(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("A", 0, 0, 160, 120)
        sources = {"A": self.synthetic("red")}
        alerts = []
        seen_states = []

        def notifier(files, root):
            alerts.append((len(files), root))

        with mock.patch.multiple(main, START_SETTLE=0.1,
                                 EXPIRED_CHECK_INTERVAL=0.05,
                                 REMINDER_INTERVAL=0.2):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                base = Path(tmp)
                old_day = (datetime.now().date() - timedelta(days=7)).strftime("%Y-%m-%d")
                old_file = base / "recordings" / old_day / "A" / "old.mkv"
                old_file.parent.mkdir(parents=True, exist_ok=True)
                old_file.write_bytes(b"old")
                control = main.Control()
                orig_publish = control.publish

                def capture(**fields):
                    if "state" in fields:
                        seen_states.append(fields["state"])
                    orig_publish(**fields)

                control.publish = capture
                run = main.record([screen], cfg, base, seconds=0.65,
                                  sources=sources, control=control,
                                  notifier=notifier)
                self.assertEqual(list(base.glob(f"recordings/*/*/*_{run}*.mkv")), [])
                self.assertIn("blocked", seen_states)
                self.assertGreaterEqual(len(alerts), 2)
                self.assertEqual(control.snapshot()["state"], "stopped")

    def test_blocks_mid_run_and_auto_resumes_after_cleanup(self):
        cfg = dict(main.settings(), segment_seconds=2, fps=5, encoder="cpu")
        screen = main.Screen("A", 0, 0, 160, 120)
        sources = {"A": self.synthetic("red")}
        alerts = []

        def notifier(files, root):
            alerts.append(len(files))

        def wait_state(control, target, timeout=8.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                snap = control.snapshot()
                if snap["state"] == target:
                    return snap
                time.sleep(0.02)
            raise AssertionError(f"timeout waiting for {target}: {control.snapshot()}")

        with mock.patch.multiple(main, START_SETTLE=0.15,
                                 EXPIRED_CHECK_INTERVAL=0.08,
                                 REMINDER_INTERVAL=60.0):
            with TemporaryDirectory(dir=main.ROOT, prefix=".test-run-") as tmp:
                base = Path(tmp)
                control = main.Control()
                result = {}

                def worker():
                    result["run"] = main.record([screen], cfg, base, None,
                                                sources, control=control,
                                                notifier=notifier)

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()
                try:
                    snap = wait_state(control, "recording")
                    self.assertEqual(snap["recording"], 1)

                    old_day = (datetime.now().date() - timedelta(days=8)).strftime("%Y-%m-%d")
                    old_file = base / "recordings" / old_day / "A" / "expired.mkv"
                    old_file.parent.mkdir(parents=True, exist_ok=True)
                    old_file.write_bytes(b"expired")

                    snap = wait_state(control, "blocked")
                    self.assertEqual(snap["recording"], 0)
                    self.assertEqual(snap["expired"], 1)
                    self.assertEqual(len(alerts), 1)

                    old_file.unlink()
                    snap = wait_state(control, "recording")
                    self.assertEqual(snap["recording"], 1)
                    self.assertEqual(snap["expired"], 0)
                finally:
                    control.request_stop()
                    thread.join(10)
                self.assertFalse(thread.is_alive())
                run = result["run"]
                self.assertTrue(list(base.glob(f"recordings/*/A/*_{run}*.mkv")))

    def test_show_popup_async_prevents_overlapping_popups(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def fake_popup(title, message):
            calls.append((title, message))
            entered.set()
            release.wait(5)
            return 1

        with mock.patch.object(main, "show_popup", side_effect=fake_popup):
            self.assertTrue(main.show_popup_async("t", "m1"))
            self.assertTrue(entered.wait(2))
            self.assertFalse(main.show_popup_async("t", "m2"))
            release.set()
            deadline = time.monotonic() + 2
            while main._POPUP_OPEN and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(main._POPUP_OPEN)
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
