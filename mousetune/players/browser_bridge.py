import itertools
import json
import os
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# YouTube Music's and YouTube's players live inside the web page, where
# nothing outside the browser can reach them. The MouseTune extension (or
# the userscript, both in browser/) runs in those tabs and long-polls this small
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
LOADING = 4  # seconds to give a reloading page to come back
AUTOPLAY = 2  # ...and then to start playing by itself
CHECK_SECONDS = 0.25  # how often to check that a waiting browser is still there

KINDS = ("music", "video")

SCRIPT_NAME = "mousetune.user.js"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT_PATH = os.path.join(ROOT, "browser", SCRIPT_NAME)
SCRIPT_URL = f"http://127.0.0.1:{PORT}/{SCRIPT_NAME}"

_cond = threading.Condition()
_ids = itertools.count(1)
_results = {}
_awaited = set()  # ids of commands still waiting for their reply

MAX_BODY = 64 * 1024  # bytes; real messages are far smaller


# The extension (1.1+) keeps one connection per browser (a "hub") and
# passes commands on to its tabs; the userscript polls from each tab.
# Hub id -> {"polls": open polls, "seen": last heard from}
_hubs = {}


class _Tab:
    def __init__(self, kind, hub=None):
        self.number = next(_ids)  # higher means it showed up later
        self.kind = kind
        self.hub = hub  # the browser's hub id, or None for a polling tab
        self.pending = None  # command dict waiting for the page to pick up
        self.waiting_polls = 0
        self.last_seen = 0.0
        self.playing = False
        self.last_played = 0.0  # when it last reported playing
        self.has_video = True  # e.g. YouTube's home page has none
        self.level = None  # its volume in percent, once it has said
        self.at = 0  # the extension's number for this state; higher is newer

    def set_level(self, value):
        # Older helpers don't send it; keep the last one known
        try:
            self.level = min(max(round(float(value)), 0), 100)
        except (TypeError, ValueError, OverflowError):
            pass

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
    for hub_id, state in list(_hubs.items()):
        # A browser gone for long (a new id is made each time it starts)
        if state["polls"] <= 0 and now - state["seen"] > FORGET_AFTER:
            del _hubs[hub_id]
            for key in [k for k in _closed if k[0] == hub_id]:
                del _closed[key]
    key = (hub if hub is not None else _kind(kind), str(tab_id or ""))
    tab = _tabs.get(key)
    if tab is None:
        tab = _tabs[key] = _Tab(_kind(kind), hub)
    return tab


# (hub id, tab id) -> the extension's number when the tab closed, so an
# older message still on its way can't bring the tab back
_closed = {}


def _answer(data):
    # Keep a reply only while its command waits for it; late ones are dropped
    command_id = _number(data.get("id"))
    if command_id in _awaited:
        _results[command_id] = data


def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _hub_update(hub_id, entry):
    # Apply a tab's state from the extension. A browser's messages can
    # arrive out of order (the poll and state reports use separate
    # connections), so each carries a number, and older ones are ignored.
    tab_id = str(entry.get("tab"))
    at = _number(entry.get("at"))
    if at and _closed.get((hub_id, tab_id), 0) >= at:
        return None
    tab = _get_tab(entry.get("kind"), tab_id, hub_id)
    if at and at < tab.at:
        tab.seen()
        return tab
    tab.at = at
    if entry.get("kind"):
        tab.kind = _kind(entry["kind"])  # a tab can go from YouTube to YouTube Music
    if "video" in entry:
        tab.has_video = bool(entry["video"])
    tab.set_level(entry.get("level"))
    tab.seen(bool(entry["playing"]) if "playing" in entry else None)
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


def has_helper():
    """Any browser's extension or userscript is talking to the app."""
    with _cond:
        return any(hub["polls"] > 0 for hub in _hubs.values()) or any(t.connected() for t in _tabs.values())


def is_active(kind="music"):
    """A tab of this kind is connected and playing."""
    with _cond:
        tabs = _candidates(kind)
        return bool(tabs and tabs[0].playing)


def volume_level(kind="music"):
    """The volume (percent) of the tab that commands go to, or None if
    there's no tab or it hasn't said (an older helper)."""
    with _cond:
        tabs = _candidates(kind)
        return tabs[0].level if tabs else None


# Kind -> when a tab of it vanished while it was being sent a command
_lost = {}
# Kind -> whether the tab that vanished was playing
_was_playing = {}


def _loading(kind):
    # The tab in use is probably reloading or opening another video. (Not
    # a tab that was closed: the extension says so when that happens.)
    since = time.monotonic() - LOADING
    return _lost.get(kind, 0) > since or any(
        t.kind == kind and not t.has_video and t.last_played > since and t.connected() for t in _tabs.values()
    )


