#!/usr/bin/env python3
"""
Portal Gauge companion app (macOS + Windows)
Black Portal 3D

Reads CPU, RAM and GPU load and sends them over USB to the Portal Gauge light.
Menu-bar icon (Mac) / tray icon (Windows) with a settings window (Qt, see portal_gauge_ui.py).

    python portal_gauge.py              run with menu-bar/tray icon and settings window
    python portal_gauge.py --background start with only the icon (used by "Start at login")
    python portal_gauge.py --headless   no UI, print stats to the console
    python portal_gauge.py --selftest   build the UI without a light and exit (used by CI)
    python portal_gauge.py --list       list serial ports and exit
    python portal_gauge.py --port COM5  use a specific port instead of auto-detect
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time

import psutil

APP_NAME = "Portal Gauge"
APP_VERSION = "2.5.0"
UPDATE_REPO = "Aizenrath/portal-gauge"     # GitHub repo whose "latest" release holds the apps
DEVICE_ID = "PORTAL-GAUGE"
ESPRESSIF_VID = 0x303A          # only ports with this USB vendor ID are ever probed
SEND_INTERVAL = 0.5             # seconds between stat updates
GPU_INTERVAL = 1.0              # GPU is sampled less often (it is slower to read)
RETRY_INTERVAL = 2.0            # seconds between searches when no light is found

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")

SOURCES = ["CPU", "RAM", "GPU"]                   # what a ring can show (index = protocol value)
LEGACY_PRESETS = [(0, 2), (0, 1), (1, 2)]          # firmware 2.0 "modes" -> (left, right)
BRIGHTNESS = ["Low", "Medium", "High", "Max"]
COLOURS = [("White", "FFFFFF"), ("Ice blue", "8FD8FF"), ("Cyan", "00E5FF"), ("Blue", "2060FF"),
           ("Purple", "9B40FF"), ("Magenta", "FF2BD6"), ("Orange", "FF7A00"), ("Red", "FF1A1A"),
           ("Green", "20FF60")]
IDLE_STYLES = ["Comet", "Breathing", "Off"]
SPEEDS = ["Fast", "Normal", "Smooth"]
NIGHT_DEFAULT = ("22:00", "07:00")      # night mode dims the light between these times


# ----------------------------------------------------------------------------
# App settings (things the light itself doesn't store)
# ----------------------------------------------------------------------------

def _config_dir() -> str:
    if IS_MAC:
        base = os.path.expanduser("~/Library/Application Support")
    elif IS_WIN:
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(base, APP_NAME)


class AppSettings:
    def __init__(self) -> None:
        self.path = os.path.join(_config_dir(), "settings.json")
        self.night_mode = False
        self.night_start, self.night_end = NIGHT_DEFAULT
        try:
            with open(self.path) as fh:
                data = json.load(fh)
            self.night_mode = bool(data.get("night_mode", False))
            self.night_start = _hhmm(data.get("night_start"), NIGHT_DEFAULT[0])
            self.night_end = _hhmm(data.get("night_end"), NIGHT_DEFAULT[1])
        except (OSError, ValueError, AttributeError):
            pass

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w") as fh:
                json.dump({"night_mode": self.night_mode, "night_start": self.night_start,
                           "night_end": self.night_end}, fh)
        except OSError:
            pass


def _hhmm(value, default: str) -> str:
    try:
        h, m = (int(x) for x in str(value).split(":"))
        if 0 <= h < 24 and 0 <= m < 60:
            return f"{h:02d}:{m:02d}"
    except (ValueError, TypeError):
        pass
    return default


def in_night(now: datetime.time, start: str, end: str) -> bool:
    """True if `now` is inside [start, end), which may wrap past midnight."""
    s = datetime.time(*map(int, start.split(":")))
    e = datetime.time(*map(int, end.split(":")))
    if s == e:
        return False
    return (s <= now < e) if s < e else (now >= s or now < e)


# ----------------------------------------------------------------------------
# Start at login
# ----------------------------------------------------------------------------

LAUNCH_AGENT = os.path.expanduser("~/Library/LaunchAgents/com.blackportal3d.portalgauge.plist")
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _launch_command() -> list[str]:
    """How to start this app again at login (icon only): the packaged app, or python + script."""
    if getattr(sys, "frozen", False):
        if IS_MAC and ".app/Contents/MacOS" in sys.executable:
            app = sys.executable.split(".app/Contents/MacOS")[0] + ".app"
            return ["/usr/bin/open", "-a", app, "--args", "--background"]
        return [sys.executable, "--background"]
    py = sys.executable
    if IS_WIN and py.lower().endswith("python.exe"):
        py = py[:-10] + "pythonw.exe"          # no console window
    return [py, os.path.abspath(__file__), "--background"]


def login_item_supported() -> bool:
    return IS_MAC or IS_WIN


def login_item_enabled() -> bool:
    if IS_MAC:
        return os.path.exists(LAUNCH_AGENT)
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as k:
                winreg.QueryValueEx(k, APP_NAME)
            return True
        except OSError:
            return False
    return False


def set_login_item(enabled: bool) -> None:
    cmd = _launch_command()
    if IS_MAC:
        if enabled:
            args = "".join(f"<string>{c}</string>" for c in cmd)
            plist = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                     '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                     '<plist version="1.0"><dict>'
                     '<key>Label</key><string>com.blackportal3d.portalgauge</string>'
                     f'<key>ProgramArguments</key><array>{args}</array>'
                     '<key>RunAtLoad</key><true/></dict></plist>\n')
            os.makedirs(os.path.dirname(LAUNCH_AGENT), exist_ok=True)
            with open(LAUNCH_AGENT, "w") as fh:
                fh.write(plist)
        elif os.path.exists(LAUNCH_AGENT):
            os.remove(LAUNCH_AGENT)
    elif IS_WIN:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, " ".join(f'"{c}"' for c in cmd))
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except OSError:
                    pass


# ----------------------------------------------------------------------------
# GPU readers
# ----------------------------------------------------------------------------

class GpuReader:
    """Returns GPU load 0-100, or None if this computer can't report it."""

    def read(self) -> float | None:
        return None

    def close(self) -> None:
        pass


