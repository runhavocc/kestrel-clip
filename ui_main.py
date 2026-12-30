"""KestrelClip window: replay controls, tray, global hotkey, gallery, trimmer."""
import ctypes, sys, threading
from ctypes import wintypes

from PyQt6.QtCore import QMimeData, QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import *

import recorder as rec
import settings
import theme_manager


class Hotkey(QThread):
    pressed = pyqtSignal()
    failed = pyqtSignal()

    def __init__(self, text):
        super().__init__()
        *mods, key = text.upper().replace(" ", "").split("+")
        self.mods = sum({"ALT": 1, "CTRL": 2, "SHIFT": 4, "WIN": 8}[m] for m in mods) | 0x4000
        self.vk = 0x6F + int(key[1:]) if key[0] == "F" and key[1:] else ord(key)
        self.tid = 0

    def run(self):
        u = ctypes.windll.user32
        msg = wintypes.MSG()
        u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # create the queue
        self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
        if not u.RegisterHotKey(None, 1, self.mods, self.vk):
            return self.failed.emit()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x312:
                self.pressed.emit()
        u.UnregisterHotKey(None, 1)

    def stop(self):
        while self.isRunning():
            ctypes.windll.user32.PostThreadMessageW(self.tid, 0x12, 0, 0)
            self.wait(50)


class Viewer(QDialog):
    def __init__(self, win, clip):
        super().__init__(win)
        self.win, self.clip = win, clip
        self.setWindowTitle(clip.name)
        self.resize(900, 640)
        box = QVBoxLayout(self)
        video = QVideoWidget()
        box.addWidget(video, 1)
        self.player, audio = QMediaPlayer(self), QAudioOutput(self)
        self.player.setAudioOutput(audio)
        self.player.setVideoOutput(video)
        self.length = int(rec.info(clip)[0] * 1000)
        self.sliders, self.labels = [], []
        for name, value in (("Start", 0), ("End", self.length)):
            row = QHBoxLayout()
            s = QSlider(Qt.Orientation.Horizontal, maximum=self.length, value=value)
            label = QLabel()
            s.valueChanged.connect(self.moved)
            for w in (QLabel(name), s, label):
                row.addWidget(w, 1 if w is s else 0)
            box.addLayout(row)
            self.sliders.append(s)
            self.labels.append(label)
        row = QHBoxLayout()
        self.size = QComboBox()
        for text, mb in (("10 MB (Free)", 10), ("50 MB (Nitro Basic)", 50), ("100 MB", 100)):
            self.size.addItem(text, mb)
        for text, action in (("Play / Pause", self.toggle), ("Save Trim", self.save_trim), (None, self.size),
                             ("Compress for Discord", self.squeeze), ("Copy File to Clipboard", self.copy)):
            if text:
                button = QPushButton(text)
                button.clicked.connect(lambda _=False, a=action: a())
                row.addWidget(button)
            else:
                row.addWidget(action)
        box.addLayout(row)
        self.player.positionChanged.connect(lambda p: p >= self.sliders[1].value() and self.player.pause())
        self.player.setSource(QUrl.fromLocalFile(str(clip)))
        self.moved()
        self.player.play()

    def moved(self):
        if len(self.labels) < 2:
            return
        for s, label in zip(self.sliders, self.labels):
            label.setText(f"{s.value() / 1000:.1f}s")
        if self.sender() in self.sliders:
            self.player.setPosition(self.sender().value())

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            return self.player.pause()
        a, b = (s.value() for s in self.sliders)
        if not a <= self.player.position() < b - 100:
            self.player.setPosition(a)
        self.player.play()

    def save_trim(self):
        a, b = (s.value() / 1000 for s in self.sliders)
        if b - a >= 0.5:
            self.win.job("Trimming", rec.trim, self.clip, a, b)

    def squeeze(self):
        self.win.job("Compressing", rec.compress, self.clip, self.size.currentData())

    def copy(self, path=None):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path or self.clip))])
        QApplication.clipboard().setMimeData(data)
        self.win.statusBar().showMessage("Copied. Press Ctrl+V in Discord.", 5000)


