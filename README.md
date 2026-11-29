# Portal Gauge

**A desk gauge that shows how hard your computer is working.** Two glowing rings show your CPU, GPU or memory load, live. Designed and made by **Black Portal 3D**.

- Works with **Mac** (Apple Silicon) and **Windows 10 / 11**
- Powered by the USB-C cable, no batteries
- Choose what each ring shows, its colours and brightness, plus night dimming and more
- Updates itself (app and gauge firmware) from the app

---

## 1. Download the app

Go to the **[latest release](../../releases/latest)** and download the file for your computer:

| Your computer | Download |
|---|---|
| Mac (M1, M2, M3, M4) | **PortalGauge-mac.zip** |
| Windows 10 / 11 | **PortalGauge.exe** |

## 2. Install and open it

### Mac
1. Double-click **PortalGauge-mac.zip** to unzip it. You get **Portal Gauge**.
2. Drag **Portal Gauge** into your **Applications** folder.
3. **First time only:** macOS checks apps downloaded from outside the App Store, so the first launch takes these steps:
   1. Double-click **Portal Gauge**. macOS says it can't verify the app. Click **Done** (not "Move to Bin").
   2. Open **System Settings → Privacy & Security** and scroll down to **Security**.
   3. Next to *"Portal Gauge" was blocked…*, click **Open Anyway**, then confirm with your password or Touch ID.
   4. Click **Open Anyway** once more in the dialog that appears.

   After that it opens normally every time.
4. A ring icon appears in the **menu bar** at the top of the screen, and the Portal Gauge window opens.

### Windows
1. Make a folder **Portal Gauge** in your **Documents** and move **PortalGauge.exe** into it.
   Keep it somewhere you can write to (not *Program Files*), so the app can update itself.
