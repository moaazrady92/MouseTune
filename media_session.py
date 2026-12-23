import asyncio
import threading

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as SessionManager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

import ytmusic_bridge

# Windows' media session API sees every player that shows up in the
# volume flyout: Spotify, browsers (YouTube Music, etc.), media apps.
# Controlling the session directly works no matter which app Windows
# would otherwise send the media keys to.

_manager = None
_manager_lock = threading.Lock()

# The player we last controlled, so pressing play again resumes the
# same thing that was just paused
_last_source = None

# What the mouse controls: "music" (Spotify, YouTube Music) or "video"
# (YouTube and every other player). Switched by pressing both
# side buttons (Mouse 4 + Mouse 5) together.
MODES = ("music", "video")
_mode = "music"


def get_mode():
    return _mode


def set_mode(mode):
    global _mode
    if mode in MODES:
        _mode = mode


def toggle_mode():
    set_mode("video" if _mode == "music" else "music")
    return _mode


async def _kind(session):
    # Spotify is always music. A browser is one player to Windows however
    # many tabs it has. It counts as music when what it plays has an album
    # (the Spotify web player, Deezer, Apple Music give one; YouTube and
    # YouTube Music don't), or while a YouTube Music tab is the one playing
    # in it, which only the extension can tell.
    if "spotify" in session.source_app_user_model_id.lower():
        return "music"
    try:
        props = await session.try_get_media_properties_async()
        if props and props.album_title:
            return "music"
    except Exception:
        pass
    if ytmusic_bridge.is_active("music") and not ytmusic_bridge.is_active("video"):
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
    return asyncio.run(_pick_session(any_kind=any_kind)) is not None


def is_target_playing():
    session = asyncio.run(_pick_session())
    return bool(session) and _is_playing(session)


def get_target_source(any_kind=False):
    # The player that play/pause/skip would control right now
    session = asyncio.run(_pick_session(any_kind=any_kind))
    return session.source_app_user_model_id if session else None


def toggle_play_pause(any_kind=False):
    return asyncio.run(_control("try_toggle_play_pause_async", any_kind))


def skip_next(any_kind=False):
    return asyncio.run(_control("try_skip_next_async", any_kind))


def skip_previous(any_kind=False):
    return asyncio.run(_control("try_skip_previous_async", any_kind))


async def _now_playing():
    # Show what the mouse controls; with nothing of the current mode
    # around, it controls whatever plays, so show that
    session = await _pick_session() or await _pick_session(any_kind=True)

    if not session or not _is_playing(session):
        return None

    props = await session.try_get_media_properties_async()

    if not props or not props.title:
        return None

    return {
        "title": props.title,
        "artist": props.artist or props.album_artist or "",
        "source": session.source_app_user_model_id,
    }


def get_now_playing():
    return asyncio.run(_now_playing())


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
    return asyncio.run(_thumbnail(source))
