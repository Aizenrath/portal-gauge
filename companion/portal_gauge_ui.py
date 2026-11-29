"""
Portal Gauge companion app - user interface (PySide6 / Qt)
Black Portal 3D

  * macOS:   menu-bar icon with the options menu, plus a settings window
  * Windows: tray icon (click = open window, right-click = menu), plus the same window

The window shows a live preview of both rings and every setting the light supports.
All device communication lives in portal_gauge.DeviceLink (a background thread); the
UI only reads its state and calls its setters.
"""

from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, QRectF, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox,
                               QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QSizePolicy, QSlider,
                               QSystemTrayIcon, QTimeEdit, QVBoxLayout, QWidget)

import portal_gauge as pg

INSTANCE_KEY = "BlackPortal.PortalGauge"

STYLE = """
QWidget#root { background: #0b0b0c; }
QWidget { color: #e6e6e6; font-size: 13px; }
QLabel#title { font-size: 18px; font-weight: 600; letter-spacing: 3px; color: #ffffff; }
QLabel#subtitle, QLabel#footer { color: #7d7d82; font-size: 12px; }
QLabel#section { color: #7d7d82; font-size: 11px; font-weight: 600; letter-spacing: 2px; }
QFrame#card { background: #141416; border: 1px solid #232327; border-radius: 12px; }
QComboBox, QTimeEdit {
  background: #1c1c1f; border: 1px solid #2c2c31; border-radius: 6px; padding: 4px 8px; min-height: 22px;
}
QComboBox:hover, QTimeEdit:hover { border-color: #4a4a52; }
QComboBox QAbstractItemView { background: #1c1c1f; selection-background-color: #34343a; border: 1px solid #2c2c31; }
QComboBox::drop-down { border: none; width: 18px; }
QPushButton {
  background: #1c1c1f; border: 1px solid #2c2c31; border-radius: 6px; padding: 5px 12px;
}
QPushButton:hover { border-color: #5a5a62; }
QPushButton#swatch { border-radius: 12px; padding: 0; min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px; }
QPushButton#danger { color: #ff8a8a; }
QSlider::groove:horizontal { height: 4px; background: #2c2c31; border-radius: 2px; }
QSlider::handle:horizontal { background: #ffffff; width: 14px; margin: -6px 0; border-radius: 7px; }
QSlider::sub-page:horizontal { background: #bdbdc4; border-radius: 2px; }
QCheckBox, QRadioButton { spacing: 8px; }
QProgressBar { background: #1c1c1f; border: 1px solid #2c2c31; border-radius: 5px; height: 10px; text-align: center; font-size: 10px; }
QProgressBar::chunk { background: #e6e6e6; border-radius: 4px; }
QPushButton#primary { background: #e6e6e6; color: #0b0b0c; border: none; font-weight: 600; }
QPushButton#primary:disabled { background: #2c2c31; color: #6a6a70; }
"""


# ---------------------------------------------------------------------------------- drawing

def segment_colour(pos_value: float, theme: int, accent: str) -> QColor:
    """Colour of a lit segment, matching the firmware: green -> yellow -> red, or a single colour."""
    if theme == 1:
        return QColor("#" + accent)
    v = max(0.0, min(100.0, pos_value))
    return QColor.fromHsvF((1.0 - v / 100.0) * (120.0 / 360.0), 1.0, 1.0)


def make_tray_icon(connected: bool, template: bool) -> QIcon:
    """Small ring icon. On macOS it is a 'template' (black + alpha) so it follows light/dark mode."""
    icon = QIcon()
    for size in (16, 18, 22, 32, 36, 44, 64):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = QColor(0, 0, 0) if template else QColor(235, 235, 235)
        w = max(1.5, size * 0.12)
        r = QRectF(w, w, size - 2 * w, size - 2 * w)
        pen = QPen(colour, w)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        if connected:
            p.drawArc(r, -80 * 16, -340 * 16)              # ring with a small gap at the bottom
        else:
            pen.setStyle(Qt.PenStyle.DotLine)
            p.setPen(pen)
            p.drawEllipse(r)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        d = size * 0.22
        p.drawEllipse(QRectF((size - d) / 2, (size - d) / 2, d, d))
        p.end()
        icon.addPixmap(pm)
    if template:
        icon.setIsMask(True)
    return icon


