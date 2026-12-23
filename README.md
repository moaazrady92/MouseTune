# MouseTune

A lightweight Windows app that controls your music and videos with your mouse's side buttons and shows a floating "Now Playing" widget with album art. (It used to be called SpotifyMouse.)

Works with any player Windows knows about — Spotify, YouTube Music or anything else in a browser, and other media apps. Commands go to whatever is playing.

## Features

Quick taps of the side buttons still go Back and Forward in your browser. Holding or scrolling controls the media:

| Mouse | Does |
| --- | --- |
| Tap Mouse 4 / Mouse 5 | Back / Forward, as usual |
| Hold Mouse 5 | Play / pause (opens Spotify if nothing is playing) |
| Hold Mouse 4 | Next |
| Hold the wheel | Previous |
| Mouse 5 + scroll | Volume of the playing app only, not the whole PC |
| Mouse 4 + scroll | Seek, 10 seconds per notch |
| Mouse 4 + Mouse 5 | Switch between controlling the music and the video |

- **Music and video apart**: with the browser extension, a YouTube Music song and a YouTube video playing in the same browser are controlled separately
- **Works in games**: never takes focus, so it doesn't minimise a fullscreen game; games keep getting the side buttons
- **Settings**: right-click the tray icon, or double-click it
- **Floating widget** — Shows the song, artist, album art, progress, clock and battery
- **System tray icon** — Show/hide widget, exit app
- **Starts with Windows** — the exe adds itself to startup on first run; untick "Start with Windows" in the tray menu to turn it off
- Album art background color dynamically matches album cover

## Installation

1. Build `MouseTune.exe` (see [Building from Source](#building-from-source))
2. Run it — no installation needed
3. Spotify is found by itself, including the Microsoft Store version

### YouTube and YouTube Music

Nothing outside the browser can reach a web page's own player, so add one of these:

- **The MouseTune Volume Bridge extension** (in `extension/`, for Chrome, Edge, Firefox, Zen and other browsers based on them), or
- **The userscript**: install [Violentmonkey](https://violentmonkey.github.io/), then right-click the tray icon and choose **Install Browser Script (YouTube, YouTube Music)**. Reload open YouTube tabs afterwards.

Both talk only to MouseTune on your own PC (`127.0.0.1`). Without them the app sees the browser as one player, so it can't tell a song from a video in it, and volume changes the whole browser.

### If something goes wrong

Errors are written to `%APPDATA%\SpotifyMouse\log.txt` (the folder kept the app's earlier name).
## Building from Source

```bash
pip install -r requirements.txt
pyinstaller spotify_mouse.spec
```

The exe will be in `dist/MouseTune.exe`.

## Tech Stack

- **Python 3.13** + **PyQt6** (GUI)
- **pynput** (mouse listener)
- **Windows media session API** via `winrt` (detects and controls any player)
- **pywin32** (single-instance guard)
- **Deezer API** (album art fallback)