class Window(QMainWindow):
    done = pyqtSignal(str, object)

    def __init__(self):
        super().__init__()
        self.rec, self.key, self.quitting = rec.Recorder(), None, False
        cfg = settings.load()
        self.rec.volume = {k: cfg[f"{k}_volume"] / 100 for k in ("system", "mic")}
        self.valid_hotkey = cfg["hotkey"]
        self.icon = QIcon(str(rec.ROOT / "icon.ico"))
        self.setWindowTitle("KestrelClip")
        self.setWindowIcon(self.icon)
        self.resize(1150, 740)
        body = QWidget()
        self.setCentralWidget(body)
        outer = QHBoxLayout(body)
        side = QFrame(objectName="sidebar")
        side.setFixedWidth(250)
        nav = QVBoxLayout(side)
        nav.addWidget(QLabel("◆  KestrelClip", objectName="logo"))
        self.status = QLabel("IDLE", objectName="pill", wordWrap=True)
        self.toggle = QPushButton("Start Replay Buffer", objectName="primary")
        self.toggle.clicked.connect(self.switch)
        save = QPushButton("Save Clip Now")
        save.clicked.connect(self.save)
        self.preset, self.length, self.codec = QComboBox(), QComboBox(), QComboBox()
        self.preset.addItems(rec.PRESETS)
        self.preset.setCurrentText("1080p 60 FPS - 25 Mbps")
        self.preset.setCurrentText(cfg["preset"])
        for s in (15, 30, 45, 60):
            self.length.addItem(f"Last {s} seconds", s)
        self.length.setCurrentIndex({15: 0, 30: 1, 45: 2, 60: 3}.get(cfg["seconds"], 1))
        self.codec.addItems(["h264_nvenc", "hevc_nvenc"])
        self.codec.setCurrentText(cfg["codec"])
        self.hotkey = QLineEdit(cfg["hotkey"])
        self.hotkey.editingFinished.connect(self.bind)
        for w in (self.status, self.toggle, save, self.preset, self.length, self.codec,
                  QLabel("Save hotkey"), self.hotkey):
            nav.addWidget(w)
        devices = rec.audio_devices()
        self.devices, self.sliders = {}, {}
        for kind, text in (("system", "Game audio"), ("mic", "Microphone (0 = off)")):
            box = QComboBox()
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.addItem("Windows default", "")
            for name, ident in devices[kind]:
                box.addItem(name, ident)
            saved = cfg[f"{kind}_device"]
            if saved and box.findData(saved) < 0:
                box.addItem("Saved device (not connected)", saved)
            box.setCurrentIndex(max(box.findData(saved), 0))
            box.view().setMinimumWidth(340)
            self.devices[kind] = box
            s = QSlider(Qt.Orientation.Horizontal, maximum=150, value=int(self.rec.volume[kind] * 100))
            s.valueChanged.connect(lambda v, k=kind: self.rec.volume.__setitem__(k, v / 100))
            self.sliders[kind] = s
            for w in (QLabel(text), box, s):
                nav.addWidget(w)
        self.autostart = QCheckBox("Start buffer on launch", checked=cfg["autostart"])
        nav.addWidget(self.autostart)
        nav.addStretch()
        outer.addWidget(side)
        self.gallery = QListWidget(viewMode=QListWidget.ViewMode.IconMode, iconSize=QSize(256, 144),
                                   resizeMode=QListWidget.ResizeMode.Adjust, spacing=10,
                                   movement=QListWidget.Movement.Static)
        self.gallery.itemClicked.connect(self.view)
        outer.addWidget(self.gallery, 1)

        self.tray = QSystemTrayIcon(self.icon, self)
        menu = QMenu(self)
        for text, action in (("Show", self.showNormal), ("Start / Stop Buffer", self.switch),
                             ("Save Clip", self.save), ("Quit", self.quit)):
            menu.addAction(text).triggered.connect(lambda _=False, a=action: a())
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("KestrelClip")
        self.tray.activated.connect(lambda why: why == QSystemTrayIcon.ActivationReason.Trigger and self.showNormal())
        self.tray.show()
        self.done.connect(self.finished)
        self.watch = QTimer(self, interval=1000)
        self.watch.timeout.connect(self.health)
        self.watch.start()
        self.bind()
        self.refresh()
        self.saver = QTimer(self, singleShot=True, interval=400)
        self.saver.timeout.connect(self.persist)
        changed = lambda *_: self.saver.start()
        for box in (self.preset, self.length, self.codec, *self.devices.values()):
            box.currentIndexChanged.connect(changed)
        for s in self.sliders.values():
            s.valueChanged.connect(changed)
        self.autostart.toggled.connect(changed)
        self.hotkey.editingFinished.connect(changed)
        if cfg["autostart"]:
            QTimer.singleShot(0, self.switch)
        self.theme = theme_manager.Theme(self, rec.ROOT)

    def persist(self):
        data = {"hotkey": self.valid_hotkey, "seconds": self.length.currentData(),
                "preset": self.preset.currentText(), "codec": self.codec.currentText(),
                "autostart": self.autostart.isChecked(),
                **{f"{k}_device": b.currentData() for k, b in self.devices.items()},
                **{f"{k}_volume": s.value() for k, s in self.sliders.items()}}
        try:
            settings.save(data)
        except OSError as e:
            self.statusBar().showMessage(f"Could not save settings: {e}")

    def bind(self):
        if self.key:
            self.key.stop()
            self.key = None
        try:
            self.key = Hotkey(self.hotkey.text())
        except (KeyError, ValueError, TypeError, IndexError):
            return self.statusBar().showMessage("Use a form like Alt+F10 or Ctrl+Shift+K")
        self.valid_hotkey = self.hotkey.text()
        self.key.pressed.connect(self.save)
        self.key.failed.connect(lambda: self.statusBar().showMessage("Hotkey is taken by another app. Pick another."))
        self.key.start()

    def switch(self):
        try:
            if self.rec.running:
                self.rec.stop()
            else:
                self.rec.audio_error = ""
                self.rec.device = {k: b.currentData() for k, b in self.devices.items()}
                self.rec.start(self.preset.currentText(), self.length.currentData(), self.codec.currentText())
        except Exception as e:
            QMessageBox.critical(self, "KestrelClip", str(e))
        on = self.rec.running
        for w in (self.preset, self.length, self.codec, *self.devices.values()):
            w.setEnabled(not on)
        self.toggle.setText("Stop Replay Buffer" if on else "Start Replay Buffer")
        self.status.setText(f"● BUFFERING • {self.rec.seconds}s • NVENC • {self.rec.method}\n{self.hotkey.text()}"
                            if on else "IDLE")

    def health(self):
        if self.rec.proc and not self.rec.running:
            error = self.rec.log()
            self.switch_off()
            QMessageBox.critical(self, "Capture stopped", error)
        elif self.rec.audio_error:
            self.statusBar().showMessage(self.rec.audio_error)

    def switch_off(self):
        self.rec.stop()
        for w in (self.preset, self.length, self.codec, *self.devices.values()):
            w.setEnabled(True)
        self.toggle.setText("Start Replay Buffer")
        self.status.setText("IDLE")

    def job(self, label, fn, *args):
        self.statusBar().showMessage(label + "...")

        def work():
            try:
                self.done.emit(label, fn(*args))
            except Exception as e:
                self.done.emit(label, e)
        threading.Thread(target=work, daemon=True).start()

    def save(self):
        if not self.rec.running:
            return self.statusBar().showMessage("Start the replay buffer first", 4000)
        self.job("Saving clip", self.rec.save, rec.window_title())

    def finished(self, label, result):
        if isinstance(result, Exception):
            self.statusBar().showMessage(f"{label} failed")
            return QMessageBox.warning(self, label, str(result))
        self.statusBar().showMessage(f"Done: {result.name}", 8000)
        QApplication.beep()
        self.tray.showMessage("KestrelClip", f"Saved {result.name}", self.icon, 3000)
        self.refresh()

    def refresh(self):
        self.gallery.clear()
        rec.CLIPS.mkdir(exist_ok=True)
        for clip in sorted(rec.CLIPS.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
            secs, res, fps = rec.info(clip)
            game = clip.stem.rsplit("_", 2)[0]
            item = QListWidgetItem(QIcon(str(rec.thumbnail(clip))),
                                   f"{game[:30]}\n{secs:.0f}s • {res} @ {fps} • {clip.stat().st_size / 1e6:.1f} MB")
            item.setData(Qt.ItemDataRole.UserRole, clip)
            item.setToolTip(clip.name)
            self.gallery.addItem(item)

    def view(self, item):
        viewer = Viewer(self, item.data(Qt.ItemDataRole.UserRole))
        viewer.exec()
        viewer.player.stop()

    def changeEvent(self, event):
        super().changeEvent(event)
        if self.isMinimized():
            QTimer.singleShot(0, self.hide)

    def quit(self):
        self.quitting = True
        self.close()

    def closeEvent(self, event):
        if not self.quitting and self.rec.running:  # keep buffering in the tray
            event.ignore()
            return self.hide()
        self.persist()
        self.rec.stop()
        if self.key:
            self.key.stop()
        self.tray.hide()
        QApplication.quit()


def main():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KestrelClip")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet((rec.ROOT / "styles.qss").read_text("utf-8"))
    window = Window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
