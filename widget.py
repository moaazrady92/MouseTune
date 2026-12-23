from PyQt6.QtWidgets import QWidget, QLabel, QHBoxLayout, QVBoxLayout, QApplication
from PyQt6.QtCore import Qt, QLocale, QTime, QTimer, QRectF, pyqtSignal
from PyQt6.QtGui import (
    QImage, QPixmap, QPainter, QPainterPath, QColor, QLinearGradient, QBrush, QCursor, QFontMetrics
)
import io
import requests
import psutil

import queue
import threading
import time
import winsound

from PIL import Image

import settings
from fullscreen import game_in_foreground
from now_playing import get_current_song
from spotify_api import get_album_art_url
from media_session import get_thumbnail

DEFAULT_COLOR = QColor(20, 20, 20)

PANEL_RADIUS = 12
COVER_SIZE = 90
COVER_RADIUS = 8
EDGE_MARGIN = 12  # gap between the widget and the screen edges
WIDTH = 380  # the height follows the contents
MAX_TITLE = 200  # characters; two lines hold far fewer

def get_battery():
    try:
        battery = psutil.sensors_battery()
    except Exception:
        return ""
    if battery:
        percent = int(battery.percent)
        charging = battery.power_plugged
        icon = "⚡" if charging else "🔋"
        return f"{icon} {percent}%"
    return ""


def get_time():
    # 12 or 24 hours, as set in Windows
    return QLocale.system().toString(QTime.currentTime(), QLocale.FormatType.ShortFormat)


def decode_cover(data):
    # (QImage, average color), or (None, DEFAULT_COLOR) if it isn't a picture.
    # Pillow lets the other threads run meanwhile, Qt doesn't: a big cover
    # would hold up the mouse.
    try:
        picture = Image.open(io.BytesIO(data))
        side = COVER_SIZE * 4  # enough for a 400% display
        picture.draft("RGB", (side, side))  # JPEGs can be read smaller right away
        picture = picture.convert("RGB")
        picture.thumbnail((side * 2, side * 2))
        color = QColor(*picture.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)))
        image = QImage(picture.tobytes(), picture.width, picture.height, picture.width * 3, QImage.Format.Format_RGB888)
        return image.copy(), color  # a copy that owns its pixels
    except Exception:
        return None, DEFAULT_COLOR


def fetch_art(title, artist, source):
    # (the cover as a QImage, None if there isn't one; its dominant color).
    # Slow: not for the GUI thread.
    data = b""

    # Prefer the cover the player itself reports (works for browsers too)
    try:
        data = get_thumbnail(source)
    except Exception as e:
        print("Thumbnail error:", repr(e))

    try:
        if not data and artist:
            url = get_album_art_url(title, artist)
            if url:
                data = requests.get(url, timeout=5).content
    except Exception as e:
        print("Art fetch error:", repr(e))

    return decode_cover(data) if data else (None, DEFAULT_COLOR)


def format_time(seconds):
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


class ProgressBar(QWidget):
    # A thin bar with the time played on the left and the time left on the right

    def __init__(self):
        super().__init__()
        self.setFixedHeight(16)
        self.position = 0.0
        self.duration = 0.0
        self.anchor = time.monotonic()  # when position was measured

    def set_timeline(self, position, duration, measured_at):
        self.position, self.duration, self.anchor = position, duration, measured_at
        self.update()

    def current(self):
        # Keep counting between updates (it's only shown while playing)
        return min(self.duration, self.position + time.monotonic() - self.anchor)

    def paintEvent(self, event):
        if self.duration <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = QFontMetrics(font)

        position = self.current()
        left = format_time(position)
        right = "−" + format_time(self.duration - position)
        # Size the text boxes for the longest times so the bar doesn't jump
        widest = "−" + format_time(self.duration).replace("1", "0").replace("2", "0")
        text_width = metrics.horizontalAdvance(widest) + 2
        height = self.height()

        painter.setPen(QColor(255, 255, 255, 170))
        painter.drawText(0, 0, text_width, height, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, left)
        painter.drawText(self.width() - text_width, 0, text_width, height,
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right)

        bar_left = text_width + 8
        bar_width = self.width() - 2 * (text_width + 8)
        bar = QRectF(bar_left, height / 2 - 1.5, bar_width, 3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 50))
        painter.drawRoundedRect(bar, 1.5, 1.5)
        filled = QRectF(bar.left(), bar.top(), bar.width() * position / self.duration, bar.height())
        painter.setBrush(QColor(255, 255, 255, 220))
        painter.drawRoundedRect(filled, 1.5, 1.5)


