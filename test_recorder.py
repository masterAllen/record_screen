import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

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


if __name__ == "__main__":
    unittest.main()
