import os
import tempfile

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from mousetune.players import media_session
from mousetune import settings
from mousetune.startup import is_startup_enabled, set_startup

CONTROLS = [
    ("Tap Mouse 4 / Mouse 5", "Back / Forward, as usual"),
    ("Hold Mouse 5", "Play / pause"),
    ("Hold Mouse 4", "Next track"),
    ("Hold the wheel", "Previous track"),
    ("Hold Mouse 5 + scroll", "Volume"),
    ("Hold Mouse 4 + scroll", "Jump back / forwards"),
    ("Mouse 4 + Mouse 5 together", "Switch music / video"),
]

STYLE = """
QWidget#settings { background: #16181d; }
QLabel { color: #e8e8ea; font-size: 13px; }
QLabel[role="heading"] { color: white; font-size: 14px; font-weight: bold; padding-top: 6px; }
QLabel[role="hint"] { color: #8b8f98; font-size: 12px; }
QLabel[role="key"] { color: #b9bcc4; }
QCheckBox { color: #e8e8ea; font-size: 13px; spacing: 10px; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px; border: 1px solid #4a4f5a; background: #23262d; }
QCheckBox::indicator:hover { border-color: #6b7280; }
QCheckBox::indicator:checked { background: #1db954; border-color: #1db954; image: url(CHECK_ICON); }
QSpinBox, QComboBox {
    background: #23262d; color: #e8e8ea; border: 1px solid #343842; border-radius: 6px;
    padding: 4px 8px; min-width: 150px; font-size: 13px;
}
QComboBox QAbstractItemView { background: #23262d; color: #e8e8ea; selection-background-color: #3b4150; }
QFrame[role="line"] { background: #2a2e36; max-height: 1px; border: none; }
QPushButton {
    background: #2d323c; color: white; border: none; border-radius: 6px; padding: 6px 18px; font-size: 13px;
}
QPushButton:hover { background: #3a404c; }
"""


LABEL_WIDTH = 190  # same label column in every section, so the boxes line up


class _AlignedForm:
    def __init__(self, form):
        self.form = form

    def addRow(self, text, field):
        label = QLabel(text)
        label.setFixedWidth(LABEL_WIDTH)
        self.form.addRow(label, field)


def _check_icon():
    # A white tick for checked boxes, drawn once into a temporary file
    path = os.path.join(tempfile.gettempdir(), "spotifymouse_check.png")
    if not os.path.exists(path):
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("white"), 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF([QPointF(8, 17), QPointF(13.5, 22.5), QPointF(24, 10)]))
        painter.end()
        pixmap.save(path)
    return path.replace("\\", "/")


class SettingsWindow(QWidget):
    def __init__(self, widget):
        super().__init__()
        self.widget = widget
        self.setObjectName("settings")
        self.setWindowTitle("MouseTune Settings")
        self.setStyleSheet(STYLE.replace("CHECK_ICON", _check_icon()))
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(8)

        # What each button does
        layout.addWidget(self.heading("Controls"))
        controls = QFormLayout()
        controls.setHorizontalSpacing(16)
        for key, action in CONTROLS:
            label = QLabel(key)
            label.setProperty("role", "key")
            label.setFixedWidth(LABEL_WIDTH)
            controls.addRow(label, QLabel(action))
        layout.addLayout(controls)
        layout.addWidget(self.line())

        layout.addWidget(self.heading("Mouse"))
        form = self.form(layout)
        self.volume_step = self.spin(1, 20, 1, " %", "volume_step")
        form.addRow("Volume change per scroll", self.volume_step)
        self.seek_step = self.spin(2, 60, 1, " s", "seek_step")
        form.addRow("Jump per scroll", self.seek_step)
        self.hold = self.spin(100, 1000, 50, " ms", "hold_ms")
        form.addRow("A hold is at least", self.hold)
        self.mode = QComboBox()
        self.mode.addItem("Music (Spotify, YouTube Music)", "music")
        self.mode.addItem("Video (YouTube, other players)", "video")
        self.mode.currentIndexChanged.connect(lambda: media_session.set_mode(self.mode.currentData()))
        form.addRow("Controlling", self.mode)
        layout.addWidget(self.check("Remember music/video choice after a restart", "remember_mode"))
        layout.addWidget(self.line())

        layout.addWidget(self.heading("Widget"))
        self.show_widget = QCheckBox("Show the now-playing widget")
        self.show_widget.toggled.connect(lambda on: widget.user_show() if on else widget.user_hide())
        layout.addWidget(self.show_widget)
        form = self.form(layout)
        self.corner = QComboBox()
        for value in settings.CHOICES["widget_corner"]:
            self.corner.addItem(value.replace("-", " ").capitalize(), value)
        self.corner.currentIndexChanged.connect(lambda: settings.set("widget_corner", self.corner.currentData()))
        form.addRow("Corner", self.corner)
        layout.addWidget(self.check("Show a progress bar", "show_progress"))
        layout.addWidget(self.check("Fade out when the cursor is over it", "fade_under_cursor"))
        layout.addWidget(self.line())

        layout.addWidget(self.heading("Games"))
        layout.addWidget(self.check("Show the widget over fullscreen games", "show_in_games"))
        layout.addWidget(self.hint("The widget never takes focus, so it can't minimise a game either way."))
        layout.addWidget(self.check("Beep when switching music/video during a game", "game_sounds"))
        layout.addWidget(self.line())

        layout.addWidget(self.heading("General"))
        self.startup = QCheckBox("Start with Windows")
        self.startup.toggled.connect(set_startup)
        layout.addWidget(self.startup)

        bottom = QHBoxLayout()
        saved = self.hint("Changes are saved right away.")
        saved.setWordWrap(False)
        bottom.addWidget(saved)
        bottom.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        layout.addSpacing(6)
        layout.addLayout(bottom)

        widget.mode_changed.connect(lambda mode: self.refresh())

    # Small builders
    def heading(self, text):
        label = QLabel(text)
        label.setProperty("role", "heading")
        return label

    def hint(self, text):
        label = QLabel(text)
        label.setProperty("role", "hint")
        label.setWordWrap(True)
        return label

    def line(self):
        frame = QFrame()
        frame.setProperty("role", "line")
        frame.setFrameShape(QFrame.Shape.HLine)
        return frame

    def form(self, layout):
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(form)
        return _AlignedForm(form)

    def spin(self, low, high, step, suffix, key):
        box = QSpinBox()
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setSuffix(suffix)
        box.valueChanged.connect(lambda value: settings.set(key, value))
        box.setProperty("setting", key)
        return box

    def check(self, text, key):
        box = QCheckBox(text)
        box.toggled.connect(lambda on: settings.set(key, on))
        box.setProperty("setting", key)
        return box

    def refresh(self):
        # Show the current values (they can change from the tray or the mouse)
        for box in self.findChildren(QSpinBox) + self.findChildren(QCheckBox):
            key = box.property("setting")
            if key:
                box.blockSignals(True)
                (box.setValue if isinstance(box, QSpinBox) else box.setChecked)(settings.get(key))
                box.blockSignals(False)
        for combo, value in ((self.mode, media_session.get_mode()), (self.corner, settings.get("widget_corner"))):
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(value))
            combo.blockSignals(False)
        for box, value in ((self.show_widget, not self.widget.user_hidden), (self.startup, is_startup_enabled())):
            box.blockSignals(True)
            box.setChecked(value)
            box.blockSignals(False)

    def open(self):
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()
