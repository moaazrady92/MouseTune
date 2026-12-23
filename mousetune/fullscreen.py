import ctypes
import os
import time
import winreg

import psutil
import win32api
import win32con
import win32gui
import win32process

# Fullscreen games (exclusive fullscreen, or stretched resolutions like 4:3
# Valorant) drop to the background when any other window becomes active,
# just like Alt+Tab. The app checks this before showing or opening anything.

QUNS_BUSY = 2  # a fullscreen app is running
QUNS_RUNNING_D3D_FULL_SCREEN = 3  # an exclusive-fullscreen (Direct3D) game

_DESKTOP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def _windows_says_fullscreen():
    state = ctypes.c_int(0)
    if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return False
    return state.value in (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN)


def _foreground_covers_monitor():
    # Borderless "windowed fullscreen" games: the window in front covers
    # its whole monitor. A borderless window as tall as the screen counts
    # too: 4:3 games often sit centred with black bars at the sides.
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd or win32gui.GetClassName(hwnd) in _DESKTOP_CLASSES:
        return False
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    borderless = not (style & win32con.WS_CAPTION) and not (style & win32con.WS_THICKFRAME)
    if not borderless and style & win32con.WS_MAXIMIZE:
        # An ordinary maximised window; with a taskbar that hides itself it
        # covers the whole screen too
        return False
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
    m_left, m_top, m_right, m_bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
    if left <= m_left and top <= m_top and right >= m_right and bottom >= m_bottom:
        return True
    return borderless and top <= m_top and bottom >= m_bottom


def game_in_foreground():
    """A fullscreen app (a game, or a fullscreen video) is in front."""
    try:
        return _windows_says_fullscreen() or _foreground_covers_monitor()
    except Exception:
        return False


_browsers = (frozenset(), None)  # (exe names, when they were read)


def installed_browsers():
    """exe names of the browsers registered with Windows, whichever they are."""
    global _browsers
    if _browsers[1] is not None and time.monotonic() - _browsers[1] < 600:
        return _browsers[0]
    found = set()
    for root, view in (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, 0),
    ):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Clients\StartMenuInternet", 0, winreg.KEY_READ | view) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        command = winreg.QueryValue(key, winreg.EnumKey(key, i) + r"\shell\open\command")
                    except OSError:
                        continue
                    # "C:\path\browser.exe" --maybe arguments
                    exe = command.split('"')[1] if command.startswith('"') else command
                    found.add(os.path.basename(exe).lower())
        except OSError:
            pass
    _browsers = (frozenset(found), time.monotonic())
    return _browsers[0]


def game_needs_side_buttons():
    """A fullscreen game is in front, which should get the side buttons
    itself. Not a browser showing a fullscreen video: there, a press used
    for a music control must not also go Back or Forward."""
    if not game_in_foreground():
        return False
    try:
        _, pid = win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())
        return psutil.Process(pid).name().lower() not in installed_browsers()
    except Exception:
        return True