class MacGpuReader(GpuReader):
    """Apple Silicon (and most Intel Macs): utilisation from the IOAccelerator
    performance statistics. No admin rights needed."""

    PATTERN = re.compile(r'"(?:Device Utilization %|GPU Activity\(%\))"\s*=\s*(\d+)')

    def read(self) -> float | None:
        try:
            out = subprocess.run(
                ["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"],
                capture_output=True, text=True, timeout=2,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        values = [int(v) for v in self.PATTERN.findall(out)]
        return float(min(100, max(values))) if values else None


class WinGpuReader(GpuReader):
    """Windows 10/11: GPU load like Task Manager (NVIDIA, AMD, Intel). Needs pywin32.

    First choice: the 'GPU Engine' performance counters (fast). Their names are translated on
    non-English Windows, so if they can't be found, fall back to the same data through WMI,
    whose class names are always English."""

    COUNTER = r"\GPU Engine(*engtype_3D)\Utilization Percentage"
    REFRESH = 10.0   # re-list counter instances (they change as apps start/stop)
    WMI_QUERY = ("SELECT Name, UtilizationPercentage FROM "
                 "Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine")

    def __init__(self) -> None:
        import win32pdh  # noqa: F401  (fail early if pywin32 is missing)
        self._pdh = win32pdh
        self._query = None
        self._counters: list = []
        self._built_at = 0.0
        self._use_wmi = False
        self._wmi = None

    # -- performance counters
    def _build(self) -> None:
        self.close()
        pdh = self._pdh
        self._query = pdh.OpenQuery()
        self._counters = []
        for path in pdh.ExpandCounterPath(self.COUNTER):
            try:
                self._counters.append(pdh.AddCounter(self._query, path))
            except Exception:
                pass
        pdh.CollectQueryData(self._query)   # rate counters need a first sample
        self._built_at = time.monotonic()

    def _read_pdh(self) -> float | None:
        pdh = self._pdh
        if self._query is None or time.monotonic() - self._built_at > self.REFRESH:
            self._build()
            time.sleep(0.1)
        if not self._counters:
            raise LookupError("no GPU engine counters")
        pdh.CollectQueryData(self._query)
        total = 0.0
        for c in self._counters:
            try:
                total += pdh.GetFormattedCounterValue(c, pdh.PDH_FMT_DOUBLE)[1]
            except Exception:
                pass   # process ended since the list was built
        return min(100.0, total)

    # -- WMI fallback (language independent)
    def _read_wmi(self) -> float | None:
        if self._wmi is None:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()          # this runs on the device thread
            self._wmi = win32com.client.GetObject("winmgmts:root\\cimv2")
        rows = self._wmi.ExecQuery(self.WMI_QUERY)
        total, found = 0.0, False
        for row in rows:
            if "engtype_3D" in str(row.Name):
                found = True
                total += float(row.UtilizationPercentage or 0)
        return min(100.0, total) if found else None

    def read(self) -> float | None:
        if not self._use_wmi:
            try:
                return self._read_pdh()
            except Exception:
                self.close()
                self._use_wmi = True          # counters missing or translated: try WMI from now on
        try:
            return self._read_wmi()
        except Exception:
            return None

    def close(self) -> None:
        if self._query is not None:
            try:
                self._pdh.CloseQuery(self._query)
            except Exception:
                pass
        self._query = None
        self._counters = []


def make_gpu_reader() -> GpuReader:
    try:
        if IS_MAC:
            return MacGpuReader()
        if IS_WIN:
            return WinGpuReader()
    except Exception as exc:
        print(f"GPU reading not available: {exc}", file=sys.stderr)
    return GpuReader()


# ----------------------------------------------------------------------------
# Firmware updates (firmware .bin files are bundled with the app by the build)
# ----------------------------------------------------------------------------

APP_OFFSET = 0x10000      # the program partition; settings (NVS) live below it and are kept

def _resource_dir() -> str:
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def bundled_firmware() -> tuple[str | None, dict[str, str]]:
    """(version, {"esp32c3": path, "esp32c6": path}) of the firmware shipped with this app."""
    folder = os.path.join(_resource_dir(), "firmware")
    try:
        with open(os.path.join(folder, "version.txt")) as fh:
            version = fh.read().strip() or None
    except OSError:
        return None, {}
    files = {}
    for chip in ("esp32c3", "esp32c6"):
        path = os.path.join(folder, f"PortalGauge-{chip}.bin")
        if os.path.exists(path):
            files[chip] = path
    return (version if files else None), files


def version_tuple(v: str | None) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in (v or "").split("."))
    except ValueError:
        return ()


