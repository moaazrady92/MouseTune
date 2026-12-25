import os
import sys

from mousetune import log

log.start()  # first, so it catches errors in everything below

import webbrowser

import win32api
import win32event
import winerror
from PyQt6.QtGui import QAction, QActionGroup, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from mousetune.mouse import start_controller
from mousetune.players import browser_bridge, media_session
from mousetune.startup import is_startup_enabled, set_startup, sync_startup
from mousetune.ui.settings_window import SettingsWindow
from mousetune.ui.widget import NowPlayingWidget

HELPER_URL = "https://github.com/moaazrady92/MouseTune#youtube-and-youtube-music"
ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico")


def main():
    # Only one copy may run: two mouse hooks would fire every command twice.
    # (The app used to be called SpotifyMouse; keeping the old name here also
    # stops an old copy from running next to a new one.)
    instance_mutex = win32event.CreateMutex(None, False, "SpotifyMouse_SingleInstance")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        sys.exit(0)

    sync_startup()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    icon = QIcon(ICON_PATH)
    app.setWindowIcon(icon)

    tray = QSystemTrayIcon()
    tray.setIcon(icon)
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
    script_action = QAction("Install Browser Script (YouTube, YouTube Music)")
    script_action.triggered.connect(lambda: webbrowser.open(browser_bridge.SCRIPT_URL))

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
    menu.addAction(script_action)
    menu.addSeparator()
    menu.addAction(exit_action)

    tray.setContextMenu(menu)
    tray.show()

    widget = NowPlayingWidget()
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

    # Switching to a song or video in a browser needs the browser helper. Say
    # so (not over a game) instead of quietly controlling the other one.
    def explain_missing(mode):
        if browser_bridge.has_helper() or widget.hidden_for_game():
            return
        what = "song" if mode == "music" else "video"
        tray.showMessage(
            f"MouseTune can't see a {what}",
            f"Is the {what} in a browser? Add the browser helper so MouseTune can tell it apart. Click here to see how.",
            icon,
        )

    widget.mode_missing.connect(explain_missing)
    tray.messageClicked.connect(lambda: webbrowser.open(HELPER_URL))

    browser_bridge.start()
    start_controller(
        on_volume=widget.volume_changed.emit,
        on_mode=widget.mode_changed.emit,
        on_missing=widget.mode_missing.emit,
    )

    sys.exit(app.exec())
