"""Windows desktop recorder. Each FFmpeg process owns one screen."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".vendor"))
import imageio_ffmpeg
import psutil

START_SETTLE = 1.4
RETRY_MIN = 3.0
RETRY_MAX = 15.0
DETECT_INTERVAL = 2.0
DETECT_CONFIRM = 2
EXPIRED_DAYS = 7
EXPIRED_CHECK_INTERVAL = 5.0
REMINDER_INTERVAL = 3600.0
VIDEO_EXTENSIONS = {".mkv", ".mp4", ".mov", ".avi", ".webm"}
MB_OK = 0x00000000
MB_ICONWARNING = 0x00000030
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000
_POPUP_LOCK = threading.Lock()
_POPUP_OPEN = False
EDD_GET_DEVICE_INTERFACE_NAME = 0x1
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *("COM%d" % n for n in range(1, 10)),
    *("LPT%d" % n for n in range(1, 10)),
}


class Control:
    """Thread-safe stop/pause signals and status snapshot shared with the tray."""

    SLICE = 0.05

    def __init__(self, started=None):
        self.started = time.monotonic() if started is None else started
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._lock = threading.Lock()
        self._snapshot = {
            "state": "starting",
            "total": 0,
            "recording": 0,
            "failed": 0,
            "expired": 0,
            "run": None,
            "session": None,
            "root": None,
            "logs": None,
            "error": None,
        }

    def request_stop(self):
        self._stop.set()

    def stop_requested(self):
        return self._stop.is_set()

    def request_pause(self):
        self._pause.set()

    def request_resume(self):
        self._pause.clear()

    def toggle_pause(self):
        if self._pause.is_set():
            self._pause.clear()
            return False
        self._pause.set()
        return True

    @property
    def pause_requested(self):
        return self._pause.is_set()

    def interrupted(self):
        return self._stop.is_set() or self._pause.is_set()

    def wait(self, seconds):
        """Sleep in slices; return True when stop or pause was requested."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            if self.interrupted():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(self.SLICE, remaining))

    def sleep(self, seconds):
        """Sleep in slices; return True when stop was requested."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            if self._stop.is_set():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(self.SLICE, remaining))

    def publish(self, **fields):
        with self._lock:
            self._snapshot.update(fields)
            self._snapshot["updated"] = time.monotonic()

    def snapshot(self):
        with self._lock:
            return dict(self._snapshot)


@dataclass(frozen=True)
class Screen:
    name: str
    x: int
    y: int
    width: int
    height: int
    gdi: str = ""

    def size(self, height):
        # Keep portrait screens upright and never enlarge smaller displays.
        w, h = self.width, self.height
        ratio = min(1, height / min(w, h), (height * 16 / 9) / max(w, h))
        return tuple(max(2, round(n * ratio / 2) * 2) for n in (w, h))

    def layout(self):
        return self.name, self.x, self.y, self.width, self.height

    @property
    def identity(self):
        return self.name


@dataclass(eq=False)
class Stream:
    screen: Screen
    process: sp.Popen | None = None
    ps: psutil.Process | None = None
    mode: str | None = None
    failures: int = 0
    attempts: int = 0
    retry_at: float = 0.0


def safe_component(value, fallback="DISPLAY"):
    text = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_"
                   for ch in str(value or ""))
    text = text[:80].strip(" .")
    if not text:
        text = fallback
    if text.upper().split(".")[0] in RESERVED_NAMES:
        text = "_" + text
    return text[:80]


def short_hash(value, length=8):
    if isinstance(value, str):
        value = value.encode("utf-8", "replace")
    elif not isinstance(value, (bytes, bytearray)):
        value = str(value).encode("utf-8", "replace")
    return hashlib.sha1(bytes(value)).hexdigest()[:length]


def edid_serial(edid):
    if not edid or len(edid) < 72:
        return ""
    for index in range(4):
        block = bytes(edid[54 + 18 * index:72 + 18 * index])
        if len(block) < 18:
            break
        if block[:2] != b"\x00\x00" or block[3] != 0xFF:
            continue
        text = block[5:].split(b"\n", 1)[0].split(b"\x00", 1)[0]
        text = text.decode("ascii", "ignore")
        text = "".join(ch for ch in text if ch.isprintable()).strip()
        if text and set(text) != {"0"}:
            return text
    return ""


def device_parts(device_id):
    text = (device_id or "").strip()
    if text[:4].upper() == "\\\\?\\":
        text = text[4:]
    parts = text.split("#")
    if len(parts) >= 3 and parts[0].upper() == "DISPLAY":
        return parts[1], parts[2]
    return "", ""


def physical_identity(device_id, edid=b"", fallback=""):
    model, _ = device_parts(device_id)
    model = safe_component(model, "") if model else ""
    serial = edid_serial(edid)
    if serial:
        raw = f"{model}_{serial}" if model else f"DISPLAY_{serial}"
        return safe_component(raw)
    source = edid if edid else (device_id or fallback or "display")
    return safe_component(f"{model or 'DISPLAY'}_{short_hash(source)}")


def unique_identities(items):
    counts = {}
    for identity, _ in items:
        counts[identity] = counts.get(identity, 0) + 1
    used = set()
    result = []
    for identity, discriminator in items:
        name = identity
        if counts[identity] > 1:
            suffix = short_hash(discriminator or identity, 6)
            name = safe_component(f"{identity[:64]}_{suffix}", identity)
        if name.casefold() in used:
            index = 2
            while True:
                candidate = safe_component(f"{name[:70]}_{index}", identity)
                if candidate.casefold() not in used:
                    name = candidate
                    break
                index += 1
        used.add(name.casefold())
        result.append(name)
    return result


def read_edid(device_id):
    model, instance = device_parts(device_id)
    if not model or not instance:
        return b""
    try:
        import winreg
        path = ("SYSTEM\\CurrentControlSet\\Enum\\DISPLAY\\"
                + model + "\\" + instance + "\\Device Parameters")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ) as key:
            data, _ = winreg.QueryValueEx(key, "EDID")
    except (ImportError, OSError, ValueError):
        return b""
    return bytes(data) if isinstance(data, (bytes, bytearray)) else b""


class DisplayDevice(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32),
                ("DeviceString", wt.WCHAR * 128), ("StateFlags", wt.DWORD),
                ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128)]


def interface_device(user, gdi_name):
    device = DisplayDevice()
    device.cb = ct.sizeof(device)
    if not user.EnumDisplayDevicesW(gdi_name, 0, ct.byref(device),
                                    EDD_GET_DEVICE_INTERFACE_NAME):
        return ""
    return device.DeviceID.strip()


def displays():
    user = ct.WinDLL("user32", use_last_error=True)
    user.SetThreadDpiAwarenessContext.restype = ct.c_void_p
    if not user.SetThreadDpiAwarenessContext(ct.c_void_p(-4)):
        raise ct.WinError(ct.get_last_error())

    class Info(ct.Structure):
        _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT),
                    ("flags", wt.DWORD), ("device", wt.WCHAR * 32)]

    monitors = []
    complete = [True]

    @ct.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ct.POINTER(wt.RECT), wt.LPARAM)
    def collect(handle, dc, rect, data):
        info = Info()
        info.size = ct.sizeof(info)
        if not user.GetMonitorInfoW(wt.HANDLE(handle), ct.byref(info)):
            complete[0] = False
            return False
        r = info.bounds
        monitors.append((info.device, r.left, r.top,
                         r.right - r.left, r.bottom - r.top))
        return True

    ok = user.EnumDisplayMonitors(None, None, collect, 0)
    if not complete[0]:
        raise RuntimeError("显示器枚举不完整")
    if not ok:
        error = ct.get_last_error()
        raise ct.WinError(error) if error else RuntimeError("显示器枚举失败")

    records = []
    for device, x, y, width, height in monitors:
        short = device.split("\\")[-1]
        path = interface_device(user, device)
        edid = read_edid(path)
        identity = physical_identity(path, edid, short)
        records.append((identity, path or short, short, x, y, width, height))
    names = unique_identities([(item[0], item[1]) for item in records])
    screens = [Screen(name, x, y, width, height, gdi=short)
               for name, (_, _, short, x, y, width, height)
               in zip(names, records)]
    return sorted(screens, key=lambda screen: (screen.name, screen.gdi))


def screen_line(screen, cfg):
    gdi = screen.gdi or screen.name
    return (f"{gdi} {screen.width}x{screen.height} ({screen.x},{screen.y})"
            f" -> {screen.size(cfg['height'])} 物理标识 {screen.name}")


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


def parse_day_dir(name):
    if len(name) != 10:
        return None
    try:
        return datetime.strptime(name, "%Y-%m-%d").date()
    except ValueError:
        return None


def expired_videos(root, today=None, days=EXPIRED_DAYS):
    root = Path(root)
    if not root.is_dir():
        return []
    cutoff = (datetime.now().date() if today is None else today) - timedelta(days=days)
    found = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir():
            continue
        day = parse_day_dir(entry.name)
        if day is None or day > cutoff:
            continue
        try:
            for path in entry.rglob("*"):
                if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
                    found.append(path)
        except OSError:
            continue
    return sorted(found)


def format_expired_message(files, root):
    days = []
    for path in files:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if rel.parts:
            day = parse_day_dir(rel.parts[0])
            if day is not None:
                days.append(day)
    oldest = min(days).strftime("%Y-%m-%d") if days else "未知"
    return (f"检测到 {len(files)} 个七天前的录像文件（最早日期：{oldest}）。\n"
            f"当前已禁止录屏，请先清理以下目录中的过期录像：\n{root}\n"
            "清理完成后将自动恢复录屏。")


def show_popup(title, message):
    user = ct.WinDLL("user32", use_last_error=True)
    user.MessageBoxW.argtypes = (wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT)
    user.MessageBoxW.restype = ct.c_int
    flags = MB_OK | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST
    return user.MessageBoxW(None, message, title, flags)


def show_popup_async(title, message):
    global _POPUP_OPEN
    with _POPUP_LOCK:
        if _POPUP_OPEN:
            return False
        _POPUP_OPEN = True

    def runner():
        global _POPUP_OPEN
        try:
            show_popup(title, message)
        except Exception as exc:
            announce(f"弹窗提醒失败: {exc}")
        finally:
            with _POPUP_LOCK:
                _POPUP_OPEN = False

    threading.Thread(target=runner, name="expired-reminder",
                     daemon=True).start()
    return True


def notify_expired(files, root):
    return show_popup_async("全天录屏提醒", format_expired_message(files, root))


def mode_order(cfg, last=None):
    modes = ["cpu"] if cfg["encoder"] == "cpu" else ["nvenc-d3d11", "nvenc", "cpu"]
    if last in modes:
        modes = [last] + [mode for mode in modes if mode != last]
    return modes


def retry_delay(failures):
    exponent = min(max(0, failures - 1), 32)
    return min(RETRY_MAX, RETRY_MIN * 1.6 ** exponent)


def announce(message):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def write_log(log, message):
    if log is None:
        return
    try:
        log.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n"
                  .encode("utf-8", "replace"))
        log.flush()
    except OSError:
        pass


def append_event(logs, run, screen, message):
    try:
        with (logs / f"{run}_{screen.name}.log").open("ab") as log:
            write_log(log, message)
    except OSError:
        pass


def source_args(sources, screen):
    if not sources:
        return None
    value = sources.get(screen.name)
    if value is None and screen.gdi:
        value = sources.get(screen.gdi)
    if value is None:
        return None
    return value() if callable(value) else value


def spawn(ff, stream, mode, cfg, root, logs, run, sources, session=None):
    source = source_args(sources, stream.screen)
    stream.attempts += 1
    path = logs / f"{run}_{stream.screen.name}.log"
    try:
        log = path.open("ab")
    except OSError as exc:
        announce(f"{stream.screen.name} 无法写入日志: {exc}")
        log = None
    try:
        write_log(log, f"start mode={mode} attempt={stream.attempts}")
        try:
            process = sp.Popen(
                command(ff, stream.screen, cfg, mode, session or run, source), cwd=root,
                stdin=sp.PIPE, stdout=sp.DEVNULL,
                stderr=log if log is not None else sp.DEVNULL,
                creationflags=sp.CREATE_NO_WINDOW)
            stream.process = process
        except OSError as exc:
            write_log(log, f"start failed mode={mode}: {exc}")
            announce(f"{stream.screen.name} 启动进程失败（{mode}）: {exc}")
            return None
    finally:
        if log is not None:
            try:
                log.close()
            except OSError:
                pass
    try:
        stream.ps = psutil.Process(process.pid)
        stream.ps.cpu_percent()
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        stream.ps = None
    return process


def quit_process(process):
    if process is None or process.poll() is not None:
        return
    try:
        if process.stdin is not None:
            process.stdin.write(b"q")
            process.stdin.flush()
    except (OSError, ValueError):
        pass


def close_process(process, timeout=6, quiet=False, quit_first=True):
    if process is None:
        return
    if quit_first:
        quit_process(process)
    try:
        process.wait(timeout=timeout)
    except sp.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=timeout)
        except sp.TimeoutExpired:
            pass
        if not quiet:
            print("FFmpeg 停止超时，请检查最后一段。")
    except OSError:
        pass
    finally:
        if process.stdin is not None:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass


def stop(processes, timeout=6):
    processes = [process for process in processes if process is not None]
    for process in processes:
        quit_process(process)
    deadline = time.monotonic() + timeout
    for process in processes:
        try:
            process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except sp.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                pass
        except OSError:
            pass
    late = [process for process in processes if process.poll() is None]
    for process in late:
        try:
            process.wait(timeout=1)
        except (sp.TimeoutExpired, OSError):
            pass
    for process in processes:
        if process.stdin is not None:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass
    if any(process.poll() is None for process in late):
        print("FFmpeg 停止超时，请检查最后一段。")


def close_stream(stream):
    if stream.process is not None:
        close_process(stream.process)
    stream.process = None
    stream.ps = None
    stream.mode = None
    stream.failures = 0
    stream.retry_at = 0.0


def stop_streams(streams):
    stop([stream.process for stream in streams.values()
          if stream.process is not None])
    for stream in streams.values():
        stream.process = None
        stream.ps = None
        stream.mode = None
        stream.failures = 0
        stream.retry_at = 0.0


def status_counts(streams):
    total = len(streams)
    recording = 0
    failed = 0
    for stream in streams.values():
        process = stream.process
        if process is not None and process.poll() is None:
            recording += 1
        elif stream.failures > 0:
            failed += 1
    return total, recording, failed


def publish_status(control, streams, state, **fields):
    total, recording, failed = status_counts(streams)
    control.publish(state=state, total=total, recording=recording,
                    failed=failed, **fields)


def launch_group(ff, streams, cfg, root, logs, run, sources=None,
                 control=None, session=None):
    pending = [stream for stream in streams if stream.process is None]
    if not pending:
        return 0
    orders = {stream: mode_order(cfg, stream.mode) for stream in pending}
    for index in range(max(len(order) for order in orders.values())):
        if control is not None and control.interrupted():
            return sum(stream.process is not None for stream in streams)
        group = [stream for stream in pending if index < len(orders[stream])]
        if not group:
            continue
        for stream in group:
            if control is not None and control.interrupted():
                return sum(stream.process is not None for stream in streams)
            spawn(ff, stream, orders[stream][index], cfg, root, logs, run,
                  sources, session)
        if control is not None:
            interrupted = control.wait(START_SETTLE)
        else:
            time.sleep(max(0.0, START_SETTLE))
            interrupted = False
        if interrupted:
            return sum(stream.process is not None for stream in streams)
        for stream in group:
            process = stream.process
            mode = orders[stream][index]
            if process is not None and process.poll() is None:
                recovered = stream.failures > 0
                stream.mode = mode
                stream.failures = 0
                stream.retry_at = 0.0
                verb = "恢复录制" if recovered else "正在录制"
                announce(f"{stream.screen.name} {verb} "
                         f"{stream.screen.size(cfg['height'])} {mode}")
            else:
                code = process.poll() if process is not None else None
                close_process(process, timeout=1, quiet=True)
                stream.process = None
                stream.ps = None
                reason = f"退出码 {code}" if code is not None else "进程未启动"
                append_event(logs, run, stream.screen,
                             f"start failed mode={mode} {reason}")
                announce(f"{stream.screen.name} {mode} 启动失败（{reason}），"
                         f"详见 logs/{run}_{stream.screen.name}.log")
        pending = [stream for stream in pending if stream.process is None]
    if control is not None and control.interrupted():
        return sum(stream.process is not None for stream in streams)
    for stream in pending:
        stream.failures += 1
        delay = retry_delay(stream.failures)
        stream.retry_at = time.monotonic() + delay
        announce(f"{stream.screen.name} 暂时无法录制"
                 f"（已试 {', '.join(orders[stream])}），{delay:.1f} 秒后重试")
    return sum(stream.process is not None for stream in streams)


def start(ff, streams, cfg, root, logs, run, sources=None,
          control=None, session=None):
    return launch_group(ff, streams, cfg, root, logs, run, sources,
                        control, session)


def snapshot_key(screens):
    return tuple(sorted(screen.layout() for screen in screens))


def valid_snapshot(value):
    if not isinstance(value, (list, tuple)):
        return None
    screens = []
    names = set()
    for screen in value:
        if not isinstance(screen, Screen):
            return None
        if not screen.name or screen.width <= 0 or screen.height <= 0:
            return None
        if screen.name in names:
            return None
        names.add(screen.name)
        screens.append(screen)
    return screens


def update_streams(streams, screens, ff, cfg, root, logs, run, sources, now,
                   control=None, session=None):
    desired = {screen.name: screen for screen in screens}
    for key in [key for key in streams if key not in desired]:
        stream = streams[key]
        old = stream.screen
        close_stream(stream)
        streams.pop(key, None)
        append_event(logs, run, old,
                     f"display removed gdi={old.gdi or '-'} at ({old.x},{old.y})")
        announce(f"{old.name} 已移除，停止录制")
    pending = []
    for key, screen in desired.items():
        stream = streams.get(key)
        if stream is None:
            stream = Stream(screen)
            streams[key] = stream
            pending.append(stream)
            continue
        old = stream.screen
        if (old.x, old.y, old.width, old.height) != (
                screen.x, screen.y, screen.width, screen.height):
            close_stream(stream)
            append_event(logs, run, old,
                         f"display changed {old.width}x{old.height}"
                         f"@{old.x},{old.y} -> {screen.width}x{screen.height}"
                         f"@{screen.x},{screen.y}")
            stream = Stream(screen)
            streams[key] = stream
            pending.append(stream)
            announce(f"{screen.name} 区域变化，重启录制 "
                     f"{screen.size(cfg['height'])}")
        else:
            stream.screen = screen
    if pending:
        prepare(root, [stream.screen for stream in pending], now)
        start(ff, pending, cfg, root, logs, run, sources,
              control=control, session=session)
    return pending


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


def usage(streams, self_process):
    cpu = 0.0
    mem = 0
    for stream in streams:
        process = stream.process
        if process is None or process.poll() is not None:
            continue
        if stream.ps is None:
            try:
                stream.ps = psutil.Process(process.pid)
                stream.ps.cpu_percent()
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                stream.ps = None
                continue
        try:
            cpu += stream.ps.cpu_percent()
            mem += stream.ps.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            stream.ps = None
    try:
        cpu += self_process.cpu_percent()
        mem += self_process.memory_info().rss
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        pass
    return cpu / (psutil.cpu_count() or 1), mem / 1048576


def _refresh_screens(screen_provider, previous, label):
    if screen_provider is None:
        return previous
    try:
        sample = screen_provider()
    except Exception as exc:
        announce(f"{label}时显示器检测失败: {type(exc).__name__}: {exc}")
        return previous
    latest = valid_snapshot(sample)
    return previous if latest is None else latest


def record(screens, cfg, base, seconds=None, sources=None, screen_provider=None,
           control=None, notifier=None):
    root, logs = base / "recordings", base / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    run = uuid.uuid4().hex[:10]
    session = run
    resumes = 0
    streams = {}
    for screen in screens:
        streams.setdefault(screen.name, Stream(screen))
    now = datetime.now()
    print(f"目录 {root}  本次编号 {run}  按 Ctrl+C 停止", flush=True)
    self_process = psutil.Process()
    self_process.cpu_percent()
    control = control or Control()
    notify = notify_expired if notifier is None else notifier
    control.publish(state="starting", total=len(streams), recording=0, failed=0,
                    expired=0, run=run, session=session, root=str(root),
                    logs=str(logs), error=None)
    active_key = snapshot_key(stream.screen for stream in streams.values())
    candidate_key = None
    candidate_count = 0
    problem = None
    fatal = None
    blocked = False
    next_reminder = 0.0
    try:
        expired = expired_videos(root, now.date())
        if expired:
            blocked = True
            announce(f"检测到 {len(expired)} 个七天前的录像文件，已禁止录屏，请清理后自动恢复")
            publish_status(control, streams, "blocked", expired=len(expired))
            notify(expired, root)
            next_reminder = time.monotonic() + REMINDER_INTERVAL
        else:
            prepare(root, [stream.screen for stream in streams.values()], now)
            start(ff, list(streams.values()), cfg, root, logs, run, sources,
                  control=control, session=session)
            publish_status(control, streams,
                           "waiting" if not streams else "recording",
                           expired=0)
        begin = time.monotonic()
        next_detect = begin + DETECT_INTERVAL
        next_expired_check = begin + EXPIRED_CHECK_INTERVAL
        report = begin + 3
        while not control.stop_requested():
            if control.pause_requested:
                control.publish(state="pausing")
                announce("正在暂停录制")
                stop_streams(streams)
                publish_status(control, streams, "paused")
                announce("录制已暂停")
                while control.pause_requested and not control.stop_requested():
                    control.sleep(0.2)
                if control.stop_requested():
                    break
                resumes += 1
                session = f"{run}-r{resumes}"
                previous = [stream.screen for stream in streams.values()]
                latest = _refresh_screens(screen_provider, previous, "恢复")
                streams = {screen.name: Stream(screen) for screen in latest}
                now = datetime.now()
                active_key = snapshot_key(latest)
                candidate_key = None
                candidate_count = 0
                problem = None
                expired = expired_videos(root, now.date())
                current = time.monotonic()
                next_expired_check = current + EXPIRED_CHECK_INTERVAL
                if expired:
                    blocked = True
                    announce(f"检测到 {len(expired)} 个七天前的录像文件，继续禁止录屏")
                    publish_status(control, streams, "blocked",
                                   expired=len(expired), run=run,
                                   session=session, root=str(root),
                                   logs=str(logs), error=None)
                    if current >= next_reminder:
                        notify(expired, root)
                        next_reminder = current + REMINDER_INTERVAL
                else:
                    blocked = False
                    next_reminder = 0.0
                    prepare(root, latest, now)
                    control.publish(state="starting", total=len(streams),
                                    recording=0, failed=0, expired=0, run=run,
                                    session=session, root=str(root),
                                    logs=str(logs), error=None)
                    announce("正在恢复录制")
                    if streams:
                        start(ff, list(streams.values()), cfg, root, logs, run,
                              sources, control=control, session=session)
                    publish_status(control, streams,
                                   "waiting" if not streams else "recording",
                                   expired=0)
                next_detect = time.monotonic() + DETECT_INTERVAL
                report = time.monotonic() + 3
                continue
            current = time.monotonic()
            now_check = datetime.now()
            if current >= next_expired_check or now_check.date() != now.date():
                next_expired_check = current + EXPIRED_CHECK_INTERVAL
                expired = expired_videos(root, now_check.date())
                if expired:
                    if not blocked:
                        blocked = True
                        stop_streams(streams)
                        announce(f"检测到 {len(expired)} 个七天前的录像文件，已停止并禁止录屏，请清理后自动恢复")
                        publish_status(control, streams, "blocked",
                                       expired=len(expired))
                        notify(expired, root)
                        next_reminder = current + REMINDER_INTERVAL
                    else:
                        publish_status(control, streams, "blocked",
                                       expired=len(expired))
                        if current >= next_reminder:
                            announce(f"仍有 {len(expired)} 个七天前的录像文件未清理，继续禁止录屏")
                            notify(expired, root)
                            next_reminder = current + REMINDER_INTERVAL
                elif blocked:
                    blocked = False
                    next_reminder = 0.0
                    previous = [stream.screen for stream in streams.values()]
                    latest = _refresh_screens(screen_provider, previous, "解禁")
                    streams = {screen.name: Stream(screen) for screen in latest}
                    active_key = snapshot_key(latest)
                    candidate_key = None
                    candidate_count = 0
                    now = now_check
                    prepare(root, latest, now)
                    announce("七天前的录像已清理，恢复录屏")
                    if streams:
                        start(ff, list(streams.values()), cfg, root, logs, run,
                              sources, control=control, session=session)
                    publish_status(control, streams,
                                   "waiting" if not streams else "recording",
                                   expired=0)
                    next_detect = time.monotonic() + DETECT_INTERVAL
            if blocked:
                if seconds and time.monotonic() - begin >= seconds:
                    break
                delay = min(0.2, max(0.01, EXPIRED_CHECK_INTERVAL))
                control.wait(delay)
                continue
            for stream in list(streams.values()):
                process = stream.process
                if process is None:
                    continue
                code = process.poll()
                if code is not None:
                    close_process(process, timeout=1, quiet=True)
                    stream.process = None
                    stream.ps = None
                    mode = stream.mode or "未知模式"
                    delay = retry_delay(1)
                    stream.failures = 1
                    stream.retry_at = current + delay
                    append_event(logs, run, stream.screen,
                                 f"unexpected exit mode={mode} code={code}")
                    announce(f"{stream.screen.name} 录制中断"
                             f"（{mode}，退出码 {code}），{delay:.1f} 秒后重试")
            publish_status(control, streams,
                           "waiting" if not streams else "recording",
                           expired=0)
            if control.interrupted():
                continue
            current = time.monotonic()
            if screen_provider is not None and current >= next_detect:
                next_detect = current + DETECT_INTERVAL
                try:
                    sample = screen_provider()
                    detail = None
                except Exception as exc:
                    sample = None
                    detail = f"{type(exc).__name__}: {exc}"
                fresh = valid_snapshot(sample)
                if fresh is None:
                    if detail is None:
                        detail = "枚举结果不完整"
                    if detail != problem:
                        announce(f"显示器检测失败，保留现有录制: {detail}")
                        problem = detail
                    candidate_key = None
                    candidate_count = 0
                else:
                    if problem is not None:
                        announce("显示器检测已恢复")
                        problem = None
                    by_name = {screen.name: screen for screen in fresh}
                    for stream in streams.values():
                        latest = by_name.get(stream.screen.name)
                        if (latest is not None
                                and stream.screen.layout() == latest.layout()):
                            stream.screen = latest
                    key = snapshot_key(fresh)
                    if key == active_key:
                        candidate_key = None
                        candidate_count = 0
                    elif key == candidate_key:
                        candidate_count += 1
                    else:
                        candidate_key = key
                        candidate_count = 1
                    if candidate_count >= DETECT_CONFIRM:
                        update_streams(streams, fresh, ff, cfg, root, logs,
                                       run, sources, now, control=control,
                                       session=session)
                        active_key = key
                        candidate_key = None
                        candidate_count = 0
                publish_status(control, streams,
                               "waiting" if not streams else "recording",
                               expired=0)
            if control.interrupted():
                continue
            current = time.monotonic()
            due = [stream for stream in streams.values()
                   if stream.process is None and current >= stream.retry_at]
            if due:
                start(ff, due, cfg, root, logs, run, sources,
                      control=control, session=session)
                publish_status(control, streams,
                               "waiting" if not streams else "recording",
                               expired=0)
            if datetime.now().date() != now.date():
                now = datetime.now()
                prepare(root, [stream.screen for stream in streams.values()], now)
            current = time.monotonic()
            if current >= report:
                cpu, mem = usage(list(streams.values()), self_process)
                print(f"{datetime.now():%H:%M:%S} CPU {cpu:.1f}% 内存 {mem:.0f} MiB"
                      f" 磁盘剩余 {shutil.disk_usage(root).free / 2**30:.1f} GiB"
                      + gpu_status(), flush=True)
                report = current + 30
            if seconds and current - begin >= seconds:
                break
            delay = min(0.2, max(0.01, EXPIRED_CHECK_INTERVAL))
            if screen_provider is not None:
                delay = min(delay, max(0.01, DETECT_INTERVAL))
            if control.wait(delay):
                continue
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        fatal = f"{type(exc).__name__}: {exc}"
        control.publish(state="error", error=fatal)
        raise
    finally:
        stop([stream.process for stream in streams.values()
              if stream.process is not None])
        for stream in streams.values():
            stream.process = None
            stream.ps = None
        control.publish(state="error" if fatal else "stopped",
                        recording=0, failed=0)
        files = list(root.glob(f"*/*/*_{run}*.mkv"))
        print(f"已停止，{len(files)} 段，共 "
              f"{sum(f.stat().st_size for f in files)/1e6:.2f} MB")
    return run


def main():
    parser = argparse.ArgumentParser(description="多显示器录屏 V0.1")
    parser.add_argument("--list", action="store_true", help="仅列出当前屏幕")
    parser.add_argument("--seconds", type=int, help="全部启动后指定秒数自动停止")
    options = parser.parse_args()
    if options.seconds is not None and options.seconds <= 0:
        parser.error("秒数必须为正数")
    cfg = settings()
    try:
        screens = displays()
    except Exception as exc:
        announce(f"显示器检测失败，将持续等待: {exc}")
        screens = []
    for screen in screens:
        print(screen_line(screen, cfg))
    if not screens and options.list:
        print("未检测到活动显示器")
    if not options.list:
        record(screens, cfg, ROOT, options.seconds, screen_provider=displays)


if __name__ == "__main__":
    main()
