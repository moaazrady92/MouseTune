from pynput import mouse
import ctypes
from ctypes import wintypes
import queue
import threading
import time

import win32api

from mousetune.players.control import (
    open_spotify,
    play_pause,
    next_track,
    previous_track,
    volume_up,
    volume_down,
    seek,
    is_spotify_running,
    has_media_player,
    switch_mode
)
from mousetune.fullscreen import game_in_foreground, game_needs_side_buttons
from mousetune import gestures
from mousetune import settings


def hold_time():
    # How long a side button / the wheel must be held to be a music
    # control rather than a normal click (set in Settings)
    return settings.get("hold_ms") / 1000


# The mouse hook below runs inside Windows' low-level mouse hook. Windows
# holds back ALL mouse input until it returns, so it only decides what a
# click means and queues the work; worker threads do the rest.
commands = queue.Queue()

# Scrolls waiting in the queue are added up and done as one
REPEATABLE = {gestures.VOLUME_UP, gestures.VOLUME_DOWN, gestures.SEEK_FORWARD, gestures.SEEK_BACK}
replays = queue.Queue()

gesture_state = gestures.Gestures(hold_time)

# Called with the app's new volume (percent) so the widget can show it
volume_callback = None

# Called with the new mode ("music" or "video") after switching
mode_callback = None

# Called with (position, duration) in seconds after a seek
seek_callback = None

# Whether a fullscreen game is in front, checked off the hook's thread
# (the check is too slow to run on every click)
in_game = False


def watch_for_games():
    global in_game
    while True:
        try:
            in_game = game_needs_side_buttons()
        except Exception:
            in_game = False
        time.sleep(0.3)


# When the hook last saw the mouse
last_event = 0.0


def watch_hook():
    # Windows quietly removes a mouse hook that once answered too slowly
    # (e.g. while the PC was waking up). If the cursor moves and the hook
    # sees nothing, put it back. Over an administrator's window the hook
    # never sees anything, so try less and less often.
    wait, next_try, position = 10, 0.0, None
    while True:
        time.sleep(2)
        try:
            before, position = position, win32api.GetCursorPos()
        except Exception:
            position = None  # the lock screen
            continue
        now = time.monotonic()
        if now - last_event < 4:
            wait, next_try = 10, 0.0
        elif before is not None and before != position and now >= next_try:
            restart_hook()
            next_try, wait = now + wait, min(wait * 2, 300)


# ---- Passing a tap on as a real Back / Forward click ----

WM_MOUSEMOVE = 0x0200
WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0207, 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN, WM_XBUTTONUP = 0x020B, 0x020C
MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP = 0x0080, 0x0100
XBUTTONS = {1: gestures.BACK, 2: gestures.FORWARD}
XBUTTON_DATA = {gestures.BACK: 1, gestures.FORWARD: 2}

# Marks the clicks this app passes on, so the hook lets them through
REPLAY_MARK = 0x4D54_5250


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def send_side_click(button):
    # A whole click (down + up) of Mouse 4 or Mouse 5, at the cursor
    data = XBUTTON_DATA[button]
    inputs = (_INPUT * 2)()
    for item, flag in zip(inputs, (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP)):
        item.type = 0  # INPUT_MOUSE
        item.mi = _MOUSEINPUT(0, 0, data, flag, 0, REPLAY_MARK)
    ctypes.windll.user32.SendInput(2, inputs, ctypes.sizeof(_INPUT))


def run_replays():
    while True:
        send_side_click(replays.get())


# ---- Doing what the gestures ask ----

def switch_and_report():
    mode = switch_mode()
    print("Now controlling:", mode)
    if mode_callback:
        mode_callback(mode)


def next_or_open():
    # Only open Spotify when nothing else (e.g. a browser) is playing media
    if has_media_player() or is_spotify_running():
        print("Next Track")
        next_track()
    elif game_in_foreground():
        # Spotify's window would pop up and push the game to the background
        print("Not opening Spotify over a fullscreen game")
    else:
        print("Opening Spotify")
        open_spotify()


def change_volume(action, notches=1):
    level = action(notches)

    if level is not None and volume_callback:
        volume_callback(level)


def seek_by(notches):
    result = seek(notches * settings.get("seek_step"))
    if result and seek_callback:
        seek_callback(*result)


ACTIONS = {
    gestures.PLAY_PAUSE: ("Play/Pause", play_pause),
    gestures.NEXT: (None, next_or_open),
    gestures.PREVIOUS: ("Previous Track", previous_track),
    gestures.VOLUME_UP: (None, lambda n=1: change_volume(volume_up, n)),
    gestures.VOLUME_DOWN: (None, lambda n=1: change_volume(volume_down, n)),
    gestures.SEEK_FORWARD: (None, lambda n=1: seek_by(n)),
    gestures.SEEK_BACK: (None, lambda n=1: seek_by(-n)),
    gestures.SWITCH: (None, switch_and_report),
}


def run_next(waiting=None):
    # Does the next thing asked for. Returns the one after it if it had to
    # be taken off the queue to look at it.
    name = waiting or commands.get()
    count, following = 1, None
    while name in REPEATABLE:
        try:
            following = commands.get_nowait()
        except queue.Empty:
            break
        if following != name:
            break
        count, following = count + 1, None

    label, action = ACTIONS[name]
    if label:
        print(label)
    try:
        action(count) if name in REPEATABLE else action()
    except Exception as e:
        print("Command error:", repr(e))
    return following


def run_commands():
    waiting = None
    while True:
        waiting = run_next(waiting)


def perform(actions):
    for action in actions:
        if isinstance(action, tuple):  # (REPLAY, button)
            replays.put(action[1])
        else:
            commands.put(action)


# ---- The hook ----

listener = None


def event_filter(msg, data):
    global last_event
    last_event = time.monotonic()
    if msg == WM_MOUSEMOVE:
        return False  # by far the most common; nothing to do
    # Returns False so pynput skips its own (unused) callbacks; blocks a
    # click by raising pynput's suppress exception
    if data.dwExtraInfo == REPLAY_MARK:
        return False  # a tap this app passed on

    block, actions = False, []
    try:
        now = time.monotonic()
        if msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            button = XBUTTONS.get(data.mouseData >> 16)
            if button:
                if msg == WM_XBUTTONDOWN:
                    block, actions = gesture_state.side_down(button, now, in_game)
                else:
                    block, actions = gesture_state.side_up(button, now)
        elif msg == WM_MOUSEWHEEL:
            delta = ctypes.c_short(data.mouseData >> 16).value
            block, actions = gesture_state.wheel(delta, now)
        elif msg == WM_MBUTTONDOWN:
            block, actions = gesture_state.middle_down(now, in_game)
        elif msg == WM_MBUTTONUP:
            block, actions = gesture_state.middle_up(now)
        perform(actions)
    except Exception as e:
        print("Mouse hook error:", e)
        return False

    if block:
        listener.suppress_event()
    return False


def install_hook():
    global listener, last_event
    last_event = time.monotonic()
    listener = mouse.Listener(win32_event_filter=event_filter)
    listener.start()


def restart_hook():
    print("Putting the mouse hook back")
    old = listener
    gesture_state.held.clear()
    install_hook()
    if old:
        old.stop()


def start_controller(on_volume=None, on_mode=None, on_seek=None):
    global volume_callback, mode_callback, seek_callback
    volume_callback = on_volume
    mode_callback = on_mode
    seek_callback = on_seek

    for worker in (run_commands, run_replays, watch_for_games, watch_hook):
        threading.Thread(target=worker, daemon=True).start()

    install_hook()

    print("MouseTune running")
    return listener
