import asyncio
import datetime
import threading
import time

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as SessionManager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

from mousetune import settings
from mousetune.players import browser_bridge

# Windows' media session API sees every player that shows up in the
# volume flyout: Spotify, browsers (YouTube Music, etc.), media apps.
# Controlling the session directly works no matter which app Windows
# would otherwise send the media keys to.

_manager = None
_manager_lock = threading.Lock()

# A player that hangs must not hang the mouse controls or the widget
TIMEOUT = 3

_threads = threading.local()


def _run(coroutine):
    # Runs on this thread's own event loop, kept for the next call (setting
    # one up each time is slow)
    global _manager
    loop = getattr(_threads, "loop", None)
    if loop is None:
        loop = _threads.loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(asyncio.wait_for(coroutine, TIMEOUT))
    except (OSError, asyncio.TimeoutError):
        # Windows' media service may have restarted: connect afresh next time
        with _manager_lock:
            _manager = None
        raise

# The player we last controlled, so pressing play again resumes the
# same thing that was just paused
_last_source = None

# What the mouse controls: "music" (Spotify, YouTube Music) or "video"
# (YouTube and every other player). Switched by pressing both side
# buttons together.
MODES = ("music", "video")
_mode = settings.get("mode") if settings.get("remember_mode") else "music"


def get_mode():
    return _mode


def set_mode(mode):
    global _mode
    if mode in MODES:
        _mode = mode
        settings.set("mode", mode)


def toggle_mode():
    set_mode("video" if _mode == "music" else "music")
    return _mode


# Per player and title: [whether the cover is square, when the title first
# showed up, whether that's final]. Reading a cover takes a moment.
_square_covers = {}

# Players can change the title first and the cover a moment later, so don't
# settle on an answer before this many seconds
COVER_SETTLES = 4


async def _has_square_cover(session, props):
    # Songs come with square album covers (YouTube Music's are 544x544);
    # videos with wide thumbnails. Browsers without the extension (Zen,
    # Firefox) give nothing else to tell a YouTube Music song from a video.
    key = (session.source_app_user_model_id, props.title, props.artist)
    now = time.monotonic()
    known = _square_covers.get(key)
    if known is None or not known[2]:
        square = None
        try:
            if props.thumbnail:
                stream = await props.thumbnail.open_read_async()
                buffer = Buffer(stream.size)
                await stream.read_async(buffer, stream.size, InputStreamOptions.READ_AHEAD)
                width, height = _image_size(bytes(buffer))
                if width:
                    square = abs(width - height) <= 0.03 * max(width, height)
        except Exception:
            pass
        first_seen = known[1] if known else now
        if known is None and len(_square_covers) > 200:
            _square_covers.clear()
        final = square is not None and now - first_seen >= COVER_SETTLES
        known = _square_covers[key] = [bool(square), first_seen, final]
    return known[0]


