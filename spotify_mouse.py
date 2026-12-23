import sys
import os

import applog

applog.start()  # first, so it catches errors in everything below
import webbrowser
import win32api
import win32event
import winerror
from widget import SpotifyWidget
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
from PyQt6.QtGui import QAction, QActionGroup, QIcon

from main import start_controller
from settings_window import SettingsWindow
from startup import is_startup_enabled, set_startup, sync_startup
import media_session
import ytmusic_bridge

# Only one copy may run: two mouse hooks would fire every command twice.
# (The app used to be called SpotifyMouse; keeping the old name here also
# stops an old copy from running next to a new one.)
instance_mutex = win32event.CreateMutex(None, False, "SpotifyMouse_SingleInstance")
if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
    sys.exit(0)

sync_startup()

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(BASE_DIR, "assets", "icon.ico")

print("Icon path:", ICON_PATH)
print("Icon exists:", os.path.exists(ICON_PATH))

app.setWindowIcon(QIcon(ICON_PATH))

tray = QSystemTrayIcon()
tray.setIcon(QIcon(ICON_PATH))
tray.setToolTip("MouseTune")

menu = QMenu()

show_action = QAction("Show Widget")
show_action.triggered.connect(lambda: widget.user_show())

hide_action = QAction("Hide Widget")
hide_action.triggered.connect(lambda: widget.user_hide())

startup_action = QAction("Start with Windows")
startup_action.setCheckable(True)
startup_action.setChecked(is_startup_enabled())
startup_action.toggled.connect(set_startup)

# Opens the userscript in the default browser; a userscript manager
# (Violentmonkey/Tampermonkey) then offers to install it
ytmusic_action = QAction("Install Browser Script (YouTube, YouTube Music)")
ytmusic_action.triggered.connect(lambda: webbrowser.open(ytmusic_bridge.SCRIPT_URL))

exit_action = QAction("Exit")
exit_action.triggered.connect(app.quit)

# What the mouse's music controls work on; pressing both side
# buttons together switches it too
mode_menu = QMenu("Mouse Controls")
mode_group = QActionGroup(mode_menu)
mode_actions = {}
for mode, label in (("music", "Music (Spotify, YouTube Music)"), ("video", "Video (YouTube, other players)")):
    action = QAction(label, mode_group)
    action.setCheckable(True)
    action.setChecked(media_session.get_mode() == mode)
    action.triggered.connect(lambda checked, m=mode: media_session.set_mode(m))
    mode_menu.addAction(action)
    mode_actions[mode] = action

settings_action = QAction("Settings…")
settings_action.triggered.connect(lambda: settings_window.open())

menu.addAction(settings_action)
menu.addSeparator()
menu.addAction(show_action)
menu.addAction(hide_action)
menu.addSeparator()
menu.addMenu(mode_menu)
menu.addSeparator()
menu.addAction(startup_action)
menu.addAction(ytmusic_action)
menu.addSeparator()
menu.addAction(exit_action)

tray.setContextMenu(menu)
tray.show()

widget = SpotifyWidget()
widget.show()

settings_window = SettingsWindow(widget)
# Double-clicking the tray icon opens Settings too
tray.activated.connect(
    lambda reason: settings_window.open() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None
)

# The tray's own "Start with Windows" tick stays in step with Settings
settings_window.startup.toggled.connect(
    lambda on: (startup_action.blockSignals(True), startup_action.setChecked(on), startup_action.blockSignals(False))
)

# Keep the tray menu's tick in step when the mouse switches the mode
widget.mode_changed.connect(lambda mode: mode_actions[mode].setChecked(True))

ytmusic_server = ytmusic_bridge.start()
mouse_listener = start_controller(
    on_volume=widget.volume_changed.emit,
    on_mode=widget.mode_changed.emit,
    on_seek=widget.seek_changed.emit,
)

sys.exit(app.exec())