def update_available(current: str | None) -> bool:
    bundled, _ = bundled_firmware()
    return bool(bundled and current and version_tuple(bundled) > version_tuple(current))


class _ProgressWriter:
    """Collects esptool's console output and turns 'NN %' into progress callbacks."""

    PCT = re.compile(r"(\d+(?:\.\d+)?)\s?%")

    def __init__(self, progress_cb, log) -> None:
        self.progress_cb, self.log, self.text = progress_cb, log, ""

    def write(self, s: str) -> int:
        self.text += s
        for m in self.PCT.finditer(s):
            try:
                self.progress_cb(min(100, int(float(m.group(1)))))
            except ValueError:
                pass
        if self.log:
            self.log(s)
        return len(s)

    def flush(self) -> None:
        pass


def _run_esptool(args: list[str], writer: _ProgressWriter) -> tuple[bool, str]:
    import contextlib
    import esptool
    try:
        with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
            esptool.main(args)
        return True, ""
    except SystemExit as exc:
        return exc.code in (0, None), writer.text[-400:]
    except Exception as exc:          # esptool.FatalError, serial errors...
        return False, f"{exc}\n{writer.text[-400:]}"


def detect_chip(port: str) -> str | None:
    w = _ProgressWriter(lambda _p: None, None)
    ok, _ = _run_esptool(["--port", port, "--chip", "auto", "--after", "hard_reset", "chip_id"], w)
    m = re.search(r"ESP32-?(C3|C6)", w.text, re.I)
    return f"esp32{m.group(1).lower()}" if m else None


