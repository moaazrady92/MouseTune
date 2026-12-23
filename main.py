from pynput import mouse
import queue
import threading
import time

from spotify_controller import (
    open_spotify,
    play_pause,
    next_track,
    previous_track,
    volume_up,
    volume_down,
    is_spotify_running,
    has_media_player,
    switch_mode
)
from fullscreen import game_in_foreground

HOLD_TIME = 0.25

SIDE_BUTTONS = (mouse.Button.x1, mouse.Button.x2)

# pynput callbacks run inside a Windows low-level mouse hook. Windows holds
# back ALL mouse input until the hook returns, so any slow work done in a
# callback (scanning processes, sending keys) freezes the whole PC.
# The callbacks below only record state and queue commands; a worker thread
# does the actual work.
commands = queue.Queue()

press_times = {}
held_buttons = set()
scrolled_buttons = set()
# Side buttons pressed together (to switch music/video): their own
# actions are skipped when they're let go
chord_buttons = set()

# Called with the app's new volume (percent) so the widget can show it
volume_callback = None

# Called with the new mode ("music" or "video") after switching
mode_callback = None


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


def change_volume(action):
    level = action()

    if level is not None and volume_callback:
        volume_callback(level)


def run_commands():
    while True:
        label, action = commands.get()

        if label:
            print(label)

        try:
            action()
        except Exception as e:
            print("Command error:", e)


def on_click(x, y, button, pressed):
    if pressed:
        press_times[button] = time.monotonic()

        if button in SIDE_BUTTONS:
            # Both side buttons down together: switch music/video
            if held_buttons and not chord_buttons and button not in held_buttons:
                chord_buttons.update(held_buttons | {button})
                commands.put((None, switch_and_report))
            held_buttons.add(button)
            scrolled_buttons.discard(button)
        return

    held_time = time.monotonic() - press_times.pop(button, time.monotonic())
    held_buttons.discard(button)

    # Buttons used to switch music/video shouldn't also skip/pause
    if button in chord_buttons:
        chord_buttons.discard(button)
        scrolled_buttons.discard(button)
        return

    # A side button held for volume scrolling shouldn't also skip/pause
    if button in scrolled_buttons:
        scrolled_buttons.discard(button)
        return

    # Mouse 4 / Next Track
    if button == mouse.Button.x1:
        if held_time >= HOLD_TIME:
            commands.put((None, next_or_open))

    # Mouse 5 / Play-Pause
    elif button == mouse.Button.x2:
        commands.put(("Play/Pause", play_pause))

    # Middle Click / Previous Track
    elif button == mouse.Button.middle:
        if held_time >= HOLD_TIME:
            commands.put(("Previous Track", previous_track))


def on_scroll(x, y, dx, dy):
    if not held_buttons:
        return

    scrolled_buttons.update(held_buttons)

    if dy > 0:
        commands.put(("Volume Up", lambda: change_volume(volume_up)))

    elif dy < 0:
        commands.put(("Volume Down", lambda: change_volume(volume_down)))


def start_controller(on_volume=None, on_mode=None):
    global volume_callback, mode_callback
    volume_callback = on_volume
    mode_callback = on_mode

    threading.Thread(target=run_commands, daemon=True).start()

    mouse_listener = mouse.Listener(
        on_click=on_click,
        on_scroll=on_scroll
    )
    mouse_listener.start()

    print("Spotify Mouse Controller Running")
    return mouse_listener