def wait_if_loading(kind="music"):
    """If the tab of this kind is just reloading (YouTube does that by
    itself, too), wait for it for a moment. Returns True if it came back."""
    kind = _kind(kind)
    with _cond:
        if _candidates(kind) or not _loading(kind):
            return False
        if kind not in _lost:
            _was_playing[kind] = True  # see _loading: it played a moment ago
        deadline = time.monotonic() + LOADING
        while not _candidates(kind):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _cond.wait(remaining)
        # Wait only once for a tab that doesn't come back
        _lost.pop(kind, None)
        for tab in _tabs.values():
            if tab.kind == kind and not tab.has_video:
                tab.last_played = 0.0
        return bool(_candidates(kind))


def _toggle_after_reload(kind, timeout):
    # A reloaded page starts playing by itself, so just toggling it could
    # undo what was asked for. Go for the opposite of before the reload.
    want = not _was_playing.pop(_kind(kind), True)
    deadline = time.monotonic() + AUTOPLAY
    while True:
        tabs = _candidates(kind)
        remaining = deadline - time.monotonic()
        if not tabs or tabs[0].playing or remaining <= 0:
            break
        _cond.wait(remaining)
    if tabs and tabs[0].playing == want:
        return True, {}, False
    return _try_tabs(kind, {"action": "toggle"}, timeout)


def _send(kind, command, timeout, reloaded=False):
    # Returns (handled, reply): reply is the dict the tab sent back.
    # reloaded: wait_if_loading just waited for the tab.
    toggle = command.get("action") == "toggle"
    with _cond:
        if reloaded and toggle:
            handled, reply, vanished = _toggle_after_reload(kind, timeout)
        else:
            handled, reply, vanished = _try_tabs(kind, command, timeout)
        if not handled and vanished:
            _lost[_kind(kind)] = time.monotonic()
            wait_if_loading(kind)
            # Back now, or already back while the old page was given time
            if toggle:
                handled, reply, _ = _toggle_after_reload(kind, timeout)
            else:
                handled, reply, _ = _try_tabs(kind, command, timeout)
        return handled, reply


def _try_tabs(kind, command, timeout):
    # Tries the best tab first; a tab that doesn't answer was closed or
    # reloaded (its last poll can linger on the server for a while), so
    # it's forgotten and the next tab is tried. Returns (handled, reply,
    # whether a tab vanished).
    vanished = False
    with _cond:
        for tab in _candidates(kind):
            if not any(t is tab for t in _tabs.values()):
                continue  # closed while an earlier one was tried
            command_id = next(_ids)
            # "volume" is always present so older extension versions, which
            # treat every command as a volume step, do nothing harmful
            tab.pending = {"id": command_id, "volume": 0, **command}
            _awaited.add(command_id)
            was_playing = tab.playing
            _cond.notify_all()

            deadline = time.monotonic() + timeout
            while command_id not in _results and any(t is tab for t in _tabs.values()):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                _cond.wait(remaining)

            _awaited.discard(command_id)
            # Don't let an unanswered command fire later
            if tab.pending and tab.pending["id"] == command_id:
                tab.pending = None

            if command_id not in _results:
                _forget(tab)
                gone = True
                if any(t.number > tab.number for t in _candidates(kind)):
                    # Left over from before a reload; the page itself is
                    # there under a newer id, so carry on with that
                    vanished = True
                    continue
            else:
                reply = _results.pop(command_id)
                gone = bool(reply.get("gone"))

            if gone:
                vanished = True
                _was_playing[_kind(kind)] = was_playing
                if command.get("action") == "toggle":
                    break  # don't start another tab because this one reloads
                continue

            if reply.get("done", True) is False:
                continue  # this tab couldn't do it (e.g. no video); try the next
            return True, reply, vanished

        return False, None, vanished


def change_volume(step, kind="music", timeout=1.5):
    """Ask the tab to move its volume by step (0-100 scale).
    Returns (handled, level): handled is False if no tab is connected or
    it didn't answer; level is the new volume."""
    if not is_connected(kind):
        return False, None
    handled, reply = _send(kind, {"action": "volume", "volume": step}, timeout)
    return handled, reply.get("level") if handled else None


def control(action, kind="music", timeout=1.5, reloaded=False):
    """Ask the tab to "toggle" play/pause, or go to the "next"/"previous"
    track or video. reloaded: what wait_if_loading returned just before.
    Returns True if a tab did it."""
    handled, _ = _send(kind, {"action": action}, timeout, reloaded)
    return handled