def flash_firmware(port: str, chip: str | None, progress_cb=lambda p: None, log=None) -> tuple[bool, str]:
    """Write the bundled firmware's program to the light. Settings stored on the light are kept."""
    version, files = bundled_firmware()
    if not files:
        return False, "This app build doesn't include firmware."
    chip = chip or detect_chip(port)
    if chip not in files:
        return False, f"Couldn't identify the board (got {chip or 'nothing'})."
    w = _ProgressWriter(progress_cb, log)
    ok, detail = _run_esptool(["--port", port, "--chip", chip, "--baud", "460800",
                               "--before", "default_reset", "--after", "hard_reset",
                               "write_flash", hex(APP_OFFSET), files[chip]], w)
    if ok:
        progress_cb(100)
        return True, f"Firmware {version} installed."
    return False, "Update failed. Unplug the light, plug it back in and try again.\n\n" + detail


# ----------------------------------------------------------------------------
# App updates (from the GitHub "latest" release; the repo must be public)
# ----------------------------------------------------------------------------

class UpdateError(Exception):
    pass


def _https_context():
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _http_get(url: str, timeout: float = 15):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": f"PortalGauge/{APP_VERSION}"})
    return urllib.request.urlopen(req, timeout=timeout, context=_https_context())


def can_self_update() -> bool:
    """Only the packaged apps can replace themselves."""
    return bool(getattr(sys, "frozen", False)) and (IS_MAC or IS_WIN)


def check_app_update() -> dict | None:
    """Returns {"app", "firmware", "url"} if the latest release has a newer app, else None.
    Raises UpdateError if the check itself failed (offline, repo not public...)."""
    base = f"https://github.com/{UPDATE_REPO}/releases/latest/download/"
    try:
        with _http_get(base + "version.json") as r:
            info = json.loads(r.read().decode())
    except Exception as exc:
        raise UpdateError(f"Couldn't check for updates ({exc}).") from exc
    latest = str(info.get("app", ""))
    if version_tuple(latest) <= version_tuple(APP_VERSION):
        return None
    asset = info.get("mac" if IS_MAC else "windows") or ("PortalGauge-mac.zip" if IS_MAC else "PortalGauge.exe")
    return {"app": latest, "firmware": info.get("firmware"), "url": base + asset}


def download(url: str, dest: str, progress_cb=lambda p: None) -> None:
    try:
        with _http_get(url, timeout=30) as r, open(dest, "wb") as fh:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total:
                    progress_cb(int(done * 100 / total))
    except Exception as exc:
        raise UpdateError(f"Download failed ({exc}).") from exc
    if os.path.getsize(dest) < 1_000_000:          # an error page, not an app
        raise UpdateError("Download failed (the file is incomplete).")


