<p align="center">
  <img src="docs/banner.png" alt="MouseTune: your music and videos, on your mouse's side buttons" width="100%">
</p>

<p align="center">
  <a href="https://github.com/moaazrady92/MouseTune/releases/latest/download/MouseTune.exe"><img src="https://img.shields.io/badge/Download-MouseTune.exe-1db954?style=for-the-badge" alt="Download MouseTune.exe" height="44"></a>
</p>

<p align="center">
  Free, for Windows 11 (Windows 10 should work too). Nothing to install, just run it.
</p>

Skip a song, pause a video or turn down the music without leaving your game, tab or document. MouseTune puts it all on the side buttons and wheel of your mouse.

## The controls

<p align="center">
  <img src="docs/controls.svg" alt="All the mouse controls, also listed in the table below" width="820">
</p>

| Do this | To get this |
| --- | --- |
| **Click Mouse 5** (front side button) | Play / pause |
| **Hold Mouse 4** (back side button) | Next song or video. Opens Spotify if nothing is playing |
| **Hold the wheel** | Previous song or video |
| **Hold Mouse 4 or 5 + scroll** | Volume of the player, not the whole PC |
| **Mouse 4 + Mouse 5 together** | Switch between controlling music and video |

In a browser, a quick click of Mouse 4 still goes Back. A quick click of Mouse 5 goes Forward as well as playing or pausing; hold it a moment to only play or pause.

## Why you'll like it

- 🎵 **Works with what you already use.** Spotify, YouTube Music, YouTube and other players that Windows can see.
- 🎬 **Music and videos apart.** A song and a video playing at once? Press both side buttons to choose which one the mouse controls.
- 🎮 **Made for gaming.** It never takes focus, so it won't minimise a fullscreen game, and games still get your side buttons.
- 🔊 **Turns down the player, not the whole PC.** Your game and your friends stay as loud as they were.
- 🪟 **A widget that keeps out of the way.** Song, cover, progress, the player's volume, clock and battery. Clicks go straight through it, and it fades when your cursor is over it.

## Get started

1. **[Download MouseTune.exe](https://github.com/moaazrady92/MouseTune/releases/latest/download/MouseTune.exe)** and run it. It appears in the tray, next to the clock.
2. Play something, then click the front side button to pause it.
3. Using YouTube or YouTube Music? Add the [browser helper](#youtube-and-youtube-music) below.

> [!NOTE]
> Windows may say it "protected your PC", because the app isn't signed with a paid certificate. Choose **More info → Run anyway**, or [build it yourself](#build-it-yourself).

MouseTune starts with Windows. You can turn that off in Settings.

## YouTube and YouTube Music

Browsers can show Windows just one player for all their tabs. This small helper lets MouseTune tell your song from your video, and move each one's own volume. **Without it, pressing both side buttons can't switch between a song and a video in the same browser.** Pick one:

| Browser | What to do |
| --- | --- |
| **Chrome, Edge** and browsers based on Chrome | Download [the extension](https://github.com/moaazrady92/MouseTune/releases/latest/download/MouseTune-extension.zip) and unzip it. On your browser's extensions page, turn on **Developer mode**, choose **Load unpacked** and pick the folder. |
| **Firefox, Zen** | Install [Violentmonkey](https://violentmonkey.github.io/). Then right-click MouseTune's tray icon, choose **Install Browser Script**, and reload your YouTube tabs. If you have an older MouseTune add-on, remove it. |

The helper talks only to MouseTune on your own PC.

## Settings

<img src="docs/settings.png" alt="The Settings window" width="250" align="right">

Double-click the tray icon to change:

- how much one scroll changes the volume
- how long a hold is
- which corner the widget sits in, and what it shows
- what happens during games
- whether MouseTune starts with Windows

**Something not working?** Errors are saved in `%APPDATA%\SpotifyMouse\log.txt` (the app's earlier name). [Open an issue](https://github.com/moaazrady92/MouseTune/issues) and paste the last lines.

**Privacy.** No account and no tracking. If a player doesn't provide a cover, MouseTune looks it up on Deezer by song and artist name.

<br clear="right">

## Build it yourself

You need Python 3.11 or newer.

```bash
pip install -r requirements.txt
python run.py                    # run it
pyinstaller MouseTune.spec       # or build dist/MouseTune.exe
```

<details>
<summary><b>How the code is organised</b></summary>

```
run.py               starts the app
mousetune/
  app.py             tray icon and start-up
  mouse.py           listens to the mouse and runs commands
  gestures.py        tells clicks, holds and scrolls apart
  players/           Spotify, browser tabs, Windows players, volume, covers
  ui/                the widget and the Settings window
browser/
  extension/         for Chrome, Edge and Firefox
  mousetune.user.js  the same as a userscript
docs/                images on this page
```

</details>
