# Portal Gauge: developer notes

For building, flashing and modifying Portal Gauge. The customer guide is the main [README](../README.md).

A minimal desk gauge with two LED rings side by side in a low black wedge. The left ring shows CPU load and the right ring shows GPU load. It's powered from the computer's USB-C port and works with macOS and Windows.

```
portal-gauge/
  firmware/
    PortalGauge/PortalGauge.ino   ESP32-C6 firmware (Arduino IDE)
    platformio.ini                same firmware for PlatformIO
  enclosure/                      printable parts + generator (kept out of the public repo)
  companion/
    portal_gauge.py               companion app: device link + stats (Mac + Windows)
    portal_gauge_ui.py            its window + menu-bar/tray menu (Qt / PySide6)
    firmware/                     (created by the build) firmware bundled for in-app updates
    requirements.txt
    build_mac.sh                  -> "Portal Gauge.app"
    build_windows.bat             -> PortalGauge.exe
```

## 1. Wiring

```
ESP32-C6-Zero          LEFT ring (8)          RIGHT ring (8)
  5V  ─────────────┬── 5V / VCC
                   └───────────────────────── 5V / VCC
  GND ─────────────┬── GND
                   └───────────────────────── GND
  GPIO2 ────────────── DIN
                       DOUT ───────────────── DIN
```

- The data line goes to the left ring first, then from its DOUT to the right ring's DIN.
- Keep the data wire short (under ~10 cm). A 330 Ω resistor in series with the data line is optional.
- Brightness is capped in firmware (`BRIGHTNESS_LEVELS`), so the light stays well within what a USB port can supply.

## 2. Firmware

**Arduino IDE**
1. Boards Manager: install **esp32 by Espressif Systems**, version 3.x.
2. Library Manager: install **Adafruit NeoPixel**.
3. Board: **ESP32C6 Dev Module** (or **ESP32C3 Dev Module** for an ESP32-C3-Zero). Set **Tools → USB CDC On Boot → Enabled** (recommended). Flash size: 4MB.
4. Open `firmware/PortalGauge/PortalGauge.ino` and upload.

**PlatformIO**: open the `firmware` folder and run Upload. It uses the community *pioarduino* platform.

**After assembly, set where each bar starts.** Each bar should begin just right of the small gap at the bottom of its ring and fill clockwise. Adjust per ring at the top of the sketch:
| Setting | What it does |
|---|---|
| `RING_START` `{left, right}` | which LED comes first after the zero mark |
| `RING_REVERSED` `{left, right}` | flip the fill direction |
| `BRIGHTNESS_LEVELS` | the 4 brightness steps |
| `PIN_LEDS` | data pin (default GPIO2) |

To set it quickly: run the companion app while the computer is idle, so only one or two LEDs light. If they aren't next to the gap, change `RING_START` and upload again. If the bar then fills anticlockwise, flip `RING_REVERSED`.

If the upload fails: hold **BOOT**, tap **RESET**, release BOOT, then upload again.

## 3. Using it

Each ring can show **CPU**, **RAM** or **GPU**. Choose separately in the app's window or its menu-bar / tray menu under **Left ring** and **Right ring**. The default is left = CPU, right = GPU. A ring set to GPU shows RAM instead on a computer that can't report GPU load, and the app menu says so.

- The bar goes from green to yellow to red as load rises, and pulses above 95 %. The **Mono** theme makes it all white.
- When you change a ring's source, both rings briefly show 1 / 2 / 3 white LEDs for CPU / RAM / GPU.
- With no app running, after 5 seconds both rings show a slow white idle animation.
- The light saves its sources, brightness and colours, so they survive unplugging.
- **More settings** in the app window (the menu has the most used ones):
  - **Colours:** the load gradient, or a single colour (white, ice blue, cyan, blue, purple, magenta, orange, red, green).
  - **Idle animation:** comet, breathing or off.
  - **Animation speed:** fast, normal or smooth.
  - **Colour:** also any custom colour from the colour picker.
  - **Options:** peak marker (shows the recent high for a few seconds), show unlit ring, pulse above 95 %, night mode with your own hours, start at login.
- **Mac:** the icon lives in the menu bar; click it for the menu, or choose *Open Portal Gauge…* for the window. **Windows:** click the tray icon for the window, right-click for the menu. Closing the window keeps the app running; quit from the menu or the window.
- The BOOT button (only reachable with the base open) cycles three presets with a short press (CPU|GPU, CPU|RAM, RAM|GPU) and the brightness when held.

## 4. Companion app

**Run from source (for testing):**
```
cd companion
pip install -r requirements.txt
python portal_gauge.py              # tray icon
python portal_gauge.py --headless   # prints what it sends, handy for debugging
python portal_gauge.py --list       # shows serial ports; the light is marked "Espressif"
```

**Build the apps to give to customers.** The easiest way is GitHub Actions: every push to `companion/` builds both apps and attaches them to the repo's **latest** release (`.github/workflows/build-apps.yml`). You can also run it by hand from the Actions tab. To build locally instead (PyInstaller can't build for another OS):
- Mac: `./build_mac.sh` makes `dist/Portal Gauge.app` (menu-bar only, no Dock icon).
- Windows: `build_windows.bat` makes `dist\PortalGauge.exe` (tray only, no console window).

**What it reads:**
| | Windows | Mac |
|---|---|---|
| CPU | ✅ | ✅ |
| RAM | ✅ | ✅ |
| GPU | ✅ NVIDIA / AMD / Intel (same counters as Task Manager) | ✅ Apple Silicon and most Intel Macs |

No admin rights are needed on either system.