def prepare_app_update(update: dict, progress_cb=lambda p: None) -> list[str]:
    """Download the new app and stage it. Returns the command that swaps it in and restarts;
    run it with start_updater() right before quitting."""
    import subprocess
    import tempfile
    if not can_self_update():
        raise UpdateError("Automatic updates only work in the installed app.")
    pid = os.getpid()
    if IS_MAC:
        app = sys.executable.split(".app/Contents/MacOS")[0] + ".app"
        if "/AppTranslocation/" in app or not app.endswith(".app"):
            raise UpdateError("Move Portal Gauge into your Applications folder first, then try again.")
        if not os.access(os.path.dirname(app), os.W_OK):
            raise UpdateError(f"Can't write to {os.path.dirname(app)}. Download the update manually.")
        work = tempfile.mkdtemp(prefix="portalgauge-")
        zip_path = os.path.join(work, "update.zip")
        download(update["url"], zip_path, progress_cb)
        if subprocess.run(["/usr/bin/ditto", "-x", "-k", zip_path, work]).returncode != 0:
            raise UpdateError("Couldn't unpack the update.")
        new_app = os.path.join(work, "Portal Gauge.app")
        if not os.path.isdir(new_app):
            raise UpdateError("The update doesn't contain the app.")
        script = os.path.join(work, "install.sh")
        with open(script, "w") as fh:
            fh.write(f"""#!/bin/bash
# Portal Gauge updater: wait for the app to quit, swap in the new version, start it.
while kill -0 {pid} 2>/dev/null; do sleep 0.3; done
OLD="{app}"; NEW="{new_app}"
rm -rf "$OLD.old"
if mv "$OLD" "$OLD.old" && mv "$NEW" "$OLD"; then rm -rf "$OLD.old"; else mv "$OLD.old" "$OLD"; fi
xattr -dr com.apple.quarantine "$OLD" 2>/dev/null
open "$OLD"
rm -rf "{work}"
""")
        return ["/bin/bash", script]
    # Windows: a running .exe can't be overwritten, so a small batch file swaps it after we exit
    exe = sys.executable
    folder = os.path.dirname(exe)
    if not os.access(folder, os.W_OK):
        raise UpdateError(f"Can't write to {folder}. Move PortalGauge.exe to e.g. Documents, "
                          "or download the update manually.")
    new_exe = exe + ".new"
    download(update["url"], new_exe, progress_cb)
    bat = os.path.join(tempfile.gettempdir(), "portalgauge-update.bat")
    log = os.path.join(tempfile.gettempdir(), "portalgauge-update.log")
    # A running .exe is locked, so 'move' keeps failing until the app has quit; then it succeeds.
    with open(bat, "w") as fh:
        fh.write(f"""@echo off
rem Portal Gauge updater: swap in the new version once the app has quit, then start it.
echo %date% %time% updater started >> "{log}"
set tries=0
:swap
move /Y "{new_exe}" "{exe}" >nul 2>&1 && goto done
set /a tries+=1
if %tries% geq 90 goto fail
ping -n 2 127.0.0.1 >nul
goto swap
:done
echo %date% %time% swapped after %tries% retries >> "{log}"
start "" "{exe}"
del "%~f0"
exit /b 0
:fail
echo %date% %time% gave up, the old app is still running >> "{log}"
del "%~f0"
exit /b 1
""")
    return ["cmd.exe", "/c", bat]


def selftest_checks() -> tuple[list[str], bool]:
    """Check the parts a packaged app needs. Returns (report lines, all ok)."""
    lines, ok = [], True

    def check(name, fn, required=True):
        nonlocal ok
        try:
            lines.append(f"ok   {name}: {fn()}")
        except Exception as exc:
            lines.append(f"{'FAIL' if required else 'warn'} {name}: {exc!r}")
            ok = ok and not required

    frozen = bool(getattr(sys, "frozen", False))
    def fw():
        v, files = bundled_firmware()
        if frozen and not files:
            raise RuntimeError("no firmware bundled")
        return f"{v} {sorted(files)}"
    check("bundled firmware", fw)
    check("esptool", lambda: __import__("esptool").__version__)
    check("serial ports", lambda: f"{len(__import__('serial.tools.list_ports', fromlist=['x']).comports())} found")
    check("stats", lambda: Stats().sample())
    check("https", lambda: _https_context().protocol)
    if IS_WIN:
        check("win32pdh", lambda: __import__("win32pdh").__name__)
        check("wmi (win32com)", lambda: (__import__("pythoncom"), __import__("win32com.client"))[1].__name__)
        check("gpu reader", lambda: WinGpuReader().read(), required=False)
    if IS_MAC:
        check("gpu reader", lambda: MacGpuReader().read(), required=False)
    check("self-update supported", lambda: can_self_update(), required=False)
    return lines, ok


def start_updater(cmd: list[str]) -> None:
    import subprocess
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WIN:
        kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000   # detached, new group, no window
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


# ----------------------------------------------------------------------------
# Stats
# ----------------------------------------------------------------------------

class Stats:
    def __init__(self) -> None:
        self.gpu_reader = make_gpu_reader()
        self._gpu: float | None = None
        self._gpu_at = 0.0
        psutil.cpu_percent(interval=None)   # first call primes the counter

    def sample(self) -> tuple[float, float, float | None]:
        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory().percent
        now = time.monotonic()
        if now - self._gpu_at >= GPU_INTERVAL:
            self._gpu = self.gpu_reader.read()
            self._gpu_at = now
        return cpu, ram, self._gpu

    @staticmethod
    def format_line(cpu: float, ram: float, gpu: float | None) -> str:
        g = -1 if gpu is None else round(gpu)
        return f"C{round(cpu)} R{round(ram)} G{g}\n"


