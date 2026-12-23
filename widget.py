from PyQt6.QtWidgets import QWidget, QLabel, QHBoxLayout, QVBoxLayout, QApplication
from PyQt6.QtCore import Qt, QTimer, QThread, QRectF, pyqtSignal
from PyQt6.QtGui import (
    QPixmap, QPainter, QPainterPath, QColor, QLinearGradient, QBrush, QCursor, QFontMetrics
)
import requests
import psutil
import datetime
import threading
import time
import winsound

from fullscreen import game_in_foreground
from now_playing import get_current_song
from spotify_api import get_album_art_url
from media_session import get_thumbnail

DEFAULT_COLOR = QColor(20, 20, 20)

PANEL_RADIUS = 12
COVER_SIZE = 90
COVER_RADIUS = 8
EDGE_MARGIN = 12  # gap between the widget and the screen edges

def get_battery():
    battery = psutil.sensors_battery()
    if battery:
        percent = int(battery.percent)
        charging = battery.power_plugged
        icon = "⚡" if charging else "🔋"
        return f"{icon} {percent}%"
    return ""


def get_time():
    return datetime.datetime.now().strftime("%I:%M %p").lstrip("0")


def extract_dominant_color(image_data):
    try:
        from PIL import Image
        import io

        img = Image.open(io.BytesIO(image_data))
        img = img.convert("RGB")
        img = img.resize((50, 50))

        pixels = list(img.getdata())

        r = sum(p[0] for p in pixels) // len(pixels)
        g = sum(p[1] for p in pixels) // len(pixels)
        b = sum(p[2] for p in pixels) // len(pixels)

        return QColor(r, g, b)

    except Exception:
        return QColor(30, 30, 30)


class SongFetcher(QThread):
    song_ready = pyqtSignal(dict)

    def run(self):
        info = get_current_song()

        if info:
            self.song_ready.emit(info)
        else:
            self.song_ready.emit({})


class ArtFetcher(QThread):
    # song key, image bytes (empty if none found), dominant color
    art_ready = pyqtSignal(str, bytes, object)

    def __init__(self, song_key, title, artist, source):
        super().__init__()
        self.song_key = song_key
        self.title = title
        self.artist = artist
        self.source = source

    def run(self):
        data = b""

        # Prefer the cover the player itself reports (works for browsers too)
        try:
            data = get_thumbnail(self.source)
        except Exception as e:
            print("Thumbnail error:", e)

        try:
            url = None
            if not data and self.artist:
                url = get_album_art_url(self.title, self.artist)

            if url:
                data = requests.get(url, timeout=5).content

        except Exception as e:
            print("Art fetch error:", e)

        # Decoding the image is slow, so do it here instead of the GUI thread
        color = extract_dominant_color(data) if data else DEFAULT_COLOR
        self.art_ready.emit(self.song_key, data, color)


