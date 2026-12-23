import subprocess
import psutil
import os
from pynput.keyboard import Controller, Key

import app_volume
import in_app_volume
import media_session
import ytmusic_bridge

keyboard = Controller()

VOLUME_STEP = 0.05


def get_spotify_path():
    appdata = os.environ.get("APPDATA", "")
    path = os.path.join(appdata, "Spotify", "Spotify.exe")
    if os.path.exists(path):
        return path
    return None


def is_spotify_running():
    for process in psutil.process_iter(["name"]):
        try:
            if (
                process.info["name"]
                and process.info["name"].lower() == "spotify.exe"
            ):
                return True
        except Exception:
            pass

    return False


def open_spotify():
    if not is_spotify_running():
        path = get_spotify_path()
        if path:
            subprocess.Popen(path)


def tap(key):
    keyboard.press(key)
    keyboard.release(key)


def control_media(session_action, fallback_key):
    # Control whatever player is active (Spotify, browser, ...) directly;
    # fall back to a media key only if Windows reports no player at all
    try:
        if session_action() is not None:
            return
    except Exception as e:
        print("Media session error:", e)

    tap(fallback_key)


def has_media_player():
    try:
        return media_session.has_session(any_kind=True) or any(
            ytmusic_bridge.is_connected(kind) for kind in media_session.MODES
        )
    except Exception:
        return False


# For each mode, whether a YouTube Music / YouTube tab ("tab") or a Windows
# media player ("session") was controlled last, so pressing play again
# resumes the thing that was just paused
_last_handler = {}


def control_mode_media(tab_action, session_action, fallback_key):
    # Control the music or the video, whichever mode is selected:
    #   1. what's playing of that kind: its YouTube tab, else its player
    #   2. what was last controlled in this mode (to resume it)
    #   3. anything of that kind
    # With nothing of that kind around, control whatever plays instead.
    mode = media_session.get_mode()
    try:
        tab_connected = ytmusic_bridge.is_connected(mode)
        tab_playing = ytmusic_bridge.is_active(mode)
        has_session = media_session.has_session()
        session_playing = has_session and media_session.is_target_playing()

        if tab_playing:
            order = ["tab", "session"]
        elif session_playing:
            order = ["session", "tab"]
        elif _last_handler.get(mode) == "tab":
            order = ["tab", "session"]
        else:
            order = ["session", "tab"]

        for handler in order:
            if handler == "tab" and tab_connected:
                if ytmusic_bridge.control(tab_action, kind=mode):
                    _last_handler[mode] = "tab"
                    return
            elif handler == "session" and has_session:
                if session_action() is not None:
                    _last_handler[mode] = "session"
                    return
    except Exception as e:
        print("Media control error:", e)

    control_media(lambda: session_action(any_kind=True), fallback_key)


def play_pause():
    control_mode_media("toggle", media_session.toggle_play_pause, Key.media_play_pause)


def next_track():
    control_mode_media("next", media_session.skip_next, Key.media_next)


def previous_track():
    control_mode_media("previous", media_session.skip_previous, Key.media_previous)


def switch_mode():
    # Returns the new mode
    return media_session.toggle_mode()


def change_volume(delta, fallback_key):
    # Change the playing app's volume, best option first:
    #   1. its own in-app slider (Spotify, or YouTube Music via the userscript)
    #   2. its Volume Mixer slider (browsers and everything else)
    #   3. the PC volume
    # Returns the new volume in percent, or None for PC volume.
    try:
        # A playing YouTube Music / YouTube tab of the selected kind moves
        # its own slider, unless the music is Spotify and it's playing
        mode = media_session.get_mode()
        if ytmusic_bridge.is_active(mode):
            source = media_session.get_target_source()
            spotify_playing = (
                source and "spotify" in source.lower() and media_session.is_target_playing()
            )
            if not spotify_playing:
                handled, level = ytmusic_bridge.change_volume(round(delta * 100), kind=mode)
                if handled:
                    return level

        # The selected kind's player; with none around, whatever plays
        source = media_session.get_target_source() or media_session.get_target_source(any_kind=True)
        if source:
            app_volume.init_com()
            exe = app_volume.exe_for_source(source)

            if exe and in_app_volume.supports(exe):
                # Moving the in-app slider brings the app's window to the
                # front, so only do it when it's already in front; otherwise
                # use its Volume Mixer slider below, which never steals focus
                if in_app_volume.is_foreground(exe):
                    level = in_app_volume.change_volume(exe, delta)
                    if level is not None:
                        return level

            level = app_volume.change_app_volume(source, delta)
            if level is not None:
                return level
    except Exception as e:
        print("App volume error:", e)

    tap(fallback_key)
    return None


def volume_up():
    return change_volume(VOLUME_STEP, Key.media_volume_up)


def volume_down():
    return change_volume(-VOLUME_STEP, Key.media_volume_down)