class RingPreview(QWidget):
    """Draws both rings the way the light shows them (8 segments, zero mark at 6 o'clock)."""

    def __init__(self, link: pg.DeviceLink, parent=None) -> None:
        super().__init__(parent)
        self.link = link
        self.shown = [0.0, 0.0]
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def ring_value(self, side: int) -> tuple[str, float | None]:
        cpu, ram, gpu = self.link.last
        src = self.link.left if side == 0 else self.link.right
        if src == 2 and gpu is None:
            src = 1                                       # same fallback as the firmware
        value = (cpu, ram, gpu)[src]
        return pg.SOURCES[src], value

    def tick(self) -> None:
        for side in (0, 1):
            _, v = self.ring_value(side)
            target = v if (v is not None and self.link.connected) else 0.0
            self.shown[side] += (target - self.shown[side]) * 0.35
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        size = min(h - 30, w / 2 - 30)
        theme, accent = self.link.theme, self.link.accent
        for side in (0, 1):
            cx = w / 2 + (-1 if side == 0 else 1) * (size / 2 + 18)
            cy = (h - 26) / 2
            rect = QRectF(cx - size / 2, cy - size / 2, size, size)
            label, raw = self.ring_value(side)
            value = self.shown[side]
            lit = value / 100.0 * 8
            band = size * 0.12
            for i in range(8):
                f = max(0.0, min(1.0, lit - i))
                start = 270 - i * 45 - 4                  # clockwise from 6 o'clock
                pen = QPen(QColor(40, 40, 44) if self.link.dim_ring else QColor(24, 24, 27), band)
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                p.setPen(pen)
                inner = rect.adjusted(band / 2, band / 2, -band / 2, -band / 2)
                p.drawArc(inner, int(start * 16), int(-37 * 16))
                if f > 0.02:
                    c = segment_colour((i + 0.5) * 100 / 8, theme, accent)
                    c.setAlphaF(0.25 + 0.75 * f)
                    pen.setColor(c)
                    p.setPen(pen)
                    p.drawArc(inner, int(start * 16), int(-37 * 16))
            # value in the middle, source underneath
            p.setPen(QColor(240, 240, 240))
            f = QFont(self.font())
            f.setPointSizeF(max(10.0, size * 0.16))
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            txt = "–" if (raw is None or not self.link.connected) else f"{round(value)}%"
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)
            f.setPointSizeF(11)
            f.setWeight(QFont.Weight.Normal)
            p.setFont(f)
            p.setPen(QColor(125, 125, 130))
            p.drawText(QRectF(cx - 80, cy + size / 2 + 6, 160, 20), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       ("LEFT · " if side == 0 else "RIGHT · ") + label)
        p.end()


# ---------------------------------------------------------------------------------- window

