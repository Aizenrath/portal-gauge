"""CI test (Windows only): the self-updater really swaps a running .exe and starts the new one.

Uses copies of Windows' own whoami.exe / hostname.exe as stand-ins for the old and new app,
and a short-lived process as the "running app" the updater waits for.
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
shutil.copy(r"C:\Windows\System32\whoami.exe", old_exe)
new_bytes = open(r"C:\Windows\System32\hostname.exe", "rb").read() + b"\0" * 1_200_000  # > size check

class Resp(io.BytesIO):
    headers = {"Content-Length": str(len(new_bytes))}
    def __enter__(self): return self
    def __exit__(self, *a): pass

pg._http_get = lambda url, timeout=15: Resp(new_bytes)
sys.frozen = True
sys.executable = old_exe

# the "running app": a process that exits after ~3 s
app = subprocess.Popen(["ping", "-n", "4", "127.0.0.1"], stdout=subprocess.DEVNULL)
pg.os.getpid = lambda: app.pid
cmd = pg.prepare_app_update({"url": "x", "app": "9.9.9"})
assert os.path.exists(old_exe + ".new"), "new exe not downloaded"
pg.start_updater(cmd)

# the swap must wait while the app runs...
time.sleep(1.5)
assert open(old_exe, "rb").read()[:2] == b"MZ" and os.path.getsize(old_exe) < 1_000_000, "swapped too early"
# ...and happen after it exits
app.wait()
deadline = time.time() + 30
while time.time() < deadline and os.path.exists(old_exe + ".new"):
    time.sleep(0.5)
assert not os.path.exists(old_exe + ".new"), "updater didn't move the new exe into place"
assert os.path.getsize(old_exe) == len(new_bytes), "exe wasn't replaced"
print("windows updater test ok")
