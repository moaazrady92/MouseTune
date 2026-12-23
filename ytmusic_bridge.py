import itertools
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# YouTube Music's and YouTube's players live inside the web page, where
# nothing outside the browser can reach them. The MouseTune extension (or
# the userscript in ytmusic/) runs in those tabs and long-polls this small
# server (on 127.0.0.1 only) for commands, then reports back.
#
# Each tab says what kind it is, "music" (YouTube Music) or "video"
# (YouTube), so a song and a video playing in the same browser can be
# controlled separately. Each tab also sends a random id, so with several
# tabs of one kind open, commands go to the one playing (or the one that
# played last, to resume it), not to whichever tab happens to ask first.

PORT = 47821
POLL_SECONDS = 20
CONNECTED_GRACE = 3  # seconds a page counts as connected between polls
FORGET_AFTER = 60  # drop tabs not heard from for this long

KINDS = ("music", "video")

SCRIPT_NAME = "spotify-mouse-ytmusic.user.js"
SCRIPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ytmusic", SCRIPT_NAME)
SCRIPT_URL = f"http://127.0.0.1:{PORT}/{SCRIPT_NAME}"

_cond = threading.Condition()
_ids = itertools.count(1)
_results = {}


class _Tab:
    def __init__(self):
        self.pending = None  # command dict waiting for the page to pick up
        self.waiting_polls = 0
        self.last_seen = 0.0
        self.playing = False
        self.last_played = 0.0  # when it last reported playing

    def seen(self, playing=None):
        self.last_seen = time.monotonic()
        if playing is not None:
            self.playing = playing
        if self.playing:
            self.last_played = self.last_seen

    def connected(self):
        return self.waiting_polls > 0 or time.monotonic() - self.last_seen < CONNECTED_GRACE


_tabs = {}  # (kind, tab id) -> _Tab


def _kind(value):
    # Older versions of the extension/userscript only ran on YouTube Music
    return value if value in KINDS else "music"


def _get_tab(kind, tab_id):
    now = time.monotonic()
    for key, tab in list(_tabs.items()):
        if not tab.waiting_polls and now - tab.last_seen > FORGET_AFTER:
            del _tabs[key]
    return _tabs.setdefault((_kind(kind), tab_id or ""), _Tab())


def _target(kind):
    # The tab of this kind that commands go to, or None
    tabs = [t for (k, _), t in _tabs.items() if k == _kind(kind) and t.connected()]
    if not tabs:
        return None
    return max(tabs, key=lambda t: (t.playing, t.last_played, t.last_seen))


def is_connected(kind="music"):
    """A tab of this kind is open and talking to the app."""
    with _cond:
        return _target(kind) is not None


def is_active(kind="music"):
    """A tab of this kind is connected and playing."""
    with _cond:
        tab = _target(kind)
        return bool(tab and tab.playing)


def _send(kind, command, timeout):
    # Returns (handled, reply): reply is the dict the tab sent back
    with _cond:
        tab = _target(kind)
        if not tab:
            return False, None

        command_id = next(_ids)
        # "volume" is always present so older extension versions, which
        # treat every command as a volume step, do nothing harmful
        tab.pending = {"id": command_id, "volume": 0, **command}
        _cond.notify_all()

        deadline = time.monotonic() + timeout
        while command_id not in _results:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _cond.wait(remaining)

        # Don't let an unanswered command fire later
        if tab.pending and tab.pending["id"] == command_id:
            tab.pending = None

        if command_id not in _results:
            # The tab was closed (its last poll can linger on the server);
            # treat it as gone until it reports in again
            tab.playing = False
            tab.last_seen = 0.0
            return False, None

        return True, _results.pop(command_id)


def change_volume(step, kind="music", timeout=2.0):
    """Ask the tab to move its volume by step (0-100 scale).
    Returns (handled, level): handled is False if no tab is connected or
    it didn't answer; level is the new volume."""
    if not is_active(kind):
        return False, None
    handled, reply = _send(kind, {"action": "volume", "volume": step}, timeout)
    return handled, reply.get("level") if handled else None


def control(action, kind="music", timeout=2.0):
    """Ask the tab to "toggle" play/pause, or go to the "next"/"previous"
    track or video. Returns True if the tab did it."""
    handled, reply = _send(kind, {"action": action}, timeout)
    return handled and reply.get("done", True)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # no console in the built exe

    def _from_userscript(self):
        # Web pages can't send custom headers to another origin without a
        # CORS preflight (which this server never approves); the
        # extension and the userscript can
        return self.headers.get("X-SpotifyMouse") == "1"

    def _reply(self, status, body=b"", content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/" + SCRIPT_NAME:
            with open(SCRIPT_PATH, "rb") as f:
                return self._reply(200, f.read(), "text/javascript; charset=utf-8")

        url = urlparse(self.path)
        if url.path != "/ytmusic/next" or not self._from_userscript():
            return self._reply(404)

        query = parse_qs(url.query)
        playing = query.get("playing") == ["1"]

        with _cond:
            tab = _get_tab(query.get("kind", [""])[0], query.get("tab", [""])[0])
            tab.seen(playing)
            tab.waiting_polls += 1
            try:
                deadline = time.monotonic() + POLL_SECONDS
                while tab.pending is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    _cond.wait(remaining)

                command, tab.pending = tab.pending, None
            finally:
                tab.waiting_polls -= 1
                tab.seen()

        self._reply(200, json.dumps(command).encode() if command else b"")

    def do_POST(self):
        if not self._from_userscript():
            return self._reply(404)

        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._reply(400)
        if not isinstance(data, dict):
            return self._reply(400)

        with _cond:
            tab = _get_tab(data.get("kind"), data.get("tab"))
            if self.path == "/ytmusic/volume":  # the reply to any command
                tab.seen(bool(data["playing"]) if "playing" in data else None)
                _results[data.get("id")] = data
            elif self.path == "/ytmusic/state":
                tab.seen(bool(data.get("playing")))
            else:
                return self._reply(404)
            _cond.notify_all()

        self._reply(200)


def start():
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), _Handler)
    except OSError as e:
        print("YouTube Music bridge not started:", e)
        return None

    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