**Safe with your printers:** the app only ever opens USB ports with Espressif's vendor ID (0x303A). It never touches other serial devices such as 3D printers, so it can't reset a printer mid-print. One limitation: if another ESP32 board is plugged in, the app opens it briefly to ask "are you a Portal Gauge?", and closes it again if it doesn't get the right answer.

**Start at login:**
- Mac: System Settings → General → Login Items → add *Portal Gauge*.
- Windows: press Win+R, type `shell:startup`, and put a shortcut to `PortalGauge.exe` in that folder.

## 5. Before selling

- **Unsigned apps:** macOS blocks unsigned apps by default (buyers need right-click → Open the first time), and Windows shows a SmartScreen "More info → Run anyway" warning. That's fine for the first sales if a setup card with screenshots goes in the box. Later, an Apple Developer account (about $99 a year) lets you notarise the Mac app, and a code-signing certificate removes the Windows warning.
- **CE marking:** the ESP32-C6 is a radio module, so a product sold in the EU needs a CE declaration (Radio Equipment Directive), even though this version only uses USB. Turning Wi-Fi/Bluetooth off in firmware doesn't remove the requirement, but using a pre-certified module makes the paperwork simpler.

## Serial protocol (for future features)

Newline-terminated ASCII at any baud rate (it's native USB).

| Direction | Message | Meaning |
|---|---|---|
| host → light | `?` | identify → `PORTAL-GAUGE 1.0.0` + `STATE …` |
| host → light | `C45 R62 G30` | stats 0–100, `G-1` = no GPU |
| host → light | `M0`–`M3` | mode |
| host → light | `B0`–`B3` | brightness |
| host → light | `T0` / `T1` | colour / mono |
| host → light | `X` | app quitting → idle now |
| light → host | `STATE M1 B2 T0` | current settings (sent on change, e.g. after a button press) |

## Firmware updates from the app

- The GitHub workflow compiles the firmware for **ESP32-C3** and **ESP32-C6** (`arduino-cli`, USB CDC on boot enabled). It puts the `.bin` files and `version.txt` in `companion/firmware/`, and PyInstaller bundles them into both apps.
- The app compares the light's version (from its `?` reply: `PORTAL-GAUGE 2.3.0 esp32c3`) with the bundled one, and offers **Update firmware** when the bundled one is newer.
- Updating pauses the USB link, then uses esptool to write only the program partition at `0x10000`. The light's saved settings (NVS) are kept. Firmware older than 2.3 doesn't report its chip, so the app asks esptool to detect it.
- **To release a new firmware:** change the code and bump `FW_VERSION`, then push. The new apps carry it, and customers see "Update available".
- **Building locally:** to get updates into a local build, put `PortalGauge-esp32c3.bin` / `PortalGauge-esp32c6.bin` and a `version.txt` in `companion/firmware/` before running `build_mac.sh` / `build_windows.bat`. In the Arduino IDE, use Sketch → Export Compiled Binary and take the `.ino.bin`.
- **Blank boards:** the release also has `PortalGauge-<chip>-full.bin` (bootloader, partitions and app). Flash it at `0x0`, with esptool or the web flasher at https://espressif.github.io/esptool-js/.

## App updates

- The release workflow uploads `version.json` (app and firmware versions plus asset names) to every release.
- The app reads `https://github.com/<repo>/releases/latest/download/version.json` 5 s after start and every 6 h. The repo is set in `UPDATE_REPO` in `portal_gauge.py`, and **it must be public** for customers to reach it. If the version is newer, the app offers **Update app**.
- **Mac:** the app downloads the zip, unpacks it with `ditto`, then starts a small script that waits for the app to quit, swaps the `.app` in place and reopens it. This needs the app in a writable folder, i.e. Applications, not translocated.
- **Windows:** the app downloads `PortalGauge.exe.new` next to the running exe, then starts a hidden batch file that waits for the app to exit, moves it over the old exe and starts it.
- Files the app downloads itself carry no quarantine / Mark-of-the-Web flag, so updates don't trigger Gatekeeper or SmartScreen again.
- CI runs the real Windows swap (`companion/tests/test_windows_updater.py`), and self-tests the **finished** .app and .exe (`--selftest`). That covers bundled firmware, esptool, serial ports, stats, HTTPS, and on Windows the pywin32 modules.

## Releasing (always test on a real light first)

Customers only ever get the **latest** release. Every push goes to a separate **testing** pre-release first.

1. Push to `main`. **Build apps** runs and updates the **testing** pre-release (title starts with "TESTING").
2. **Test on a real light:**
   - Download `PortalGauge-mac.zip` from the *testing* release and open the app.
   - With the light on the previous firmware, run **Update firmware**. The app must report "installed, the light is back online", and the rings must follow the load.
   - Check the window's settings change the light, and that it reconnects after unplug/replug.
   - **Windows:** run the same checks on a Windows PC with `PortalGauge.exe` from the testing release (connect, settings, firmware update, start at login).
3. **Publish:** Actions → **Build apps** → **Run workflow**, tick **publish**, then **Run**. This builds the same commit into the **latest** release.

### Pinned toolchain
The workflow pins **ESP32 core 3.3.10** and **Adafruit NeoPixel 1.15.6** (`ESP32_CORE` / `NEOPIXEL` at the top of the workflow). Core **3.3.12** built firmware that ran but didn't answer over USB, so any version change must go through the testing step above. Keep your Arduino IDE on the same versions so local builds match.
3. The builds are not code-signed. To remove the first-launch warnings later: notarise the Mac app (Apple Developer account, $99/year) and sign the Windows exe with a code-signing certificate.
