import json
import os
import threading

# The user's choices, saved as JSON in %APPDATA%\SpotifyMouse (the app's
# earlier name, kept so nobody loses their settings). Anything
# missing or invalid in the file falls back to the default.

DEFAULTS = {
    "volume_step": 5,  # percent per scroll notch
    "hold_ms": 250,  # a side button / middle click held this long is a music control, shorter is a normal click
    "seek_step": 10,  # seconds per scroll notch while holding Mouse 4
    "remember_mode": True,  # start in the music/video mode used last
    "mode": "music",
    "widget_corner": "bottom-right",
    "show_progress": True,
    "fade_under_cursor": True,
    "show_in_games": False,  # show the widget over fullscreen games
    "game_sounds": True,  # beep on a music/video switch during a game
}

LIMITS = {
    "volume_step": (1, 20),
    "hold_ms": (100, 1000),
    "seek_step": (2, 60),
}

CHOICES = {
    "mode": ("music", "video"),
    "widget_corner": ("bottom-right", "bottom-left", "top-right", "top-left"),
}

PATH = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "SpotifyMouse", "settings.json")

_lock = threading.Lock()
_values = dict(DEFAULTS)
_listeners = []


def _valid(key, value):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        low, high = LIMITS[key]
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    return value in CHOICES.get(key, (value,))


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(saved, dict):
        return
    with _lock:
        for key, value in saved.items():
            if key in DEFAULTS and _valid(key, value):
                _values[key] = value


def get(key):
    with _lock:
        return _values[key]


def set(key, value):
    if not _valid(key, value):
        raise ValueError(f"bad value for {key}: {value!r}")
    with _lock:
        if _values[key] == value:
            return
        _values[key] = value
        data = dict(_values)
    try:
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        temp = PATH + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, PATH)
    except OSError as e:
        print("Couldn't save settings:", e)
    for listener in list(_listeners):
        try:
            listener(key, value)
        except Exception as e:
            print("Settings listener error:", e)


def on_change(listener):
    """listener(key, value) runs after a setting changes (on the caller's thread)."""
    _listeners.append(listener)


load()
