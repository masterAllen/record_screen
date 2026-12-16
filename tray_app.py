"""Windows system tray front-end for the shared recorder core."""
import ctypes
from ctypes import wintypes as wt
from datetime import datetime
import faulthandler
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import traceback


def _fallback_log(base=None):
    try:
        logs = Path(base or Path(__file__).resolve().parent) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "tray.log").open("a", encoding="utf-8",
                                      errors="backslashreplace") as handle:
            handle.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] "
                         f"托盘启动失败:\n{traceback.format_exc()}\n")
    except Exception:
        pass


try:
    import pystray
    from PIL import Image, ImageDraw
    import main as recorder
except BaseException:
    _fallback_log()
    raise

ROOT = recorder.ROOT
LOG_LIMIT = 5 * 1024 * 1024
ERROR_ALREADY_EXISTS = 183
ICON_COLORS = {
    "green": (46, 160, 67),
    "yellow": (219, 154, 0),
    "red": (218, 54, 51),
    "gray": (128, 128, 128),
}

_MUTEX = None
_LOG_FILE = None
_LOG_LOCK = threading.Lock()


class _Tee:
    encoding = "utf-8"
    errors = "backslashreplace"

    def __init__(self, primary, log_file):
        self.primary = primary
        self.log_file = log_file

    def write(self, text):
        with _LOG_LOCK:
            if self.primary is not None:
                try:
                    self.primary.write(text)
                except (OSError, ValueError, AttributeError):
                    pass
            try:
                self.log_file.write(text)
            except (OSError, ValueError, AttributeError):
                pass
        return len(text)

    def flush(self):
        with _LOG_LOCK:
            for stream in (self.primary, self.log_file):
                if stream is None:
                    continue
                try:
                    stream.flush()
                except (OSError, ValueError, AttributeError):
                    pass

    def isatty(self):
        return False