2. Double-click it.
3. **First time only:** if a blue box says *"Windows protected your PC"*, click **More info**, then **Run anyway**.
4. A ring icon appears in the **system tray** (bottom right, next to the clock; click **^** if you don't see it), and the Portal Gauge window opens.

## 3. Plug in the gauge

Connect the gauge to your computer with its USB-C cable. Within a few seconds the window shows **● Connected** and the rings start moving.

- When the app isn't running, the rings show a slow white animation. That's normal.
- To have the gauge work every time you turn on the computer, tick **Start at login** in the window.

---

## Using the app

**Mac:** click the ring icon in the menu bar for the quick menu. Choose **Open Portal Gauge…** for the full window.
**Windows:** click the tray icon for the window, right-click it for the quick menu.

Closing the window keeps the gauge running. To stop it completely, use **Quit Portal Gauge**.

### What you can change

| Setting | What it does |
|---|---|
| **Left ring / Right ring** | What each ring shows: **CPU**, **RAM** (memory) or **GPU** (graphics). Default: CPU left, GPU right. |
| **Brightness** | 4 levels. |
| **Colours** | **Load gradient**: the ring goes green → yellow → red as the load rises. **Single colour**: pick one of the swatches, or **Custom…** for any colour. |
| **Idle animation** | What the rings do when the app isn't running: comet, breathing or off. |
| **Speed** | How fast the rings follow the load: fast, normal or smooth. |
| **Peak marker** | Marks the highest recent load for a few seconds. |
| **Show unlit ring** | A faint glow on the unlit part of each ring. |
| **Pulse above 95 %** | The ring pulses when the load is nearly maxed out. |
| **Night mode** | Dims the gauge between the times you choose. |
| **Start at login** | Starts the app automatically, with just the icon. |

The gauge remembers its own settings (rings, colours, brightness, effects), even when unplugged or moved to another computer.

### Reading the gauge
- Each ring has 8 segments, and each one is about 12.5 % load. The bar starts at the small gap at the bottom and fills clockwise.
- If a ring is set to **GPU** but your computer doesn't report graphics load, it shows **RAM** instead. The app tells you when this happens.

---

## Updates

Everything updates from the app's **Updates** section. You don't need to download anything again.

**App:** Portal Gauge checks for a new version when it starts and every few hours. When there is one, the menu shows **App update available…** and the window shows **Update app**. Click it, confirm, and the app downloads the new version, restarts by itself, and you're done.
- Mac: the app must be in your **Applications** folder to update itself.
- Windows: the .exe must be in a folder you can write to, like *Documents\Portal Gauge*.

**Gauge firmware:** new app versions can include improvements for the gauge itself. After an app update, the **Updates** section shows **Firmware update available**.
1. Click **Update firmware** and confirm.
2. **Keep the gauge plugged in** until it says it's done (about 30 seconds).

The app checks that the gauge comes back with the new version before it says the update is done. Your settings are kept.

### Recovering the light
If the gauge doesn't come back after an update:
1. **Unplug it, wait 3 seconds, plug it back in.** This fixes it almost every time. The app reconnects within a few seconds.
2. Still nothing? Quit and reopen the app, then click **Update firmware** again.
3. If the rings stay dark or the app never finds the gauge, you can restore it from a web page. Use **Chrome** or **Edge** on a computer:
   1. Download the full firmware file for your gauge from the [latest release](../../releases/latest): **PortalGauge-esp32c3-full.bin**. If support told you that you have the C6 model, take **PortalGauge-esp32c6-full.bin** instead.
   2. Quit the Portal Gauge app.
   3. Open https://espressif.github.io/esptool-js/, click **Connect** and pick the gauge (*USB JTAG/serial debug unit*).
   4. Set **Flash Address** to `0x0`, choose the file you downloaded and click **Program**.
   5. When it finishes, unplug and replug the gauge and open the app.

   This restores the factory firmware and resets the gauge's settings.
4. Still stuck? Contact us (see **Support** below) and we'll sort it out.

---

## Troubleshooting

**The window says "Looking for the light…"**
- Check the USB-C cable is firmly connected at both ends. Some cables are **charge-only**, so try another cable if it never connects.
- Try a different USB port, preferably directly on the computer rather than through a hub.
- Only one program can talk to the gauge at a time. Close any other software that uses serial/USB devices (e.g. Arduino IDE).

**The rings show the white animation but no load**
- The app isn't running or isn't connected. Open it from Applications (Mac) or the .exe (Windows).

**The GPU ring shows the same as RAM**
- Your computer doesn't report graphics load to apps. The note in the window confirms this. Set that ring to CPU or RAM instead.

**Windows: the antivirus warns about PortalGauge.exe**
- Small independent apps without a paid code-signing certificate sometimes get flagged. The app only reads load numbers and talks to the gauge over USB.

**Mac: macOS says it can't verify the app, or there's no "Open Anyway" button**
- Follow step 2.3 above. The **Open Anyway** button appears in Privacy & Security only after you've tried to open the app once, and only for about an hour after that.

**Mac: "Portal Gauge is damaged and can't be opened"**
- This happens to downloaded apps that macOS hasn't seen before. Open **Terminal** and paste this line, then open the app again:
  `xattr -dr com.apple.quarantine "/Applications/Portal Gauge.app"`

**The gauge is too bright at night**
- Turn on **Night mode** and set the hours, or lower the **Brightness**.

## Uninstall
- **Mac:** quit from the menu-bar icon, untick *Start at login* first if it was on, then drag **Portal Gauge** from Applications to the Bin.
- **Windows:** quit from the tray icon, untick *Start at login* first if it was on, then delete **PortalGauge.exe**.

## Support

Questions or problems? Contact **Black Portal 3D**:

- Website: [www.blackportal3d.com](https://www.blackportal3d.com)
- Email: [info@blackportal3d.com](mailto:info@blackportal3d.com)
- Instagram: [@blackportal_3d](https://www.instagram.com/blackportal_3d/)

---

*Building or modifying Portal Gauge yourself? See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).*
