import ctypes

import win32api
import win32con
import win32gui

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
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
    m_left, m_top, m_right, m_bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
    if left <= m_left and top <= m_top and right >= m_right and bottom >= m_bottom:
        return True
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    borderless = not (style & win32con.WS_CAPTION) and not (style & win32con.WS_THICKFRAME)
    return borderless and top <= m_top and bottom >= m_bottom


def game_in_foreground():
    """A fullscreen app (usually a game) is in front."""
    try:
        return _windows_says_fullscreen() or _foreground_covers_monitor()
    except Exception:
        return False