class SpotifyWidget(QWidget):
    # Emitted from the mouse controller's thread; Qt delivers it on the GUI thread
    volume_changed = pyqtSignal(int)
    mode_changed = pyqtSignal(str)
    seek_changed = pyqtSignal(float, float)  # position, duration (seconds)
    settings_changed = pyqtSignal(str)
    # From the worker threads
    song_ready = pyqtSignal(object)  # what's playing (a dict), or None
    art_ready = pyqtSignal(str, object, object)  # song key, image, color

    def __init__(self):
        super().__init__()

        self.volume_shown_until = 0
        self.volume_changed.connect(self.show_volume)
        self.mode_changed.connect(self.show_mode)
        self.seek_changed.connect(self.show_seek)

        # Never take focus when it appears: in a fullscreen game that
        # would push the game to the background, just like Alt+Tab.
        # Clicks go straight through to whatever is underneath; the
        # widget only shows information.
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.setFixedWidth(WIDTH)

        self.bg_color = QColor(DEFAULT_COLOR)
        self.target_color = QColor(DEFAULT_COLOR)

        self.pulse_value = 0
        self.pulse_direction = 1

        # Top Bar
        self.time_label = QLabel(get_time())
        self.time_label.setStyleSheet(
            "color: white; font-size: 15px; font-weight: bold; background: transparent;"
        )

        self.battery_label = QLabel(get_battery())
        self.battery_label.setStyleSheet(
            "color: white; font-size: 13px; background: transparent;"
        )

        top_layout = QHBoxLayout()
        top_layout.addWidget(self.time_label)
        top_layout.addStretch()
        top_layout.addWidget(self.battery_label)
        top_layout.setContentsMargins(0, 0, 0, 0)

        # Song Row
        self.cover_label = QLabel()
        self.cover_label.setFixedSize(COVER_SIZE, COVER_SIZE)
        self.cover_label.setStyleSheet("background: transparent;")
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.song_label = QLabel("No song playing")
        self.song_label.setStyleSheet(
            "color: white; font-size: 15px; font-weight: bold; background: transparent;"
        )
        self.song_label.setWordWrap(True)
        self.song_label.setTextFormat(Qt.TextFormat.PlainText)  # titles can contain <...>

        self.artist_label = QLabel("—")
        self.artist_label.setStyleSheet(
            "color: #dddddd; font-size: 13px; background: transparent;"
        )
        self.artist_label.setTextFormat(Qt.TextFormat.PlainText)

        # Title and artist sit together, centred next to the cover
        info_layout = QVBoxLayout()
        info_layout.addStretch()
        info_layout.addWidget(self.song_label)
        info_layout.addWidget(self.artist_label)
        info_layout.addStretch()
        info_layout.setSpacing(2)

        song_layout = QHBoxLayout()
        song_layout.addWidget(self.cover_label)
        song_layout.addLayout(info_layout, 1)
        song_layout.setContentsMargins(0, 0, 0, 0)
        song_layout.setSpacing(12)

        self.progress = ProgressBar()
        self.progress.hide()

        # Main Layout
        main_layout = QVBoxLayout()
        main_layout.addLayout(top_layout)
        main_layout.addLayout(song_layout)
        main_layout.addWidget(self.progress)
        main_layout.setContentsMargins(14, 10, 14, 12)
        main_layout.setSpacing(6)

        self.setLayout(main_layout)

        # In a corner (bottom-right unless changed in Settings), a little in
        # from the edges, and back there if the screen or taskbar changes
        self.fit()
        app = QApplication.instance()
        app.primaryScreenChanged.connect(self.follow_screen)
        self.follow_screen(app.primaryScreen())

        # Settings can change from the Settings window at any time
        self.settings_changed.connect(self.apply_setting)
        settings.on_change(lambda key, value: self.settings_changed.emit(key))

        # Fade nearly out while the cursor is over it, to see what's beneath
        self.hover_timer = QTimer()
        self.hover_timer.timeout.connect(self.fade_under_cursor)

        self.current_song = None

        self.user_hidden = False

        # Clock Timer
        self.clock_timer = QTimer()
        self.clock_timer.timeout.connect(self.update_clock)
        self.clock_timer.start(1000)

        # What's playing and its cover are looked up on two threads that
        # stay around, so a slow player or download never freezes anything
        self.song_ready.connect(self.on_song_ready)
        self.art_ready.connect(self.set_album_art)
        self.art_wanted = queue.Queue()
        self.stopping = threading.Event()
        for worker in (self.watch_song, self.fetch_covers):
            threading.Thread(target=worker, daemon=True).start()
        QApplication.instance().aboutToQuit.connect(self.stopping.set)

        # Background Animation Timer (only runs while the widget is visible)
        self.bg_timer = QTimer()
        self.bg_timer.timeout.connect(self.animate_background)

    def watch_song(self):
        while not self.stopping.is_set():
            info = get_current_song()
            if self.stopping.is_set():
                return
            self.song_ready.emit(info)
            self.stopping.wait(1)

    def fetch_covers(self):
        while True:
            wanted = self.art_wanted.get()
            while not self.art_wanted.empty():
                wanted = self.art_wanted.get()  # skipped past already
            song_key, title, artist, source = wanted
            data, color = fetch_art(title, artist, source)
            if self.stopping.is_set():
                return
            self.art_ready.emit(song_key, data, color)

    def follow_screen(self, screen):
        if screen:
            screen.availableGeometryChanged.connect(lambda _: self.place())
            self.place()

    def place(self):
        screen = QApplication.primaryScreen()
        if not screen:
            return  # no monitor right now (docking, remote desktop)
        area = screen.availableGeometry()
        corner = settings.get("widget_corner")
        x = area.left() + EDGE_MARGIN if corner.endswith("left") else area.right() + 1 - self.width() - EDGE_MARGIN
        y = area.top() + EDGE_MARGIN if corner.startswith("top") else area.bottom() + 1 - self.height() - EDGE_MARGIN
        self.move(x, y)

    def fit(self):
        # As tall as the contents need (a two-line title or the progress
        # bar add height), then back into the corner
        layout = self.layout()
        layout.activate()
        height = layout.totalHeightForWidth(WIDTH) if layout.hasHeightForWidth() else layout.sizeHint().height()
        height = max(height, layout.totalMinimumSize().height())
        if self.height() != height or self.width() != WIDTH:
            self.setFixedSize(WIDTH, height)
        self.place()

    def set_progress_visible(self, visible):
        if visible == self.progress.isVisible():
            return
        self.progress.setVisible(visible)
        self.fit()

    def apply_setting(self, key):
        if key == "widget_corner":
            self.place()
        elif key == "show_progress" and not settings.get("show_progress"):
            self.set_progress_visible(False)
        elif key == "show_in_games" and self.current_song and not self.user_hidden:
            self.show()

    def hidden_for_game(self):
        return not settings.get("show_in_games") and game_in_foreground()

    def fade_under_cursor(self):
        under_cursor = settings.get("fade_under_cursor") and self.frameGeometry().contains(QCursor.pos())
        target = 0.12 if under_cursor else 1.0
        opacity = self.windowOpacity()
        if abs(opacity - target) > 0.01:
            self.setWindowOpacity(opacity + (target - opacity) * 0.35)

    def showEvent(self, event):
        self.bg_timer.start(66)
        self.hover_timer.start(50)
        super().showEvent(event)

    def hideEvent(self, event):
        self.bg_timer.stop()
        self.hover_timer.stop()
        self.setWindowOpacity(1.0)
        super().hideEvent(event)

    def info_width(self):
        # Room for the title and artist: the panel minus its margins and the cover
        margins = self.layout().contentsMargins()
        return self.width() - margins.left() - margins.right() - COVER_SIZE - 12

    def set_title(self, text):
        # At most two lines; longer titles end in "…"
        text = " ".join(text[:MAX_TITLE].split())
        metrics = QFontMetrics(self.song_label.font())
        width = self.info_width()
        limit = metrics.lineSpacing() * 2 + 1

        def fits(candidate):
            box = metrics.boundingRect(0, 0, width, 1000, Qt.TextFlag.TextWordWrap, candidate)
            return box.height() <= limit

        if not fits(text):
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                if fits(text[:middle].rstrip() + "…"):
                    low = middle
                else:
                    high = middle - 1
            text = text[:low].rstrip() + "…"
        self.song_label.setText(text)
        self.fit()  # a two-line title makes it taller

    def set_artist(self, text):
        text = " ".join(text[:MAX_TITLE].split())
        metrics = QFontMetrics(self.artist_label.font())
        width = self.info_width()
        self.artist_label.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, width))

    def set_cover(self, image):
        # The cover with rounded corners, like the panel; a note when there's none
        ratio = self.devicePixelRatioF()
        size = int(COVER_SIZE * ratio)
        result = QPixmap(size, size)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(0, 0, size, size, COVER_RADIUS * ratio, COVER_RADIUS * ratio)
        painter.setClipPath(path)

        if image is not None:
            source = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                  Qt.TransformationMode.SmoothTransformation)
            painter.drawImage((size - source.width()) // 2, (size - source.height()) // 2, source)
        else:
            painter.fillRect(0, 0, size, size, QColor(255, 255, 255, 22))
            painter.setPen(QColor(255, 255, 255, 120))
            font = painter.font()
            font.setPixelSize(int(size * 0.4))
            painter.setFont(font)
            painter.drawText(0, 0, size, size, Qt.AlignmentFlag.AlignCenter, "♪")
        painter.end()

        result.setDevicePixelRatio(ratio)
        self.cover_label.setPixmap(result)

    def user_show(self):
        self.user_hidden = False
        if self.current_song:
            self.show()

    def user_hide(self):
        self.user_hidden = True
        self.hide()

    def animate_background(self):
        def towards(value, target):
            # A tenth of the way there, at least 1 so it does arrive
            step = (target - value) / 10
            return target if abs(step) < 0.1 else value + (max(1, round(step)) if step > 0 else min(-1, round(step)))

        now, goal = self.bg_color, self.target_color
        self.bg_color = QColor(
            towards(now.red(), goal.red()), towards(now.green(), goal.green()), towards(now.blue(), goal.blue())
        )

        self.pulse_value += 2 * self.pulse_direction

        if self.pulse_value >= 40:
            self.pulse_direction = -1
        elif self.pulse_value <= 0:
            self.pulse_direction = 1

        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        base = QColor(
            min(self.bg_color.red() // 3, 80),
            min(self.bg_color.green() // 3, 80),
            min(self.bg_color.blue() // 3, 80),
            200
        )

        glow = QColor(
            min(self.bg_color.red() + self.pulse_value, 255),
            min(self.bg_color.green() + self.pulse_value, 255),
            min(self.bg_color.blue() + self.pulse_value, 255),
            180
        )

        gradient = QLinearGradient(
            0, 0,
            self.width(),
            self.height()
        )

        gradient.setColorAt(0, base)
        gradient.setColorAt(1, glow)

        painter.setBrush(QBrush(gradient))
        # A faint edge so the panel reads as one shape on dark backgrounds
        painter.setPen(QColor(255, 255, 255, 28))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), PANEL_RADIUS, PANEL_RADIUS)

    def update_clock(self):
        # Leave a volume readout up for a moment before going back to the time
        if time.monotonic() >= self.volume_shown_until:
            self.time_label.setText(get_time())
        self.battery_label.setText(get_battery())

    def show_volume(self, level):
        self.volume_shown_until = time.monotonic() + 1.5
        self.time_label.setText(f"🔊 {level}%")

    def show_seek(self, position, duration):
        self.volume_shown_until = time.monotonic() + 1.5
        self.time_label.setText(f"⏩ {format_time(position)} / {format_time(duration)}")
        if settings.get("show_progress"):
            self.progress.set_timeline(position, duration, time.monotonic())
            self.set_progress_visible(True)

    def show_mode(self, mode):
        # Say what the mouse now controls; pop the widget up briefly if
        # it's hidden only because nothing is playing
        self.volume_shown_until = time.monotonic() + 2.5
        self.time_label.setText("🎵 Controlling music" if mode == "music" else "🎬 Controlling video")

        if self.hidden_for_game():
            # Nothing may appear over a fullscreen game; say it with a
            # sound instead: two rising tones for music, one low for video
            if settings.get("game_sounds"):
                tones = [(880, 90), (1320, 90)] if mode == "music" else [(440, 160)]
                threading.Thread(target=lambda: [winsound.Beep(f, d) for f, d in tones], daemon=True).start()
            return

        if not self.isVisible() and not self.user_hidden:
            self.show()
            QTimer.singleShot(2500, self._hide_if_idle)

    def _hide_if_idle(self):
        if not self.current_song:
            self.hide()



    def on_song_ready(self, info):
        if not info:
            self.hide()
            self.current_song = None
            return

        if self.hidden_for_game():
            # Stay out of the way of fullscreen games
            if self.isVisible():
                self.hide()
        elif not self.user_hidden and not self.isVisible():
            self.show()

        duration = info.get("duration", 0)
        self.set_progress_visible(bool(duration) and settings.get("show_progress"))
        if duration:
            self.progress.set_timeline(info["position"], duration, info["time"])

        song_key = f"{info['source']}_{info['title']}_{info['artist']}"

        if song_key != self.current_song:
            self.current_song = song_key

            self.set_title(info["title"])
            self.set_artist(info["artist"] or "—")
            self.set_cover(None)  # until this song's cover arrives

            self.art_wanted.put((song_key, info["title"], info["artist"], info["source"]))

    def set_album_art(self, song_key, image, color):
        # The song changed while this art was downloading
        if song_key != self.current_song:
            return

        self.set_cover(image)

        self.target_color = color