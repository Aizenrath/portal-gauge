@echo off
REM Builds a standalone dist\PortalGauge.exe (tray icon + settings window). Run on Windows.
cd /d "%~dp0"

if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -q -r requirements.txt

set QT_QPA_PLATFORM=offscreen
python portal_gauge.py --selftest || exit /b 1
set QT_QPA_PLATFORM=
python -c "import portal_gauge as p; p.make_icon_image(True, 256).save('icon.png')"

set EXTRA=
if exist firmware\version.txt set EXTRA=--add-data "firmware;firmware"
pyinstaller --noconfirm --onefile --noconsole --name PortalGauge --icon icon.png --hidden-import win32pdh --collect-all esptool %EXTRA% portal_gauge.py

echo Built: dist\PortalGauge.exe