def card(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.setSpacing(10)
    head = QLabel(title.upper())
    head.setObjectName("section")
    lay.addWidget(head)
    return frame, lay


class SettingsWindow(QWidget):
    def __init__(self, link: pg.DeviceLink, quit_cb) -> None:
        super().__init__()
        self.link = link
        self.quit_cb = quit_cb
        self.setObjectName("root")
        self.setWindowTitle("Portal Gauge")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(460)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)

        # header
        head = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("PORTAL GAUGE")
        title.setObjectName("title")
        self.status = QLabel()
        self.status.setObjectName("subtitle")
        title_box.addWidget(title)
        title_box.addWidget(self.status)
        head.addLayout(title_box)
        head.addStretch(1)
        outer.addLayout(head)

        self.preview = RingPreview(link)
        outer.addWidget(self.preview)

        # rings
        c, lay = card("Rings")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.left_combo, self.right_combo = QComboBox(), QComboBox()
        for combo in (self.left_combo, self.right_combo):
            combo.addItems(pg.SOURCES)
        grid.addWidget(QLabel("Left ring"), 0, 0)
        grid.addWidget(self.left_combo, 0, 1)
        grid.addWidget(QLabel("Right ring"), 0, 2)
        grid.addWidget(self.right_combo, 0, 3)
        lay.addLayout(grid)
        self.gpu_note = QLabel("This computer doesn't report GPU load. Rings set to GPU show RAM.")
        self.gpu_note.setObjectName("subtitle")
        self.gpu_note.setWordWrap(True)
        lay.addWidget(self.gpu_note)
        outer.addWidget(c)
        self.left_combo.currentIndexChanged.connect(lambda i: self.link.set_left(i))
        self.right_combo.currentIndexChanged.connect(lambda i: self.link.set_right(i))

        # look
        c, lay = card("Look")
        row = QHBoxLayout()
        row.addWidget(QLabel("Brightness"))
        self.bright = QSlider(Qt.Orientation.Horizontal)
        self.bright.setRange(0, 3)
        self.bright.setPageStep(1)
        self.bright_label = QLabel()
        self.bright_label.setMinimumWidth(56)
        row.addWidget(self.bright, 1)
        row.addWidget(self.bright_label)
        lay.addLayout(row)
        self.bright.valueChanged.connect(self._on_bright)

        mode_row = QHBoxLayout()
        self.grad_radio = QRadioButton("Load gradient (green → red)")
        self.single_radio = QRadioButton("Single colour")
        grp = QButtonGroup(self)
        grp.addButton(self.grad_radio)
        grp.addButton(self.single_radio)
        mode_row.addWidget(self.grad_radio)
        mode_row.addWidget(self.single_radio)
        mode_row.addStretch(1)
        lay.addLayout(mode_row)
        self.grad_radio.toggled.connect(lambda on: on and self.link.set_colour(None))
        self.single_radio.toggled.connect(lambda on: on and self.link.theme == 0
                                          and self.link.set_colour(self.link.accent))

        sw_row = QHBoxLayout()
        sw_row.setSpacing(8)
        self.swatches: dict[str, QPushButton] = {}
        for name, hx in pg.COLOURS:
            b = QPushButton()
            b.setObjectName("swatch")
            b.setToolTip(name)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, h=hx: self.link.set_colour(h))
            self.swatches[hx] = b
            sw_row.addWidget(b)
        custom = QPushButton("Custom…")
        custom.clicked.connect(self._pick_colour)
        sw_row.addSpacing(6)
        sw_row.addWidget(custom)
        sw_row.addStretch(1)
        lay.addLayout(sw_row)

        g2 = QGridLayout()
        g2.setHorizontalSpacing(12)
        self.idle_combo, self.speed_combo = QComboBox(), QComboBox()
        self.idle_combo.addItems(pg.IDLE_STYLES)
        self.speed_combo.addItems(pg.SPEEDS)
        g2.addWidget(QLabel("Idle animation"), 0, 0)
        g2.addWidget(self.idle_combo, 0, 1)
        g2.addWidget(QLabel("Speed"), 0, 2)
        g2.addWidget(self.speed_combo, 0, 3)
        lay.addLayout(g2)
        self.idle_combo.currentIndexChanged.connect(lambda i: self.link.set_idle(i))
        self.speed_combo.currentIndexChanged.connect(lambda i: self.link.set_speed(i))
        outer.addWidget(c)

        # options
        c, lay = card("Options")
        g3 = QGridLayout()
        self.peak_cb = QCheckBox("Peak marker")
        self.dim_cb = QCheckBox("Show unlit ring")
        self.alert_cb = QCheckBox("Pulse above 95 %")
        self.login_cb = QCheckBox("Start at login")
        g3.addWidget(self.peak_cb, 0, 0)
        g3.addWidget(self.dim_cb, 0, 1)
        g3.addWidget(self.alert_cb, 1, 0)
        g3.addWidget(self.login_cb, 1, 1)
        lay.addLayout(g3)
        self.peak_cb.toggled.connect(lambda on: on != self.link.peak and self.link.toggle("peak", "H"))
        self.dim_cb.toggled.connect(lambda on: on != self.link.dim_ring and self.link.toggle("dim_ring", "D"))
        self.alert_cb.toggled.connect(lambda on: on != self.link.alert and self.link.toggle("alert", "A"))
        self.login_cb.toggled.connect(self._on_login)
        self.login_cb.setEnabled(pg.login_item_supported())

        night = QHBoxLayout()
        self.night_cb = QCheckBox("Night mode: dim from")
        self.night_from, self.night_to = QTimeEdit(), QTimeEdit()
        for t in (self.night_from, self.night_to):
            t.setDisplayFormat("HH:mm")
        night.addWidget(self.night_cb)
        night.addWidget(self.night_from)
        night.addWidget(QLabel("to"))
        night.addWidget(self.night_to)
        night.addStretch(1)
        lay.addLayout(night)
        self.night_cb.toggled.connect(self._on_night)
        self.night_from.timeChanged.connect(lambda _t: self._on_night(self.night_cb.isChecked()))
        self.night_to.timeChanged.connect(lambda _t: self._on_night(self.night_cb.isChecked()))
        outer.addWidget(c)

        # updates: app + firmware
        c, lay = card("Updates")
        arow = QHBoxLayout()
        self.app_label = QLabel()
        self.app_label.setWordWrap(True)
        self.app_button = QPushButton("Update app")
        self.app_button.setObjectName("primary")
        self.app_button.clicked.connect(self._update_app)
        arow.addWidget(self.app_label, 1)
        arow.addWidget(self.app_button)
        lay.addLayout(arow)
        self.app_update = None            # dict from check_app_update()
        self.app_check_error = ""
        self.app_busy = False
        self.app_signals = AppUpdateSignals()
        self.app_signals.checked.connect(self._app_checked)
        self.app_signals.ready.connect(self._app_ready)
        frow = QHBoxLayout()
        self.fw_label = QLabel()
        self.fw_label.setWordWrap(True)
        self.fw_button = QPushButton("Update firmware")
        self.fw_button.setObjectName("primary")
        self.fw_button.clicked.connect(self._update_firmware)
        frow.addWidget(self.fw_label, 1)
        frow.addWidget(self.fw_button)
        lay.addLayout(frow)
        self.fw_progress = QProgressBar()
        self.fw_progress.setRange(0, 100)
        self.fw_progress.setVisible(False)
        lay.addWidget(self.fw_progress)
        outer.addWidget(c)
        self.flashing = False
        self.flash_signals = FlashSignals()
        self.flash_signals.progress.connect(self.fw_progress.setValue)
        self.flash_signals.done.connect(self._flash_done)
        self.app_signals.progress.connect(self.fw_progress.setValue)

        # footer
        foot = QHBoxLayout()
        self.footer = QLabel()
        self.footer.setObjectName("footer")
        quit_btn = QPushButton("Quit Portal Gauge")
        quit_btn.setObjectName("danger")
        quit_btn.clicked.connect(self.quit_cb)
        foot.addWidget(self.footer)
        foot.addStretch(1)
        foot.addWidget(quit_btn)
        outer.addLayout(foot)

        self.refresh()

    # -- events
    def _on_bright(self, v: int) -> None:
        self.bright_label.setText(pg.BRIGHTNESS[v])
        if v != self.link.brightness:
            self.link.set_brightness(v)

    def _pick_colour(self) -> None:
        c = QColorDialog.getColor(QColor("#" + self.link.accent), self, "Ring colour")
        if c.isValid():
            self.link.set_colour(c.name()[1:].upper())
            self.refresh()

    def _on_login(self, on: bool) -> None:
        if on != pg.login_item_enabled():
            try:
                pg.set_login_item(on)
            except OSError as exc:
                print(f"Start at login failed: {exc}", file=sys.stderr)

    def _on_night(self, on: bool) -> None:
        self.link.set_night_mode(on, self.night_from.time().toString("HH:mm"),
                                 self.night_to.time().toString("HH:mm"))
        self.night_from.setEnabled(on)
        self.night_to.setEnabled(on)

    def _update_firmware(self) -> None:
        bundled, _ = pg.bundled_firmware()
        cur = self.link.fw_version or "unknown"
        answer = QMessageBox.question(
            self, "Update firmware",
            f"Install firmware {bundled} on the light (now {cur})?\n\n"
            "It takes about 30 seconds, including a check that the light comes back. "
            "Keep it plugged in until it's done. Your light's settings are kept.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.flashing = True
        self.fw_progress.setValue(0)
        self.fw_progress.setVisible(True)
        self.refresh()
        sig = self.flash_signals

        def work() -> None:
            ok, msg = self.link.update_firmware(progress_cb=sig.progress.emit)
            sig.done.emit(ok, msg)

        threading.Thread(target=work, daemon=True).start()

    def _flash_done(self, ok: bool, msg: str) -> None:
        self.flashing = False
        self.fw_progress.setVisible(False)
        self.refresh()
        if ok:
            QMessageBox.information(self, "Update firmware", msg)
        else:
            QMessageBox.warning(self, "Update firmware", msg)

    # -- app updates
    def check_app_update(self) -> None:
        if self.app_busy:
            return
        sig = self.app_signals

        def work() -> None:
            try:
                sig.checked.emit(pg.check_app_update(), "")
            except pg.UpdateError as exc:
                sig.checked.emit(None, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _app_checked(self, update, error: str) -> None:
        self.app_update, self.app_check_error = update, error
        self.refresh()

    def _update_app(self) -> None:
        u = self.app_update
        if not u:
            return
        if not pg.can_self_update():
            QMessageBox.information(self, "Update app",
                                    f"Download Portal Gauge {u['app']} from:\n"
                                    f"https://github.com/{pg.UPDATE_REPO}/releases/latest")
            return
        answer = QMessageBox.question(
            self, "Update app",
            f"Download and install Portal Gauge {u['app']}? The app restarts by itself when it's done.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.app_busy = True
        self.fw_progress.setValue(0)
        self.fw_progress.setVisible(True)
        self.refresh()
        sig = self.app_signals

        def work() -> None:
            try:
                cmd = pg.prepare_app_update(u, progress_cb=sig.progress.emit)
                sig.ready.emit(True, "", cmd)
            except pg.UpdateError as exc:
                sig.ready.emit(False, str(exc), None)
            except Exception as exc:
                sig.ready.emit(False, f"Update failed ({exc}).", None)

        threading.Thread(target=work, daemon=True).start()

    def _app_ready(self, ok: bool, msg: str, cmd) -> None:
        self.app_busy = False
        self.fw_progress.setVisible(False)
        if not ok:
            self.refresh()
            QMessageBox.warning(self, "Update app", msg)
            return
        pg.start_updater(cmd)          # waits for us to quit, swaps the app, starts the new one
        self.quit_cb()

    def closeEvent(self, event) -> None:      # closing the window keeps the app running in the menu bar/tray
        event.ignore()
        self.hide()

    # -- state -> controls (without triggering the handlers)
    def refresh(self) -> None:
        link = self.link
        widgets = [self.left_combo, self.right_combo, self.bright, self.grad_radio, self.single_radio,
                   self.idle_combo, self.speed_combo, self.peak_cb, self.dim_cb, self.alert_cb,
                   self.login_cb, self.night_cb, self.night_from, self.night_to]
        for wdg in widgets:
            wdg.blockSignals(True)
        self.left_combo.setCurrentIndex(link.left)
        self.right_combo.setCurrentIndex(link.right)
        self.bright.setValue(link.brightness)
        self.bright_label.setText(pg.BRIGHTNESS[link.brightness])
        self.grad_radio.setChecked(link.theme == 0)
        self.single_radio.setChecked(link.theme == 1)
        self.idle_combo.setCurrentIndex(link.idle)
        self.speed_combo.setCurrentIndex(link.speed)
        self.peak_cb.setChecked(link.peak)
        self.dim_cb.setChecked(link.dim_ring)
        self.alert_cb.setChecked(link.alert)
        self.login_cb.setChecked(pg.login_item_enabled())
        st = link.settings
        self.night_cb.setChecked(st.night_mode)
        self.night_from.setTime(QTime.fromString(st.night_start, "HH:mm"))
        self.night_to.setTime(QTime.fromString(st.night_end, "HH:mm"))
        self.night_from.setEnabled(st.night_mode)
        self.night_to.setEnabled(st.night_mode)
        for wdg in widgets:
            wdg.blockSignals(False)

        for hx, b in self.swatches.items():
            selected = link.theme == 1 and link.accent == hx
            ring = "#ffffff" if selected else "#2c2c31"
            b.setStyleSheet(f"QPushButton#swatch {{ background: #{hx}; border: 2px solid {ring}; }}")

        self.gpu_note.setVisible(link.gpu_ok is False)
        if link.connected:
            self.status.setText(f"● Connected  ·  {link.port_name}")
            self.status.setStyleSheet("color: #6fdc8c;")
        else:
            self.status.setText("○ Looking for the light…  (is it plugged in?)")
            self.status.setStyleSheet("color: #d9a35b;")
        fw = f"  ·  firmware {link.fw_version}" if link.fw_version else ""
        self.footer.setText(f"Black Portal 3D  ·  app {pg.APP_VERSION}{fw}")

        u = self.app_update
        if self.app_busy:
            atext, acan = "Downloading the new app…", False
        elif u:
            atext, acan = f"App update available: {pg.APP_VERSION} → {u['app']}", True
        elif self.app_check_error:
            atext, acan = f"App {pg.APP_VERSION}. Couldn't check for updates right now.", False
        else:
            atext, acan = f"App {pg.APP_VERSION} is up to date.", False
        self.app_label.setText(atext)
        self.app_button.setEnabled(acan and not self.flashing)
        self.app_button.setVisible(bool(u))

        bundled, _files = pg.bundled_firmware()
        if self.flashing:
            text, can = "Updating… keep the light plugged in until this finishes.", False
        elif not bundled:
            text, can = "This app build doesn't include firmware updates.", False
        elif not link.connected:
            text, can = f"Connect the light to check for updates (included: {bundled}).", False
        elif pg.update_available(link.fw_version):
            text, can = f"Update available: {link.fw_version} → {bundled}", True
        elif link.fw_version and pg.version_tuple(link.fw_version) >= pg.version_tuple(bundled):
            text, can = f"Up to date ({link.fw_version}).", False
        else:
            text, can = f"Light firmware unknown. You can install {bundled}.", True
        self.fw_label.setText(text)
        self.fw_button.setEnabled(can and not self.app_busy)
        self.fw_button.setVisible(bool(bundled))


# ---------------------------------------------------------------------------------- menu

class TrayMenu(QMenu):
    """Menu-bar (macOS) / tray (Windows) menu with the most used options."""

    def __init__(self, link: pg.DeviceLink, open_cb, quit_cb) -> None:
        super().__init__()
        self.link = link
        self.status = self.addAction("")
        self.status.setEnabled(False)
        self.addAction("Open Portal Gauge…", open_cb)
        self.update_action = self.addAction("Firmware update available…", open_cb)
        self.app_update_action = self.addAction("App update available…", open_cb)
        self.app_update_action.setVisible(False)
        self.addSeparator()
        self.left_actions = self._radio_menu("Left ring", pg.SOURCES, lambda i: link.set_left(i))
        self.right_actions = self._radio_menu("Right ring", pg.SOURCES, lambda i: link.set_right(i))
        self.bright_actions = self._radio_menu("Brightness", pg.BRIGHTNESS, lambda i: link.set_brightness(i))

        colours = self.addMenu("Colours")
        grp = QActionGroup(colours)
        self.grad_action = colours.addAction("Load gradient (green → red)", lambda: link.set_colour(None))
        self.grad_action.setCheckable(True)
        grp.addAction(self.grad_action)
        colours.addSeparator()
        self.colour_actions: dict[str, QAction] = {}
        for name, hx in pg.COLOURS:
            a = colours.addAction(self._swatch_icon(hx), name, lambda h=hx: link.set_colour(h))
            a.setCheckable(True)
            grp.addAction(a)
            self.colour_actions[hx] = a

        self.idle_actions = self._radio_menu("Idle animation", pg.IDLE_STYLES, lambda i: link.set_idle(i))
        self.addSeparator()
        self.night_action = self.addAction("Night mode", self._toggle_night)
        self.night_action.setCheckable(True)
        self.addSeparator()
        self.addAction("Quit Portal Gauge", quit_cb)
        self.aboutToShow.connect(self.refresh)

    @staticmethod
    def _swatch_icon(hx: str) -> QIcon:
        pm = QPixmap(14, 14)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#" + hx))
        p.setPen(QColor(90, 90, 90))
        p.drawEllipse(1, 1, 12, 12)
        p.end()
        return QIcon(pm)

    def _radio_menu(self, title: str, labels, setter) -> list[QAction]:
        menu = self.addMenu(title)
        grp = QActionGroup(menu)
        actions = []
        for i, label in enumerate(labels):
            a = menu.addAction(label, lambda i=i: setter(i))
            a.setCheckable(True)
            grp.addAction(a)
            actions.append(a)
        return actions

    def _toggle_night(self) -> None:
        st = self.link.settings
        self.link.set_night_mode(not st.night_mode)

    def refresh(self) -> None:
        link = self.link
        if link.connected:
            self.status.setText("Portal Gauge: connected")
        else:
            self.status.setText("Portal Gauge: looking for the light…")
        self.left_actions[link.left].setChecked(True)
        self.right_actions[link.right].setChecked(True)
        self.bright_actions[link.brightness].setChecked(True)
        self.idle_actions[link.idle].setChecked(True)
        if link.theme == 0:
            self.grad_action.setChecked(True)
        elif link.accent in self.colour_actions:
            self.colour_actions[link.accent].setChecked(True)
        else:                                    # custom colour picked in the window
            for a in self.colour_actions.values():
                a.setChecked(False)
        self.update_action.setVisible(link.connected and pg.update_available(link.fw_version))
        st = link.settings
        self.night_action.setChecked(st.night_mode)
        self.night_action.setText(f"Night mode ({st.night_start}–{st.night_end})")


# ---------------------------------------------------------------------------------- app

class Bridge(QObject):
    """Carries 'something changed' from the device thread to the UI thread."""
    changed = Signal()


class FlashSignals(QObject):
    progress = Signal(int)
    done = Signal(bool, str)


class AppUpdateSignals(QObject):
    checked = Signal(object, str)        # update dict or None, error text
    progress = Signal(int)
    ready = Signal(bool, str, object)    # ok, message, updater command


def _already_running() -> bool:
    """If another copy is running, ask it to show its window and return True."""
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def run_app(link: pg.DeviceLink, background: bool = False, selftest: bool = False) -> int:
    QApplication.setApplicationName("Portal Gauge")
    QApplication.setOrganizationName("Black Portal 3D")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    if not selftest and _already_running():
        return 0
    server = QLocalServer()
    if not selftest:
        QLocalServer.removeServer(INSTANCE_KEY)      # clean up after a crash
        server.listen(INSTANCE_KEY)

    def quit_app() -> None:
        link.stop()
        link.join(timeout=3)
        app.quit()

    window = SettingsWindow(link, quit_app)

    def show_window() -> None:
        window.refresh()
        window.show()
        window.raise_()
        window.activateWindow()

    menu = TrayMenu(link, show_window, quit_app)
    tray = QSystemTrayIcon()
    tray.setIcon(make_tray_icon(False, template=pg.IS_MAC))
    tray.setToolTip("Portal Gauge")
    tray.setContextMenu(menu)
    if not pg.IS_MAC:     # Windows: left-click opens the window, right-click shows the menu
        tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                               and show_window())
    tray.show()

    def on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn:
            conn.readyRead.connect(show_window)

    server.newConnection.connect(on_new_connection)

    bridge = Bridge()
    state = {"connected": None}

    def on_changed() -> None:
        if state["connected"] != link.connected:
            state["connected"] = link.connected
            tray.setIcon(make_tray_icon(link.connected, template=pg.IS_MAC))
        if window.isVisible():
            window.refresh()

    bridge.changed.connect(on_changed)
    link.on_change = bridge.changed.emit       # called from the device thread; Qt queues it

    timer = QTimer()
    timer.timeout.connect(lambda: window.isVisible() and window.preview.tick())
    timer.start(100)

    # look for a new app version shortly after start, then every 6 hours
    def on_app_checked(update, _err) -> None:
        menu.app_update_action.setVisible(bool(update))
        if update and not window.isVisible():
            tray.showMessage("Portal Gauge", f"Version {update['app']} is available. Open Portal Gauge to update.")

    window.app_signals.checked.connect(on_app_checked)
    update_timer = QTimer()
    update_timer.timeout.connect(window.check_app_update)
    update_timer.start(6 * 3600 * 1000)

    if selftest:
        # Build everything, exercise the UI and every component the packaged app needs,
        # then exit. Used by CI on the source AND on the finished .app / .exe (no light needed).
        link.last = (37.0, 61.0, None)
        link.gpu_ok = False
        show_window()
        menu.refresh()
        for _ in range(5):
            window.preview.tick()
            app.processEvents()
        png = sys.argv[-1] if len(sys.argv) > 2 and sys.argv[-1].endswith(".png") else None
        if png:
            window.grab().save(png)
        report, ok = pg.selftest_checks()
        report.insert(0, f"ui: window and menu built ({pg.APP_VERSION})")
        text = "\n".join(report) + ("\nselftest ok\n" if ok else "\nSELFTEST FAILED\n")
        print(text)
        if png:
            with open(png + ".txt", "w") as fh:
                fh.write(text)
        return 0 if ok else 1

    link.start()
    QTimer.singleShot(5000, window.check_app_update)
    if not background:
        show_window()
    return app.exec()