def setup_logging(base=None):
    global _LOG_FILE
    if _LOG_FILE is not None:
        return _LOG_FILE
    logs = Path(base or ROOT) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "tray.log"
    try:
        if path.exists() and path.stat().st_size > LOG_LIMIT:
            backup = logs / "tray.log.1"
            try:
                backup.unlink()
            except OSError:
                pass
            path.replace(backup)
    except OSError:
        pass
    try:
        handle = path.open("a", encoding="utf-8", errors="backslashreplace",
                           buffering=1)
    except OSError:
        return None
    _LOG_FILE = handle
    original_out, original_err = sys.stdout, sys.stderr
    sys.stdout = _Tee(original_out, handle)
    sys.stderr = _Tee(original_err, handle)
    try:
        faulthandler.enable(file=handle)
    except (OSError, ValueError):
        pass

    def excepthook(exc_type, exc, tb):
        log("未捕获异常:\n"
            + "".join(traceback.format_exception(exc_type, exc, tb)))

    def thread_hook(args):
        name = args.thread.name if args.thread is not None else "?"
        log(f"线程 {name} 异常:\n"
            + "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                                 args.exc_traceback)))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook
    return handle


def log(message):
    if _LOG_FILE is None:
        return
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n"
    with _LOG_LOCK:
        try:
            _LOG_FILE.write(line)
            _LOG_FILE.flush()
        except (OSError, ValueError, AttributeError):
            pass


def _create_mutex(name):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wt.HANDLE
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
    kernel32.CloseHandle.argtypes = (wt.HANDLE,)
    kernel32.CloseHandle.restype = wt.BOOL
    handle = kernel32.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        log(f"创建单实例互斥量失败: {error}")
        return None
    if error == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle


def _close_mutex(handle):
    if not handle:
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = (wt.HANDLE,)
        kernel32.CloseHandle.restype = wt.BOOL
        kernel32.CloseHandle(handle)
    except (OSError, AttributeError):
        pass


def acquire_instance(name=None):
    global _MUTEX
    if _MUTEX is not None:
        return False
    if name is None:
        tag = recorder.short_hash(str(ROOT).casefold(), 12)
        name = f"Local\\RecordScreenTray-{tag}"
    _MUTEX = _create_mutex(name)
    return _MUTEX is not None


def release_instance():
    global _MUTEX
    handle, _MUTEX = _MUTEX, None
    _close_mutex(handle)


def draw_icon(color="gray", size=64):
    rgb = ICON_COLORS[color]
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    margin = max(2, size // 12)
    border = max(2, size // 16)
    draw.rounded_rectangle((margin, margin, size - margin, size - margin),
                           radius=max(4, size // 5), fill=(28, 30, 34, 255),
                           outline=rgb, width=border)
    draw.rounded_rectangle((size * 0.22, size * 0.34, size * 0.78, size * 0.70),
                           radius=max(2, size // 12), fill=rgb)
    draw.rounded_rectangle((size * 0.36, size * 0.24, size * 0.58, size * 0.36),
                           radius=max(2, size // 24), fill=rgb)
    radius = max(2, round(size * 0.12))
    cx = size // 2
    cy = round(size * 0.52)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                 fill=(255, 255, 255, 255))
    inner = max(1, round(radius * 0.45))
    draw.ellipse((cx - inner, cy - inner, cx + inner, cy + inner),
                 fill=(28, 30, 34, 255))
    return image


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def tray_color(snapshot):
    state = str(snapshot.get("state") or "")
    total = _int(snapshot.get("total"))
    recording = _int(snapshot.get("recording"))
    failed = _int(snapshot.get("failed"))
    if state == "blocked":
        return "red"
    if state in ("paused", "pausing", "waiting", "stopped", "stopping", "error"):
        return "gray"
    if total <= 0:
        return "gray"
    if recording >= total:
        return "green"
    if recording == 0 and failed >= total:
        return "red"
    return "yellow"


def status_text(snapshot):
    state = str(snapshot.get("state") or "")
    total = _int(snapshot.get("total"))
    recording = _int(snapshot.get("recording"))
    failed = _int(snapshot.get("failed"))
    labels = {
        "blocked": "已禁止录屏（有7天前录像）",
        "paused": "已暂停",
        "pausing": "正在暂停",
        "waiting": "等待显示器",
        "starting": "正在启动",
        "stopping": "正在停止",
        "stopped": "已停止",
        "error": "异常退出",
    }
    if state in labels:
        return labels[state]
    if total <= 0:
        return "等待显示器"
    if recording >= total:
        return "正在录制"
    if recording > 0:
        return "部分失败重试"
    if failed >= total:
        return "全部失败重试"
    return "部分失败重试"


def format_uptime(seconds):
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}天 {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_tooltip(snapshot, uptime, disk_free):
    total = _int(snapshot.get("total"))
    recording = _int(snapshot.get("recording"))
    disk = "未知" if disk_free is None else f"{disk_free:.1f} GB"
    return "\n".join([
        "全天录屏",
        f"状态：{status_text(snapshot)}",
        f"录制：{recording}/{total} 屏",
        f"已运行：{format_uptime(uptime)}",
        f"磁盘剩余：{disk}",
    ])


class TrayApp:
    def __init__(self, control, base=None, screens=None, cfg=None, icon=None,
                 clock=time.monotonic, refresh_seconds=2.0, record_factory=None):
        self.control = control
        self.base = Path(base or ROOT)
        self.screens = list(screens or [])
        self.cfg = cfg
        self.icon = icon
        self.clock = clock
        self.refresh_seconds = refresh_seconds
        self.record_factory = record_factory or recorder.record
        self.record_thread = None
        self.images = {name: draw_icon(name) for name in ICON_COLORS}
        self._last_color = None
        self._worker_done = threading.Event()
        self._refresh_stop = threading.Event()
        self._icon_lock = threading.Lock()
        self._icon_stopped = False
        self._shutdown_lock = threading.Lock()
        self._shutdown_started = False

    def today_dir(self):
        return self.base / "recordings" / datetime.now().strftime("%Y-%m-%d")

    def disk_free_gib(self):
        path = self.base / "recordings"
        if not path.exists():
            path = self.base
        try:
            return shutil.disk_usage(path).free / 2**30
        except OSError:
            return None

    def tooltip(self, snapshot=None):
        snapshot = self.control.snapshot() if snapshot is None else snapshot
        return format_tooltip(snapshot, self.clock() - self.control.started,
                              self.disk_free_gib())

    def pause_label(self, item=None):
        return "恢复录制" if self.control.pause_requested else "暂停录制"

    def build_menu(self):
        return pystray.Menu(
            pystray.MenuItem(lambda item: self.pause_label(item),
                             self.toggle_pause),
            pystray.MenuItem("打开今日录像目录", self.open_recordings),
            pystray.MenuItem("打开日志目录", self.open_logs),
            pystray.MenuItem("退出程序", self.request_quit),
        )

    def refresh(self):
        snapshot = self.control.snapshot()
        color = tray_color(snapshot)
        icon = self.icon
        if icon is not None:
            try:
                icon.title = self.tooltip(snapshot)
                if color != self._last_color:
                    icon.icon = self.images[color]
                    self._last_color = color
            except Exception:
                log("刷新托盘失败:\n" + traceback.format_exc())
        return color

    def _refresh_loop(self):
        while not self._refresh_stop.wait(self.refresh_seconds):
            try:
                self.refresh()
            except Exception:
                log("刷新托盘失败:\n" + traceback.format_exc())

    def toggle_pause(self):
        if self.control.pause_requested:
            self.control.request_resume()
            log("托盘：恢复录制")
        else:
            self.control.request_pause()
            log("托盘：暂停录制")
        if self.icon is not None:
            try:
                self.icon.update_menu()
            except Exception:
                log("更新托盘菜单失败:\n" + traceback.format_exc())

    def open_recordings(self):
        self.open_directory(self.today_dir())

    def open_logs(self):
        self.open_directory(self.base / "logs")

    def open_directory(self, path):
        try:
            path = Path(path)
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except Exception:
            log("打开目录失败:\n" + traceback.format_exc())

    def start_recording(self):
        if self.record_thread is not None:
            return

        def worker():
            try:
                self.record_factory(self.screens, self.cfg, self.base, None,
                                    None, screen_provider=recorder.displays,
                                    control=self.control)
            except BaseException:
                detail = traceback.format_exc()
                log("录制线程异常:\n" + detail)
                self.control.publish(state="error", error=detail)
                self.control.request_stop()
            finally:
                self._worker_done.set()
                self.stop_icon()

        self.record_thread = threading.Thread(target=worker, name="recorder",
                                              daemon=True)
        self.record_thread.start()

    def stop_icon(self):
        icon = self.icon
        if icon is None:
            return
        with self._icon_lock:
            if self._icon_stopped:
                return
            self._icon_stopped = True
        try:
            icon.stop()
        except Exception:
            log("停止托盘图标失败:\n" + traceback.format_exc())

    def shutdown(self, timeout=30):
        self.control.request_stop()
        thread = self.record_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                log("录制线程退出超时")
        self._refresh_stop.set()
        self.stop_icon()

    def request_quit(self):
        with self._shutdown_lock:
            if self._shutdown_started:
                return
            self._shutdown_started = True
        log("托盘：退出程序")
        self.control.request_stop()
        if self.record_thread is None:
            self._refresh_stop.set()
            self.stop_icon()
            return
        threading.Thread(target=self.shutdown, name="tray-shutdown",
                         daemon=True).start()

    def setup(self, icon):
        try:
            icon.visible = True
            self.start_recording()
            self._refresh_stop.clear()
            threading.Thread(target=self._refresh_loop, name="tray-refresh",
                             daemon=True).start()
            self.refresh()
        except BaseException:
            log("托盘初始化失败:\n" + traceback.format_exc())
            self.control.request_stop()
            self.stop_icon()

    def run(self):
        if self.icon is None:
            raise RuntimeError("托盘图标未创建")
        self.icon.run(setup=self.setup)


def main():
    try:
        setup_logging(ROOT)
    except Exception:
        _fallback_log(ROOT)
        return 1
    log(f"托盘启动 pid={os.getpid()} executable={sys.executable}")
    if not acquire_instance():
        log("已有托盘实例，退出")
        return 0
    control = recorder.Control()
    app = None
    code = 0
    try:
        cfg = recorder.settings()
        try:
            screens = recorder.displays()
        except Exception:
            log("启动时显示器检测失败，等待热插拔:\n" + traceback.format_exc())
            screens = []
        app = TrayApp(control, base=ROOT, screens=screens, cfg=cfg)
        icon = pystray.Icon("record_screen_tray", app.images["gray"],
                            "全天录屏", app.build_menu())
        app.icon = icon
        log(f"托盘就绪，活动屏幕 {len(screens)}")
        icon.run(setup=app.setup)
        log("托盘消息循环结束")
    except BaseException:
        log("托盘运行异常:\n" + traceback.format_exc())
        code = 1
    finally:
        control.request_stop()
        if app is not None:
            app.shutdown()
        release_instance()
    return code


if __name__ == "__main__":
    sys.exit(main())