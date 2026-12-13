"""Windows desktop recorder. Each FFmpeg process owns one screen."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".vendor"))
import imageio_ffmpeg
import psutil


@dataclass(frozen=True)
class Screen:
    name: str
    x: int
    y: int
    width: int
    height: int

    def size(self, height):
        # Keep portrait screens upright and never enlarge smaller displays.
        w, h = self.width, self.height
        ratio = min(1, height / min(w, h), (height * 16 / 9) / max(w, h))
        return tuple(max(2, round(n * ratio / 2) * 2) for n in (w, h))


def displays():
    user = ct.WinDLL("user32", use_last_error=True)
    user.SetThreadDpiAwarenessContext.restype = ct.c_void_p
    if not user.SetThreadDpiAwarenessContext(ct.c_void_p(-4)):
        raise ct.WinError(ct.get_last_error())

    class Info(ct.Structure):
        _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT),
                    ("flags", wt.DWORD), ("device", wt.WCHAR * 32)]

    result = []

    @ct.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ct.POINTER(wt.RECT), wt.LPARAM)
    def collect(handle, dc, rect, data):
        info = Info()
        info.size = ct.sizeof(info)
        if not user.GetMonitorInfoW(wt.HANDLE(handle), ct.byref(info)):
            return False
        r = info.bounds
        result.append(Screen(info.device.split("\\")[-1], r.left, r.top,
                             r.right - r.left, r.bottom - r.top))
        return True

    if not user.EnumDisplayMonitors(None, None, collect, 0):
        raise ct.WinError(ct.get_last_error())
    if not result:
        raise RuntimeError("没有可录制的活动显示器")
    return sorted(result, key=lambda s: s.name)


def settings():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    if (cfg["height"] not in (720, 1080) or cfg["encoder"] not in ("auto", "cpu")
            or any(type(cfg[k]) is not int or not lo <= cfg[k] <= hi
                   for k, lo, hi in [("fps", 1, 30), ("quality", 1, 45),
                                     ("segment_seconds", 2, 86400)])
            or 86400 % cfg["segment_seconds"]):
        raise ValueError("检查 config.json，分段秒数须整除一天")
    return cfg


def encoder_args(mode, size, cfg):
    w, h = size
    vf = f"scale={w}:{h}:flags=bilinear"
    quality = str(cfg["quality"])
    if mode.startswith("nvenc"):
        vf += ",format=nv12,hwupload" if mode == "nvenc-d3d11" else ",format=nv12"
        args = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr",
                "-cq", quality, "-b:v", "0", "-zerolatency", "1"]
    else:
        vf += ",format=yuv420p"
        args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", quality,
                "-tune", "zerolatency", "-threads", "4"]
    return ["-an", "-vf", vf, *args, "-bf", "0", "-g", str(cfg["fps"] * 2),
            "-r", str(cfg["fps"]), "-fps_mode", "cfr"]


def command(ff, screen, cfg, mode, run, source=None):
    args = [ff, "-hide_banner", "-loglevel", "warning", "-nostats", "-n"]
    if mode == "nvenc-d3d11":
        args += ["-init_hw_device", "d3d11va=d:0", "-filter_hw_device", "d"]
    if source is None:
        args += ["-f", "gdigrab", "-framerate", str(cfg["fps"]), "-draw_mouse", "1",
                 "-offset_x", str(screen.x), "-offset_y", str(screen.y),
                 "-video_size", f"{screen.width}x{screen.height}", "-i", "desktop"]
    else:
        args += source
    args += encoder_args(mode, screen.size(cfg["height"]), cfg)
    # Relative to recordings/. Never restart the encoder at a file boundary.
    return args + ["-f", "segment", "-segment_format", "matroska",
                   "-segment_time", str(cfg["segment_seconds"]), "-segment_atclocktime", "1",
                   "-reset_timestamps", "1", "-strftime", "1",
                   f"%Y-%m-%d/{screen.name}/%H-%M-%S_{run}.mkv"]


def prepare(root, screens, now):
    for day in (now, now + timedelta(days=1)):
        for screen in screens:
            (root / day.strftime("%Y-%m-%d") / screen.name).mkdir(parents=True, exist_ok=True)


def stop(processes):
    for p in processes:
        if p.poll() is None:
            try:
                p.stdin.write(b"q")
                p.stdin.flush()
            except OSError:
                pass
    for p in processes:
        try:
            p.wait(timeout=6)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()
            print("FFmpeg 停止超时，请检查最后一段。")
        p.stdin.close()


def start(ff, screens, cfg, root, logs, run, processes, sources=None):
    modes = ["cpu"] if cfg["encoder"] == "cpu" else ["nvenc-d3d11", "nvenc", "cpu"]
    for mode in modes:
        pending = [s for s in screens if s not in processes]
        for screen in pending:
            path = logs / f"{run}_{screen.name}_{mode}.log"
            source = sources[screen.name] if sources else None
            with path.open("wb") as err:
                processes[screen] = sp.Popen(
                    command(ff, screen, cfg, mode, run, source), cwd=root,
                    stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=err,
                    creationflags=sp.CREATE_NO_WINDOW)
        time.sleep(1.4)
        for screen in pending:
            if processes[screen].poll() is None:
                print(f"{screen.name} 正在录制 {screen.size(cfg['height'])} {mode}", flush=True)
            else:
                stop([processes.pop(screen)])
                print(f"{screen.name} {mode} 启动失败，详见 {logs}")
        if len(processes) == len(screens):
            return
    raise RuntimeError("无法启动录制，请检查日志")


def gpu_status():
    if not shutil.which("nvidia-smi"):
        return ""
    try:
        result = sp.check_output(["nvidia-smi", "--query-gpu=utilization.gpu,utilization.encoder",
                                  "--format=csv,noheader,nounits"], timeout=2,
                                 stderr=sp.DEVNULL, creationflags=sp.CREATE_NO_WINDOW)
        gpu, enc = result.decode().splitlines()[0].split(",")
        return f" GPU {gpu.strip()}% 编码 {enc.strip()}% (整卡)"
    except (OSError, sp.SubprocessError, ValueError, IndexError):
        return ""


def record(screens, cfg, base, seconds=None, sources=None):
    root, logs = base / "recordings", base / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    run = uuid.uuid4().hex[:10]
    processes = {}
    now = datetime.now()
    prepare(root, screens, now)
    print(f"目录 {root}  本次编号 {run}  按 Ctrl+C 停止", flush=True)
    try:
        start(ff, screens, cfg, root, logs, run, processes, sources)
        stats = [psutil.Process(p.pid) for p in processes.values()] + [psutil.Process()]
        for item in stats:
            item.cpu_percent()
        begin = time.monotonic()
        report = begin + 3
        while True:
            for screen, p in processes.items():
                if p.poll() is not None:
                    raise RuntimeError(f"{screen.name} 意外停止，请查看 {logs} 中 {run} 的日志")
            if datetime.now().date() != now.date():
                now = datetime.now()
                prepare(root, screens, now)
            current = time.monotonic()
            if current >= report:
                cpu = sum(item.cpu_percent() for item in stats) / (psutil.cpu_count() or 1)
                mem = sum(item.memory_info().rss for item in stats) / 1048576
                print(f"{datetime.now():%H:%M:%S} CPU {cpu:.1f}% 内存 {mem:.0f} MiB"
                      f" 磁盘剩余 {shutil.disk_usage(root).free / 2**30:.1f} GiB"
                      + gpu_status(), flush=True)
                report = current + 30
            if seconds and current - begin >= seconds:
                break
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop(processes.values())
        files = list(root.glob(f"*/*/*_{run}.mkv"))
        print(f"已停止，{len(files)} 段，共 {sum(f.stat().st_size for f in files)/1e6:.2f} MB")
    return run


def main():
    parser = argparse.ArgumentParser(description="多显示器录屏 V0.1")
    parser.add_argument("--list", action="store_true", help="仅列出当前屏幕")
    parser.add_argument("--seconds", type=int, help="全部启动后指定秒数自动停止")
    options = parser.parse_args()
    if options.seconds is not None and options.seconds <= 0:
        parser.error("秒数必须为正数")
    cfg, screens = settings(), displays()
    for s in screens:
        print(f"{s.name} {s.width}x{s.height} ({s.x},{s.y}) -> {s.size(cfg['height'])}")
    if not options.list:
        record(screens, cfg, ROOT, options.seconds)


if __name__ == "__main__":
    main()
