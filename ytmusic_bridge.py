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


# The extension (1.1+) keeps one connection per browser (a "hub") and
# passes commands on to its tabs; the userscript polls from each tab.
# Hub id -> {"polls": open polls, "seen": last heard from}
_hubs = {}


class _Tab:
    def __init__(self, kind, hub=None):
        self.kind = kind
        self.hub = hub  # the browser's hub id, or None for a polling tab
        self.pending = None  # command dict waiting for the page to pick up
        self.waiting_polls = 0
        self.last_seen = 0.0
        self.playing = False
        self.last_played = 0.0  # when it last reported playing
        self.has_video = True  # e.g. YouTube's home page has none

    def seen(self, playing=None):
        self.last_seen = time.monotonic()
        if playing is not None:
            self.playing = playing
        if self.playing:
            self.last_played = self.last_seen

    def connected(self):
        if self.hub is not None:
            hub = _hubs.get(self.hub)
            return bool(hub) and (hub["polls"] > 0 or time.monotonic() - hub["seen"] < CONNECTED_GRACE)
        return self.waiting_polls > 0 or time.monotonic() - self.last_seen < CONNECTED_GRACE


_tabs = {}  # (hub id or kind, tab id) -> _Tab


def _kind(value):
    # Older versions of the extension/userscript only ran on YouTube Music
    return value if value in KINDS else "music"


def _get_tab(kind, tab_id, hub=None):
    now = time.monotonic()
    for key, tab in list(_tabs.items()):
        if not tab.waiting_polls and now - tab.last_seen > FORGET_AFTER:
            del _tabs[key]
    key = (hub if hub is not None else _kind(kind), str(tab_id or ""))
    tab = _tabs.get(key)
    if tab is None:
        tab = _tabs[key] = _Tab(_kind(kind), hub)
    elif hub is not None and kind:
        tab.kind = _kind(kind)  # a tab can go from YouTube to YouTube Music
    return tab


def _candidates(kind):
    # Tabs of this kind that commands may go to, best first: the one
    # playing, then the one that played last (to resume it), then the
    # most recently seen. Tabs without a video (YouTube's home page) are
    # left out.
    tabs = [t for t in _tabs.values() if t.kind == _kind(kind) and t.connected() and t.has_video]
    return sorted(tabs, key=lambda t: (t.playing, t.last_played, t.last_seen), reverse=True)


def _forget(tab):
    for key, value in list(_tabs.items()):
        if value is tab:
            del _tabs[key]


def is_connected(kind="music"):
    """A tab of this kind is open and talking to the app."""
    with _cond:
        return bool(_candidates(kind))


def is_active(kind="music"):
    """A tab of this kind is connected and playing."""
    with _cond:
        tabs = _candidates(kind)
        return bool(tabs and tabs[0].playing)


def _send(kind, command, timeout):
    # Returns (handled, reply): reply is the dict the tab sent back.
    # Tries the best tab first; a tab that doesn't answer was closed or
    # reloaded (its last poll can linger on the server for a while), so
    # it's forgotten and the next tab is tried.
    with _cond:
        for tab in _candidates(kind):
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
                _forget(tab)
                continue

            reply = _results.pop(command_id)
            if reply.get("done", True) is False:
                continue  # this tab couldn't do it (e.g. no video); try the next
            return True, reply

        return False, None


def change_volume(step, kind="music", timeout=1.5):
    """Ask the tab to move its volume by step (0-100 scale).
    Returns (handled, level): handled is False if no tab is connected or
    it didn't answer; level is the new volume."""
    if not is_active(kind):
        return False, None
    handled, reply = _send(kind, {"action": "volume", "volume": step}, timeout)
    return handled, reply.get("level") if handled else None


def control(action, kind="music", timeout=1.5):
    """Ask the tab to "toggle" play/pause, or go to the "next"/"previous"
    track or video. Returns True if a tab did it."""
    handled, _ = _send(kind, {"action": action}, timeout)
    return handled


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
        try:
            self.wfile.write(body)
        except ConnectionError:
            pass  # the browser closed the tab or stopped the extension meanwhile

    def do_GET(self):
        if self.path == "/" + SCRIPT_NAME:
            with open(SCRIPT_PATH, "rb") as f:
                return self._reply(200, f.read(), "text/javascript; charset=utf-8")

        url = urlparse(self.path)
        if url.path != "/ytmusic/next" or not self._from_userscript():
            return self._reply(404)

        query = parse_qs(url.query)
        if "hub" in query:
            return self._hub_poll(query)
        playing = query.get("playing") == ["1"]

        with _cond:
            tab = _get_tab(query.get("kind", [""])[0], query.get("tab", [""])[0])
            tab.has_video = query.get("video", ["1"]) != ["0"]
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

    def _hub_poll(self, query):
        # One poll for all of a browser's tabs; it lists them with their state
        hub_id = query["hub"][0]
        try:
            listed = json.loads(query.get("tabs", ["[]"])[0])
            if not isinstance(listed, list):
                raise ValueError
        except ValueError:
            return self._reply(400)

        with _cond:
            hub = _hubs.setdefault(hub_id, {"polls": 0, "seen": 0.0})
            present = set()
            for entry in listed:
                if isinstance(entry, dict) and entry.get("tab") is not None:
                    tab = _get_tab(entry.get("kind"), entry["tab"], hub_id)
                    tab.has_video = bool(entry.get("video", True))
                    tab.seen(bool(entry.get("playing")))
                    present.add(str(entry["tab"]))
            # Tabs the browser no longer lists were closed
            for key, tab in list(_tabs.items()):
                if tab.hub == hub_id and key[1] not in present:
                    del _tabs[key]

            hub["polls"] += 1
            hub["seen"] = time.monotonic()
            try:
                deadline = time.monotonic() + POLL_SECONDS
                while True:
                    waiting = [(key, t) for key, t in _tabs.items() if t.hub == hub_id and t.pending]
                    if waiting:
                        (_, tab_id), tab = waiting[0]
                        command = {**tab.pending, "tab": tab_id, "kind": tab.kind}
                        tab.pending = None
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        command = None
                        break
                    _cond.wait(remaining)
            finally:
                hub["polls"] -= 1
                hub["seen"] = time.monotonic()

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
            hub_id = data.get("hub")
            if hub_id is not None:
                hub_id = str(hub_id)
                key = (hub_id, str(data.get("tab")))
                if data.get("gone"):
                    # A tab closed or left YouTube
                    _tabs.pop(key, None)
                    if data.get("id") is not None:
                        _results[data["id"]] = data
                    _cond.notify_all()
                    return self._reply(200)
                if key not in _tabs and self.path == "/ytmusic/volume":
                    # The reply to a command for a tab already forgotten
                    _results[data.get("id")] = data
                    _cond.notify_all()
                    return self._reply(200)
            tab = _get_tab(data.get("kind"), data.get("tab"), hub_id)
            if "video" in data:
                tab.has_video = bool(data["video"])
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