def _dropped(tab):
    # Its page or browser hung up. If it's only reloading, it's back soon.
    _lost[tab.kind] = time.monotonic()
    _was_playing[tab.kind] = tab.playing
    _forget(tab)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # no console in the built exe

    def _from_userscript(self):
        # Web pages can't send custom headers to another origin without a
        # CORS preflight (which this server never approves); the
        # extension and the userscript can. The Host check stops a site
        # that points its own address at this PC.
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return self.headers.get("X-SpotifyMouse") == "1" and host in ("127.0.0.1", "localhost")

    def _reply(self, status, body=b"", content_type="application/json"):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass  # the browser closed the tab or stopped the extension meanwhile

    def _hung_up(self):
        # Whether the browser closed this connection (page reloaded, tab or
        # browser closed, extension updated)
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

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
            tab.set_level(query.get("level", [None])[0])
            tab.seen(playing)
            tab.waiting_polls += 1
            command = None
            try:
                deadline = time.monotonic() + POLL_SECONDS
                while True:
                    if not any(t is tab for t in _tabs.values()):
                        break  # the page said it's gone
                    if self._hung_up():
                        if tab.waiting_polls == 1:
                            _dropped(tab)
                            _cond.notify_all()
                        return
                    if tab.pending is not None:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    _cond.wait(min(remaining, CHECK_SECONDS))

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

        list_at = _number(query.get("at", ["0"])[0])
        with _cond:
            hub = _hubs.setdefault(hub_id, {"polls": 0, "seen": time.monotonic()})
            present = set()
            for entry in listed:
                if isinstance(entry, dict) and entry.get("tab") is not None:
                    _hub_update(hub_id, entry)
                    present.add(str(entry["tab"]))
            # Tabs the browser no longer lists were closed, unless the
            # browser told us about them after making this list
            for key, tab in list(_tabs.items()):
                if tab.hub == hub_id and key[1] not in present and (not list_at or tab.at <= list_at):
                    del _tabs[key]

            hub["polls"] += 1
            hub["seen"] = time.monotonic()
            try:
                deadline = time.monotonic() + POLL_SECONDS
                while True:
                    if self._hung_up():
                        if hub["polls"] == 1:
                            for tab in [t for t in _tabs.values() if t.hub == hub_id]:
                                _dropped(tab)
                            _cond.notify_all()
                        return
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
                    _cond.wait(min(remaining, CHECK_SECONDS))
            finally:
                hub["polls"] -= 1
                hub["seen"] = time.monotonic()

        self._reply(200, json.dumps(command).encode() if command else b"")

    def do_POST(self):
        if not self._from_userscript():
            return self._reply(404)

        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= MAX_BODY:
                return self._reply(413)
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
                    _closed[key] = max(_closed.get(key, 0), _number(data.get("at")))
                    _answer(data)
                    _cond.notify_all()
                    return self._reply(200)
                if self.path not in ("/ytmusic/volume", "/ytmusic/state"):
                    return self._reply(404)
                if not _hub_update(hub_id, data) and self.path == "/ytmusic/state":
                    return self._reply(200)  # an old message about a closed tab
                if self.path == "/ytmusic/volume":  # the reply to a command
                    _answer(data)
                _cond.notify_all()
                return self._reply(200)

            # The userscript: each tab polls for itself
            if data.get("gone"):
                tab = _tabs.get((_kind(data.get("kind")), str(data.get("tab") or "")))
                if tab:
                    _dropped(tab)
                    _cond.notify_all()
                return self._reply(200)
            tab = _get_tab(data.get("kind"), data.get("tab"))
            if "video" in data:
                tab.has_video = bool(data["video"])
            tab.set_level(data.get("level"))
            if self.path == "/ytmusic/volume":  # the reply to any command
                tab.seen(bool(data["playing"]) if "playing" in data else None)
                _answer(data)
            elif self.path == "/ytmusic/state":
                tab.seen(bool(data.get("playing")))
            else:
                return self._reply(404)
            _cond.notify_all()

        self._reply(200)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, "reuse" would let two programs share the port and each
    # get some of the browser's messages
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        pass  # a browser that hung up halfway; nothing to do


def _open():
    server = _Server(("127.0.0.1", PORT), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _keep_trying():
    while True:
        time.sleep(5)
        try:
            _open()
            print("Browser bridge started")
            return
        except OSError:
            pass


def start():
    try:
        return _open()
    except OSError as e:
        # Often an older copy of the app that's still closing
        print("Browser bridge port is busy, trying again soon:", e)
        threading.Thread(target=_keep_trying, daemon=True).start()
        return None
