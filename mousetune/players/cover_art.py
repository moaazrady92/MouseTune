import io

import requests
from PIL import Image
from PyQt6.QtGui import QColor, QImage

from mousetune.players.media_session import get_thumbnail

# The song's cover: from the player itself, or else looked up on Deezer

DEFAULT_COLOR = QColor(20, 20, 20)
MAX_SIDE = 360  # pixels; enough for the widget on a 400% display


def get_album_art_url(song_title, artist):
    try:
        r = requests.get(
            "https://api.deezer.com/search",
            params={
                "q": f"{artist} {song_title}",
                "limit": 1
            },
            timeout=3
        )
        data = r.json()
        results = data.get("data", [])

        if results:
            return results[0]["album"]["cover_xl"]

    except Exception as e:
        print("Deezer error:", e)

    return None


def decode_cover(data):
    # (QImage, average color), or (None, DEFAULT_COLOR) if it isn't a picture.
    # Pillow lets the other threads run meanwhile, Qt doesn't: a big cover
    # would hold up the mouse.
    try:
        picture = Image.open(io.BytesIO(data))
        side = MAX_SIDE
        picture.draft("RGB", (side, side))  # JPEGs can be read smaller right away
        picture = picture.convert("RGB")
        picture.thumbnail((side * 2, side * 2))
        color = QColor(*picture.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)))
        image = QImage(picture.tobytes(), picture.width, picture.height, picture.width * 3, QImage.Format.Format_RGB888)
        return image.copy(), color  # a copy that owns its pixels
    except Exception:
        return None, DEFAULT_COLOR


def fetch_art(title, artist, source):
    # (the cover as a QImage, None if there isn't one; its dominant color).
    # Slow: not for the GUI thread.
    data = b""

    # Prefer the cover the player itself reports (works for browsers too)
    try:
        data = get_thumbnail(source)
    except Exception as e:
        print("Thumbnail error:", repr(e))

    try:
        if not data and artist:
            url = get_album_art_url(title, artist)
            if url:
                data = requests.get(url, timeout=5).content
    except Exception as e:
        print("Art fetch error:", repr(e))

    return decode_cover(data) if data else (None, DEFAULT_COLOR)