def _image_size(data):
    # Width and height of a PNG or JPEG, without decoding it
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            length = int.from_bytes(data[i + 2:i + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            i += 2 + length
    return 0, 0


async def _kind(session):
    # Spotify is always music. A browser is one player to Windows however
    # many tabs it has. It counts as music when what it plays has an album
    # (the Spotify web player, Deezer, Apple Music give one; YouTube and
    # YouTube Music don't) or a square cover (YouTube Music), or while a
    # YouTube Music tab is the one playing in it, which only the extension
    # can tell.
    if "spotify" in session.source_app_user_model_id.lower():
        return "music"
    try:
        props = await session.try_get_media_properties_async()
        if props and props.album_title:
            return "music"
        if props and props.title and await _has_square_cover(session, props):
            return "music"
    except Exception:
        pass
    if browser_bridge.is_active("music") and not browser_bridge.is_active("video"):
        return "music"
    return "video"


async def _get_manager():
    global _manager
    with _manager_lock:
        manager = _manager
    if manager is None:
        manager = await SessionManager.request_async()
        with _manager_lock:
            _manager = manager
    return manager


def _is_playing(session):
    status = session.get_playback_info().playback_status
    return status == PlaybackStatus.PLAYING


def _find(sessions, source):
    for session in sessions:
        if source and session.source_app_user_model_id == source:
            return session
    return None


async def _pick_session(source=None, any_kind=False):
    manager = await _get_manager()
    sessions = list(manager.get_sessions())

    if source:
        return _find(sessions, source)

    if not any_kind:
        sessions = [s for s in sessions if await _kind(s) == _mode]

    if not sessions:
        return None

    current = manager.get_current_session()
    current_source = current.source_app_user_model_id if current else None

    # Something playing wins; among several, prefer the one we last
    # controlled, then the one Windows considers current
    playing = [s for s in sessions if _is_playing(s)]
    candidates = playing or sessions

    return (
        _find(candidates, _last_source)
        or _find(candidates, current_source)
        or candidates[0]
    )


async def _control(action, any_kind=False):
    # Returns None if there's no player, else whether it accepted
    global _last_source

    session = await _pick_session(any_kind=any_kind)
    if not session:
        return None

    _last_source = session.source_app_user_model_id
    return bool(await getattr(session, action)())


def has_session(any_kind=False):
    # any_kind: any player at all, not just one for the current mode
    return _run(_pick_session(any_kind=any_kind)) is not None


def is_target_playing():
    session = _run(_pick_session())
    return bool(session) and _is_playing(session)


def get_target_source(any_kind=False):
    # The player that play/pause/skip would control right now
    session = _run(_pick_session(any_kind=any_kind))
    return session.source_app_user_model_id if session else None


def toggle_play_pause(any_kind=False):
    return _run(_control("try_toggle_play_pause_async", any_kind))


def skip_next(any_kind=False):
    return _run(_control("try_skip_next_async", any_kind))


def skip_previous(any_kind=False):
    return _run(_control("try_skip_previous_async", any_kind))


async def _now_playing():
    # Show what the mouse controls; with nothing of the current mode
    # around, it controls whatever plays, so show that
    session = await _pick_session() or await _pick_session(any_kind=True)

    if not session or not _is_playing(session):
        return None

    props = await session.try_get_media_properties_async()

    if not props or not props.title:
        return None

    position, duration = _timeline(session)
    return {
        "title": props.title,
        "artist": props.artist or props.album_artist or "",
        "source": session.source_app_user_model_id,
        # How far in (seconds) and how long; duration 0 if the player
        # doesn't say. The position is as of "time" (time.monotonic()).
        "position": position,
        "duration": duration,
        "time": time.monotonic(),
    }


def _timeline(session):
    try:
        timeline = session.get_timeline_properties()
        start = timeline.start_time.total_seconds()
        duration = timeline.end_time.total_seconds() - start
        position = timeline.position.total_seconds() - start
        # Players report the position as of their last update; add the
        # time since, while it plays
        updated = timeline.last_updated_time
        if _is_playing(session) and updated and updated.year > 1601:
            elapsed = (datetime.datetime.now(datetime.timezone.utc) - updated).total_seconds()
            if 0 < elapsed < 24 * 3600:
                rate = session.get_playback_info().playback_rate
                position += elapsed * (1.0 if rate is None or rate <= 0 else rate)
    except Exception:
        return 0.0, 0.0
    if duration <= 0 or duration > 24 * 3600:
        return 0.0, 0.0
    return min(max(position, 0.0), duration), duration


def get_now_playing():
    return _run(_now_playing())


# Where the last seek went, per player: players take a moment to report
# a new position, so quick scrolls build on this instead
_last_seek = {}


async def _seek(seconds):
    global _last_source
    session = await _pick_session() or await _pick_session(any_kind=True)
    if not session:
        return None
    position, duration = _timeline(session)
    if duration <= 0:
        return None  # the player doesn't say how long it is

    source = session.source_app_user_model_id
    previous = _last_seek.get(source)
    if previous and time.monotonic() - previous[1] < 3:
        target, at = previous
        position = target + ((time.monotonic() - at) if _is_playing(session) else 0)
    target = min(max(position + seconds, 0.0), max(duration - 1, 0.0))

    start = session.get_timeline_properties().start_time.total_seconds()
    ticks = int((start + target) * 10_000_000)  # 100 ns units
    if not await session.try_change_playback_position_async(ticks):
        return None
    _last_seek[source] = (target, time.monotonic())
    _last_source = source
    return target, duration


def seek(seconds):
    """Jump forwards (or back, if negative) in what the mouse controls.
    Returns (position, duration) in seconds, or None if it can't."""
    return _run(_seek(seconds))


async def _thumbnail(source):
    session = await _pick_session(source)
    if not session:
        return b""

    props = await session.try_get_media_properties_async()
    if not props or not props.thumbnail:
        return b""

    stream = await props.thumbnail.open_read_async()
    buffer = Buffer(stream.size)
    await stream.read_async(buffer, stream.size, InputStreamOptions.READ_AHEAD)
    return bytes(buffer)


def get_thumbnail(source):
    return _run(_thumbnail(source))


def get_current_song():
    # Whatever is playing (see get_now_playing), or None if that can't be read
    try:
        return get_now_playing()
    except Exception as e:
        print("Now playing error:", repr(e))
        return None