class SpotifyWidget(QWidget):
    # Emitted from the mouse controller's thread; Qt delivers it on the GUI thread
    volume_changed = pyqtSignal(int)
    mode_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()

        self.volume_shown_until = 0
        self.volume_changed.connect(self.show_volume)
        self.mode_changed.connect(self.show_mode)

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

        self.setFixedSize(380, 135)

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

        self.artist_label = QLabel("—")
        self.artist_label.setStyleSheet(
            "color: #dddddd; font-size: 13px; background: transparent;"
        )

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

        # Main Layout
        main_layout = QVBoxLayout()
        main_layout.addLayout(top_layout)
        main_layout.addLayout(song_layout)
        main_layout.setContentsMargins(14, 10, 14, 12)
        main_layout.setSpacing(6)

        self.setLayout(main_layout)

        # Bottom-right corner, a little in from the edges, and back there if
        # the screen or taskbar changes
        self.place()
        QApplication.primaryScreen().availableGeometryChanged.connect(lambda _: self.place())

        # Fade nearly out while the cursor is over it, to see what's beneath
        self.hover_timer = QTimer()
        self.hover_timer.timeout.connect(self.fade_under_cursor)

        self.current_song = None
        self.song_fetcher = None
        # Running art fetchers are kept referenced until they finish;
        # stale results are ignored rather than killing the thread
        self.art_fetchers = set()
        self.current_art_data = None
        self.user_hidden = False

        # Clock Timer
        self.clock_timer = QTimer()
        self.clock_timer.timeout.connect(self.update_clock)
        self.clock_timer.start(1000)

        # Song Timer
        self.song_timer = QTimer()
        self.song_timer.timeout.connect(self.fetch_song)
        self.song_timer.start(1000)

        # Background Animation Timer (only runs while the widget is visible)
        self.bg_timer = QTimer()
        self.bg_timer.timeout.connect(self.animate_background)

    def place(self):
        area = QApplication.primaryScreen().availableGeometry()
        self.move(
            area.right() + 1 - self.width() - EDGE_MARGIN,
            area.bottom() + 1 - self.height() - EDGE_MARGIN
        )

    def fade_under_cursor(self):
        target = 0.12 if self.frameGeometry().contains(QCursor.pos()) else 1.0
        opacity = self.windowOpacity()
        if abs(opacity - target) > 0.01:
            self.setWindowOpacity(opacity + (target - opacity) * 0.35)

    def showEvent(self, event):
        self.bg_timer.start(33)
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

    def set_artist(self, text):
        metrics = QFontMetrics(self.artist_label.font())
        width = self.info_width()
        self.artist_label.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, width))

    def set_cover(self, data):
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

        source = QPixmap()
        if data and source.loadFromData(data):
            source = source.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((size - source.width()) // 2, (size - source.height()) // 2, source)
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
        r = self.bg_color.red() + (
            self.target_color.red() - self.bg_color.red()
        ) // 20

        g = self.bg_color.green() + (
            self.target_color.green() - self.bg_color.green()
        ) // 20

        b = self.bg_color.blue() + (
            self.target_color.blue() - self.bg_color.blue()
        ) // 20

        self.bg_color = QColor(r, g, b)

        self.pulse_value += self.pulse_direction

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

    def show_mode(self, mode):
        # Say what the mouse now controls; pop the widget up briefly if
        # it's hidden only because nothing is playing
        self.volume_shown_until = time.monotonic() + 2.5
        self.time_label.setText("🎵 Controlling music" if mode == "music" else "🎬 Controlling video")

        if game_in_foreground():
            # Nothing may appear over a fullscreen game; say it with a
            # sound instead: two rising tones for music, one low for video
            tones = [(880, 90), (1320, 90)] if mode == "music" else [(440, 160)]
            threading.Thread(target=lambda: [winsound.Beep(f, d) for f, d in tones], daemon=True).start()
            return

        if not self.isVisible() and not self.user_hidden:
            self.show()
            QTimer.singleShot(2500, self._hide_if_idle)

    def _hide_if_idle(self):
        if not self.current_song:
            self.hide()

    def fetch_song(self):
        if self.song_fetcher and self.song_fetcher.isRunning():
            return

        self.song_fetcher = SongFetcher()
        self.song_fetcher.song_ready.connect(self.on_song_ready)
        self.song_fetcher.start()

    def on_song_ready(self, info):
        if not info:
            self.hide()
            self.current_song = None
            return

        if game_in_foreground():
            # Stay out of the way of fullscreen games
            if self.isVisible():
                self.hide()
        elif not self.user_hidden and not self.isVisible():
            self.show()

        song_key = f"{info['source']}_{info['title']}_{info['artist']}"

        if song_key != self.current_song:
            self.current_song = song_key

            self.set_title(info["title"])
            self.set_artist(info["artist"] or "—")
            self.set_cover(None)  # until this song's cover arrives

            fetcher = ArtFetcher(
                song_key,
                info["title"],
                info["artist"],
                info["source"]
            )

            fetcher.art_ready.connect(self.set_album_art)
            fetcher.finished.connect(lambda: self.art_fetchers.discard(fetcher))
            self.art_fetchers.add(fetcher)
            fetcher.start()

    def set_album_art(self, song_key, data, color):
        # The song changed while this art was downloading
        if song_key != self.current_song:
            return

        self.current_art_data = data
        self.set_cover(data)

        self.target_color = color