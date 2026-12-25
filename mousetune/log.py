import faulthandler
import os
import sys
import threading
import time
import traceback

from mousetune import settings

# The built exe has no console, so its messages go to a small log file next
# to the settings. It also keeps the app alive: PyQt closes the whole
# program when an error in a button or timer handler isn't caught, unless
# there's a handler for uncaught errors.

PATH = os.path.join(os.path.dirname(settings.PATH), "log.txt")
MAX_BYTES = 256 * 1024

_crash_file = None  # kept open for faulthandler


class _LogFile:
    # What sys.stdout / sys.stderr write to. Starts over when it gets big,
    # keeping one older file.
    encoding = "utf-8"

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.line_start = True

    def write(self, text):
        try:
            with self.lock:
                if os.path.exists(self.path) and os.path.getsize(self.path) > MAX_BYTES:
                    os.replace(self.path, self.path + ".old")
                with open(self.path, "a", encoding="utf-8", errors="replace") as f:
                    if self.line_start and text.strip():
                        f.write(time.strftime("%d %b %H:%M:%S  "))
                    f.write(text)
                    if text:
                        self.line_start = text.endswith("\n")
        except OSError:
            pass  # logging must never break the app
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


def _report(kind, value, trace):
    try:
        print("Unexpected error:\n" + "".join(traceback.format_exception(kind, value, trace)))
    except Exception:
        pass


def start():
    global _crash_file
    if getattr(sys, "frozen", False):
        try:
            os.makedirs(os.path.dirname(PATH), exist_ok=True)
            sys.stdout = sys.stderr = _LogFile(PATH)
            _crash_file = open(os.path.join(os.path.dirname(PATH), "crash.txt"), "w")
            faulthandler.enable(_crash_file)
        except OSError:
            pass
    sys.excepthook = _report
    threading.excepthook = lambda args: _report(args.exc_type, args.exc_value, args.exc_traceback)
