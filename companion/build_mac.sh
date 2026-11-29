#!/bin/bash
# Builds a standalone "Portal Gauge.app" (menu-bar icon + settings window). Run on a Mac.
# Output: dist/Portal Gauge.app and dist/PortalGauge-mac.zip
set -e
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

PY=.venv/bin/python3
# (re)create the environment if it's missing or was moved from another folder
if ! "$PY" -m pip --version >/dev/null 2>&1; then
  rm -rf .venv
  python3 -m venv .venv
fi
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r requirements.txt

QT_QPA_PLATFORM=offscreen "$PY" portal_gauge.py --selftest
"$PY" -c "import portal_gauge as p; p.make_icon_image(True, 512).save('icon.png')"

EXTRA=()
[ -f firmware/version.txt ] && EXTRA=(--add-data "firmware:firmware")   # firmware for in-app updates

rm -rf build "dist/Portal Gauge.app"
"$PY" -m PyInstaller --noconfirm --windowed --name "Portal Gauge" \
  --icon icon.png --collect-all esptool "${EXTRA[@]}" \
  --osx-bundle-identifier com.blackportal3d.portalgauge \
  portal_gauge.py

APP="dist/Portal Gauge.app"
plutil -insert LSUIElement -bool true "$APP/Contents/Info.plist"   # menu-bar app: no Dock icon
codesign --force --deep -s - "$APP"                                  # ad-hoc signature (not notarised)
(cd dist && rm -f PortalGauge-mac.zip && ditto -c -k --keepParent "Portal Gauge.app" PortalGauge-mac.zip)
echo "Built: $APP"
