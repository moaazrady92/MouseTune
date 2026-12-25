import subprocess
import psutil
import os
from pynput.keyboard import Controller, Key

from mousetune.players import volume_mixer
from mousetune.players import spotify_volume
from mousetune.players import media_session
from mousetune import settings
from mousetune.players import browser_bridge

keyboard = Controller()


def volume_step():
    # Fraction per scroll notch (set in Settings, in percent)
    return settings.get("volume_step") / 100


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
        try:
            if path:
                subprocess.Popen(path)
            else:
                os.startfile("spotify:")  # the Microsoft Store version
        except OSError as e:
            print("Couldn't open Spotify:", e)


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
            browser_bridge.is_connected(kind) for kind in media_session.MODES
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
    tab_connected = False
    try:
        reloaded = browser_bridge.wait_if_loading(mode)
        tab_connected = browser_bridge.is_connected(mode)
        tab_playing = browser_bridge.is_active(mode)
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
                if browser_bridge.control(tab_action, kind=mode, reloaded=reloaded):
                    _last_handler[mode] = "tab"
                    return
            elif handler == "session" and has_session:
                if session_action() is not None:
                    _last_handler[mode] = "session"
                    return
    except Exception as e:
        print("Media control error:", repr(e))

    if tab_connected:
        # The right tab is there but busy (loading the next video, say).
        # Better do nothing than pause or skip something else.
        return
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


def can_see(mode):
    # Whether there's a player of this kind. A browser without the helper is
    # one player to Windows, so a video can hide behind a song there.
    try:
        return browser_bridge.is_connected(mode) or media_session.has_session()
    except Exception:
        return True  # don't complain because Windows was slow to answer


def _player_volume(source):
    # How loud a Windows player is, in percent. Spotify has its own slider on
    # top of the Volume Mixer's, and what you hear is the two together.
    volume_mixer.init_com()
    level = volume_mixer.get_app_volume(source)
    exe = volume_mixer.exe_for_source(source)
    if level is not None and exe and spotify_volume.supports(exe):
        own = spotify_volume.get_volume(exe)
        if own is not None:
            level = round(level * own / 100)
    return level


def _volume_target():
    # What scrolling changes: ("tab", kind), ("app", source) or None.
    # First what's playing of the selected kind. If nothing of that kind is
    # playing (a paused video, say), whatever else you hear. A browser's
    # Volume Mixer slider moves all of its tabs, so a YouTube Music / YouTube
    # tab's own slider goes before it.
    mode = media_session.get_mode()
    other = "video" if mode == "music" else "music"

    source = media_session.get_target_source()
    playing = bool(source) and media_session.is_target_playing()
    if playing and "spotify" in source.lower():
        return "app", source
    if browser_bridge.is_active(mode):
        return "tab", mode
    if playing:
        return "app", source

    if browser_bridge.is_active(other):
        return "tab", other
    any_source = media_session.get_target_source(any_kind=True)
    if any_source and media_session.is_target_playing(any_kind=True):
        return "app", any_source

    # Nothing is playing: what play would resume
    for kind in (mode, other):
        if browser_bridge.is_connected(kind):
            return "tab", kind
    source = source or any_source
    return ("app", source) if source else None


def current_volume():
    """The volume in percent of what scrolling would change, or None if it
    can't be told."""
    try:
        target = _volume_target()
        if not target:
            return None
        where, which = target
        return browser_bridge.volume_level(which) if where == "tab" else _player_volume(which)
    except Exception as e:
        print("Couldn't read the volume:", repr(e))
        return None


def change_volume(delta, fallback_key):
    # Change the volume of what's playing (see _volume_target):
    #   1. its own slider (a YouTube Music / YouTube tab, or Spotify)
    #   2. its Volume Mixer slider (every other app)
    #   3. the PC volume, if nothing can be found
    # Returns the new volume in percent, or None for PC volume.
    try:
        browser_bridge.wait_if_loading(media_session.get_mode())
        target = _volume_target()
        if target:
            where, which = target
            if where == "tab":
                handled, level = browser_bridge.change_volume(round(delta * 100), kind=which)
                # If the tab is busy, better do nothing than turn the whole
                # browser down
                return level if handled else browser_bridge.volume_level(which)

            volume_mixer.init_com()
            exe = volume_mixer.exe_for_source(which)
            if exe and spotify_volume.supports(exe) and spotify_volume.is_foreground(exe):
                # Moving the in-app slider brings the app's window to the
                # front, so only do it when it's already in front; otherwise
                # use its Volume Mixer slider below, which never steals focus
                if spotify_volume.change_volume(exe, delta) is not None:
                    return _player_volume(which)
            if volume_mixer.change_app_volume(which, delta) is not None:
                return _player_volume(which)
    except Exception as e:
        print("App volume error:", e)

    tap(fallback_key)
    return None


def volume_up(notches=1):
    return change_volume(volume_step() * notches, Key.media_volume_up)


def volume_down(notches=1):
    return change_volume(-volume_step() * notches, Key.media_volume_down)
