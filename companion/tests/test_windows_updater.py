"""CI test (Windows only): the self-updater really swaps a running .exe and starts the new one.

A copy of Windows' PING.EXE plays the running app (its file is locked while it runs, like the
real app), and HOSTNAME.EXE plays the downloaded new version.
"""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import portal_gauge as pg  # noqa: E402

assert pg.IS_WIN, "Windows only"
work = tempfile.mkdtemp()
old_exe = os.path.join(work, "PortalGauge.exe")
shutil.copy(r"C:\Windows\System32\PING.EXE", old_exe)
old_size = os.path.getsize(old_exe)
new_bytes = open(r"C:\Windows\System32\HOSTNAME.EXE", "rb").read() + b"\0" * 1_200_000

class Resp(io.BytesIO):
    headers = {"Content-Length": str(len(new_bytes))}
    def __enter__(self): return self
    def __exit__(self, *a): pass

pg._http_get = lambda url, timeout=15: Resp(new_bytes)
sys.frozen = True
sys.executable = old_exe
log = os.path.join(tempfile.gettempdir(), "portalgauge-update.log")
if os.path.exists(log):
    os.remove(log)

# the "running app": our stand-in exe itself, running for ~4 s (its file is locked meanwhile)
app = subprocess.Popen([old_exe, "-n", "5", "127.0.0.1"], stdout=subprocess.DEVNULL)
cmd = pg.prepare_app_update({"url": "x", "app": "9.9.9"})
assert os.path.exists(old_exe + ".new"), "new exe not downloaded"
pg.start_updater(cmd)

def show_log():
    print(open(log).read() if os.path.exists(log) else "(no updater log)")

time.sleep(2)
if os.path.getsize(old_exe) != old_size:
    show_log(); raise AssertionError("swapped while the app was still running")
app.wait()
deadline = time.time() + 40
while time.time() < deadline and os.path.exists(old_exe + ".new"):
    time.sleep(0.5)
show_log()
assert not os.path.exists(old_exe + ".new"), "updater didn't move the new exe into place"
assert os.path.getsize(old_exe) == len(new_bytes), "exe wasn't replaced"
print("windows updater test ok")