# ----------------------------------------------------------------------------
# Device link
# ----------------------------------------------------------------------------

STATE_RE = re.compile(r"STATE P(\d)(\d) B(\d) T(\d)")
LEGACY_STATE_RE = re.compile(r"STATE M(\d) B(\d) T(\d)")   # firmware 2.0


class DeviceLink(threading.Thread):
    """Finds the light, streams stats, applies settings. Runs in the background."""

    def __init__(self, port: str | None = None, verbose: bool = False,
                 on_change=None) -> None:
        super().__init__(daemon=True)
        self.fixed_port = port
        self.verbose = verbose
        self.on_change = on_change or (lambda: None)
        self.stats = Stats()
        self.commands: queue.Queue[str] = queue.Queue()
        self.stop_event = threading.Event()
        self.ser = None
        self.port_name: str | None = None
        self.left = 0           # CPU
        self.right = 2          # GPU
        self.legacy = False     # firmware 2.0 only understands presets
        self.gpu_ok: bool | None = None
        self.brightness = 2
        self.theme = 0
        self.accent = "FFFFFF"
        self.idle = 0
        self.speed = 1
        self.alert = True
        self.dim_ring = True
        self.peak = False
        self.night_active = None     # what we last told the light (None = not yet)
        self.fw_version: str | None = None
        self.fw_chip: str | None = None
        self.pause_request = threading.Event()   # set while something else (the updater) uses the port
        self.paused = threading.Event()
        self.settings = AppSettings()
        self.last = (0.0, 0.0, None)
        self._rx = b""

    # -- public API (thread-safe) --
    @property
    def connected(self) -> bool:
        return self.ser is not None

    def send_command(self, cmd: str) -> None:
        self.commands.put(cmd)

    def set_sources(self, left: int, right: int) -> None:
        self.left, self.right = left, right
        if self.legacy:
            pair = (left, right)
            if pair in LEGACY_PRESETS:
                self.send_command(f"M{LEGACY_PRESETS.index(pair)}")
        else:
            self.send_command(f"P{left}{right}")

    def set_colour(self, hex_rgb: str | None) -> None:
        """None = load gradient, otherwise a single colour."""
        if hex_rgb is None:
            self.theme = 0
            self.send_command("T0")
        else:
            self.theme, self.accent = 1, hex_rgb
            self.send_command(f"K{hex_rgb} T1")

    def set_idle(self, i: int) -> None:
        self.idle = i
        self.send_command(f"I{i}")

    def set_speed(self, i: int) -> None:
        self.speed = i
        self.send_command(f"S{i}")

    def toggle(self, attr: str, key: str) -> None:
        value = not getattr(self, attr)
        setattr(self, attr, value)
        self.send_command(f"{key}{int(value)}")

    def set_night_mode(self, enabled: bool, start: str | None = None, end: str | None = None) -> None:
        self.settings.night_mode = enabled
        if start:
            self.settings.night_start = _hhmm(start, self.settings.night_start)
        if end:
            self.settings.night_end = _hhmm(end, self.settings.night_end)
        self.settings.save()
        self.night_active = None      # re-evaluate on the next cycle

    def _night_now(self) -> bool:
        if not self.settings.night_mode:
            return False
        return in_night(datetime.datetime.now().time(), self.settings.night_start, self.settings.night_end)

    def set_left(self, src: int) -> None:
        self.set_sources(src, self.right)

    def set_right(self, src: int) -> None:
        self.set_sources(self.left, src)

    def set_brightness(self, b: int) -> None:
        self.brightness = b
        self.send_command(f"B{b}")

    def set_theme(self, t: int) -> None:
        self.theme = t
        self.send_command(f"T{t}")

    def stop(self) -> None:
        self.stop_event.set()

    # -- internals --
    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    @staticmethod
    def candidate_ports(fixed: str | None) -> list[str]:
        if fixed:
            return [fixed]
        from serial.tools import list_ports
        return [p.device for p in list_ports.comports() if p.vid == ESPRESSIF_VID]

    @staticmethod
    def open_port(name: str):
        import serial
        s = serial.Serial()
        s.port = name
        s.baudrate = 115200
        s.timeout = 0
        s.write_timeout = 1
        # Keep DTR/RTS low: on the ESP32-C6 USB port these lines can reset the chip.
        s.dtr = False
        s.rts = False
        s.open()
        return s

    def _probe(self, name: str):
        try:
            s = self.open_port(name)
        except Exception as exc:
            self._log(f"  {name}: can't open ({exc})")
            return None
        try:
            s.reset_input_buffer()
            s.write(b"\n?\n")
            deadline = time.monotonic() + 1.5
            buf = b""
            while time.monotonic() < deadline:
                buf += s.read(256)
                if DEVICE_ID.encode() in buf:
                    self._rx = buf
                    return s
                time.sleep(0.05)
        except Exception as exc:
            self._log(f"  {name}: probe failed ({exc})")
        try:
            s.close()
        except Exception:
            pass
        return None

    def _connect(self) -> bool:
        for name in self.candidate_ports(self.fixed_port):
            self._log(f"Probing {name} ...")
            s = self._probe(name)
            if s:
                self.ser, self.port_name = s, name
                self.night_active = None
                self._log(f"Connected to light on {name}")
                self._handle_rx()
                self.on_change()
                return True
        return False

    def _disconnect(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        was = self.ser is not None
        self.ser = None
        self.fw_version = self.fw_chip = None
        if was:
            self._log("Light disconnected")
            self.on_change()

    def _handle_rx(self) -> None:
        if self.ser is not None:
            self._rx += self.ser.read(512)
        changed = False
        while b"\n" in self._rx:
            line, self._rx = self._rx.split(b"\n", 1)
            text = line.decode(errors="ignore")
            if text.startswith(DEVICE_ID):
                parts = text.split()
                self.fw_version = parts[1] if len(parts) > 1 else None
                self.fw_chip = parts[2] if len(parts) > 2 else None
                changed = True
            m = STATE_RE.search(text)
            if m:
                self.left, self.right, self.brightness, self.theme = (int(x) for x in m.groups())
                self.legacy = False
                changed = True
                for tok in text.split()[1:]:          # newer firmware adds more settings
                    k, v = tok[0], tok[1:]
                    try:
                        if k == "K": self.accent = v.upper().zfill(6)
                        elif k == "I": self.idle = int(v)
                        elif k == "S": self.speed = int(v)
                        elif k == "A": self.alert = v == "1"
                        elif k == "D": self.dim_ring = v == "1"
                        elif k == "H": self.peak = v == "1"
                        elif k == "N": self.night_active = v == "1"
                    except ValueError:
                        pass
            else:
                m = LEGACY_STATE_RE.search(text)
                if m:
                    preset, self.brightness, self.theme = (int(x) for x in m.groups())
                    self.left, self.right = LEGACY_PRESETS[preset % 3]
                    self.legacy = True
                    changed = True
        if len(self._rx) > 1024:
            self._rx = b""
        if changed:
            self.on_change()

    # -- firmware update support
    def pause(self, timeout: float = 5.0) -> bool:
        """Release the USB port (for the firmware updater). Returns True once released."""
        self.paused.clear()
        self.pause_request.set()
        return self.paused.wait(timeout)

    def resume(self) -> None:
        self.pause_request.clear()

    def update_firmware(self, progress_cb=lambda p: None, log=None) -> tuple[bool, str]:
        """Pause the link, flash the bundled firmware, then reconnect. Blocking: call from a thread."""
        port, chip = self.port_name, self.fw_chip
        if not port:
            return False, "The light isn't connected."
        if not self.pause(timeout=5):
            return False, "Couldn't release the USB port."
        try:
            time.sleep(0.5)
            ok, msg = flash_firmware(port, chip, progress_cb, log)
        finally:
            time.sleep(2.0)            # let the light reboot and come back on USB
            self.resume()
        if not ok:
            return ok, msg
        # Don't report success until the light is back and answering with the new version.
        expected, _ = bundled_firmware()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if self.connected and self.fw_version:
                if self.fw_version == expected:
                    return True, f"Firmware {expected} installed. The light is back online."
                return False, (f"The light is back but reports firmware {self.fw_version} instead of "
                               f"{expected}. Try the update again.")
            time.sleep(0.5)
        return False, ("The new firmware was written, but the light hasn't come back yet.\n\n"
                       "Unplug the light, wait 3 seconds and plug it back in. It should reconnect "
                       "within a few seconds.\n\nIf it still doesn't, see \"Recovering the light\" "
                       "in the Portal Gauge guide.")

    def run(self) -> None:
        while not self.stop_event.is_set():
            if self.pause_request.is_set():
                if self.ser is not None:
                    try:
                        self.ser.write(b"X\n")
                    except Exception:
                        pass
                    self._disconnect()
                self.paused.set()
                self.stop_event.wait(0.1)
                continue
            if self.ser is None:
                try:
                    found = self._connect()
                except Exception as exc:
                    self._log(f"Search error: {exc}")
                    found = False
                if not found:
                    self.stop_event.wait(RETRY_INTERVAL)
                    continue
            try:
                night = self._night_now()
                if night != self.night_active and not self.legacy:
                    self.night_active = night
                    self.send_command(f"N{int(night)}")
                while not self.commands.empty():
                    self.ser.write((self.commands.get_nowait() + "\n").encode())
                self.last = self.stats.sample()
                gpu_ok = self.last[2] is not None
                if gpu_ok != self.gpu_ok:
                    self.gpu_ok = gpu_ok
                    self.on_change()
                line = Stats.format_line(*self.last)
                self.ser.write(line.encode())
                self._log(line.strip())
                self._handle_rx()
            except Exception as exc:
                self._log(f"Link error: {exc}")
                self._disconnect()
                continue
            self.stop_event.wait(SEND_INTERVAL)

        # shutting down: tell the light to go idle right away
        if self.ser is not None:
            try:
                self.ser.write(b"N0\nX\n")
                self.ser.flush()
            except Exception:
                pass
        self._disconnect()


# ----------------------------------------------------------------------------
# Tray UI
# ----------------------------------------------------------------------------

def make_icon_image(connected: bool, size: int = 64):
    from PIL import Image, ImageDraw
    k = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def box(m):
        return (m * k, m * k, size - m * k, size - m * k)

    # dark disc with a white ring - the "portal"
    d.ellipse(box(2), fill=(10, 10, 10, 255))
    d.ellipse(box(10), outline=(255, 255, 255, 255), width=round(6 * k))
    if connected:
        d.arc(box(10), start=-90, end=150, fill=(80, 220, 120, 255), width=round(6 * k))
        d.ellipse(box(26), fill=(255, 255, 255, 255))
    else:
        d.ellipse(box(28), fill=(110, 110, 110, 255))
    return img


# ----------------------------------------------------------------------------

def list_ports() -> None:
    from serial.tools import list_ports
    for p in list_ports.comports():
        tag = "  <- Espressif (light?)" if p.vid == ESPRESSIF_VID else ""
        vid = f"{p.vid:04X}" if p.vid is not None else "----"
        print(f"{p.device:24} VID {vid}  {p.description}{tag}")


def main() -> None:
    ap = argparse.ArgumentParser(description=f"{APP_NAME} companion app")
    ap.add_argument("--headless", action="store_true", help="no tray icon, log to console")
    ap.add_argument("--list", action="store_true", help="list serial ports and exit")
    ap.add_argument("--port", help="serial port to use (skips auto-detect)")
    ap.add_argument("--background", action="store_true", help="start with only the menu-bar/tray icon")
    ap.add_argument("--selftest", action="store_true", help="build the UI without a light and exit")
    args, _unknown = ap.parse_known_args()    # macOS may add its own arguments

    if args.list:
        list_ports()
        return

    if args.headless:
        link = DeviceLink(port=args.port, verbose=True)
        link.start()
        try:
            while link.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            link.stop()
            link.join(timeout=3)
        return

    from portal_gauge_ui import run_app
    sys.exit(run_app(DeviceLink(port=args.port), background=args.background, selftest=args.selftest))


if __name__ == "__main__":
    main()
