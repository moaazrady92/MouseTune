// ==UserScript==
// @name         MouseTune: YouTube Music and YouTube controls
// @namespace    https://github.com/moaazrady92/SpotifyMouse
// @version      1.5
// @description  Lets MouseTune play/pause, skip, seek and change the volume of YouTube Music and YouTube with your side mouse buttons.
// @match        https://music.youtube.com/*
// @match        https://www.youtube.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM.xmlHttpRequest
// @connect      127.0.0.1
// @connect      localhost
// @inject-into  content
// @run-at       document-idle
// @noframes
// @downloadURL  https://raw.githubusercontent.com/moaazrady92/MouseTune/master/browser/mousetune.user.js
// @updateURL    https://raw.githubusercontent.com/moaazrady92/MouseTune/master/browser/mousetune.user.js
// ==/UserScript==

// Same logic as browser/extension/content.js; only send() differs.
(function () {
  'use strict';

  // "music" on YouTube Music, "video" on YouTube, so MouseTune can control
  // a song and a video separately even when both play in one browser
  const KIND = location.hostname === 'music.youtube.com' ? 'music' : 'video';
  // Identifies this tab, so commands go to the tab that's playing
  const TAB = Math.random().toString(36).slice(2);

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // MouseTune's local server; it only listens on this PC
  const SERVER = 'http://127.0.0.1:47821';

  // Violentmonkey/Tampermonkey use GM_xmlhttpRequest; Greasemonkey 4 and
  // FireMonkey only have GM.xmlHttpRequest
  const request =
    typeof GM_xmlhttpRequest === 'function'
      ? GM_xmlhttpRequest
      : typeof GM !== 'undefined' && GM.xmlHttpRequest
        ? GM.xmlHttpRequest.bind(GM)
        : null;

  function send(method, path, body) {
    return new Promise((resolve) => {
      if (!request) return resolve(null);
      request({
        method,
        url: SERVER + path,
        headers: { 'X-SpotifyMouse': '1', 'Content-Type': 'application/json' },
        data: body ? JSON.stringify(body) : undefined,
        timeout: 30000,
        onload: (response) => resolve(response.status === 200 ? response.responseText : null),
        onerror: () => resolve(null),
        ontimeout: () => resolve(null),
      });
    });
  }

  function mainVideo() {
    if (KIND === 'music') return document.querySelector('video');
    // The watch page or Shorts player, not the previews that play on hover
    return document.querySelector('#movie_player video, #shorts-player video');
  }

  function isPlaying() {
    const video = mainVideo();
    return !!video && !video.paused && !video.ended;
  }

  // YouTube keeps an empty player around on pages without a video (the
  // home page, search); such tabs shouldn't get play/pause commands
  function hasVideo() {
    if (KIND === 'music') return true;
    if (/^\/(watch|shorts\/|live\/)/.test(location.pathname)) return true;
    // The miniplayer keeps a video going while browsing other pages
    const video = mainVideo();
    return !!video && (isPlaying() || (video.readyState > 0 && video.currentTime > 0));
  }

  function click(selector) {
    const button = document.querySelector(selector);
    if (!button) return false;
    button.click();
    return true;
  }

  // Extensions can't see the players' JavaScript, so move a volume slider
  // the way a keyboard user does. YouTube Music's slider moves by 1 per
  // arrow key; YouTube's player moves by 5. The level is read back from
  // the slider's aria-valuenow attribute.
  function pressArrows(target, step, perKey) {
    const key = step > 0 ? 'ArrowUp' : 'ArrowDown';
    const keyCode = step > 0 ? 38 : 40;
    const presses = Math.max(1, Math.round(Math.abs(step) / perKey));
    for (let i = 0; i < presses; i++) {
      target.dispatchEvent(
        new KeyboardEvent('keydown', { key, code: key, keyCode, which: keyCode, bubbles: true, composed: true })
      );
    }
  }

  const NEW_MUSIC_SLIDER = 'ytmusic-miniplayer slider-shape input[type="range"], [class*="VolumePopup"] input[type="range"]';

  // YouTube Music's newer player has an ordinary slider in a popup. Moving
  // it (rather than the video's volume) makes the level last across songs.
  function changeNewMusicVolume(step) {
    const video = mainVideo();
    if (!video) return null;
    const slider = document.querySelector(NEW_MUSIC_SLIDER);
    const before = slider ? Number(slider.value) : video.volume * 100;
    const level = Math.min(100, Math.max(0, Math.round(before + step)));
    if (slider) {
      slider.value = String(level);
      slider.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
      slider.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    } else {
      video.volume = level / 100;
    }
    if (step > 0) video.muted = false;
    return level;
  }

  // What the player's own volume slider says (0-100), 0 when muted
  function volumeLevel() {
    const video = mainVideo();
    if (!video) return null;
    if (video.muted) return 0;
    const slider = document.querySelector(
      KIND === 'music' ? 'ytmusic-player-bar #volume-slider' : '#movie_player .ytp-volume-panel'
    );
    const popup = KIND === 'music' && !slider && document.querySelector(NEW_MUSIC_SLIDER);
    const value = slider ? slider.getAttribute('aria-valuenow') : popup ? popup.value : null;
    // Without a slider, the video's volume (YouTube may lower that a bit
    // for loud videos, so the slider is the better answer)
    return Math.round(value === null || value === '' || isNaN(value) ? video.volume * 100 : Number(value));
  }

  async function changeVolume(step) {
    if (!step) return null;

    if (KIND === 'music') {
      const slider = document.querySelector('ytmusic-player-bar #volume-slider');
      if (!slider) return changeNewMusicVolume(step);
      pressArrows(slider, step, 1); // the slider updates right away
      const level = Number(slider.getAttribute('aria-valuenow'));
      return Number.isFinite(level) ? level : null;
    }

    const player = document.querySelector('#movie_player, #shorts-player');
    const video = mainVideo();
    if (!player || !video) return null;
    const before = video.volume;
    pressArrows(player, step, 5);
    if (video.volume === before && !(step > 0 && before >= 1) && !(step < 0 && before <= 0)) {
      // The player ignored the keys; set the video's volume directly
      video.volume = Math.min(1, Math.max(0, before + step / 100));
      if (step > 0) video.muted = false;
    }
    return volumeLevel();
  }

  function togglePlay() {
    // The player's own page follows the video element's play/pause
    const video = mainVideo();
    if (!video) return KIND === 'music' && click('ytmusic-player-bar #play-pause-button, .ytmusicPlayerControlsPlayPauseButton button');
    if (!hasVideo()) return false;
    if (video.paused) video.play().catch(() => {});
    else video.pause();
    return true;
  }

  function next() {
    if (KIND === 'music') return click('ytmusic-player-bar .next-button, .ytmusicPlayerControlsNextButton button');
    return click('#movie_player .ytp-next-button');
  }

  function previous() {
    if (KIND === 'music') return click('ytmusic-player-bar .previous-button, .ytmusicPlayerControlsPreviousButton button');
    const prev = document.querySelector('#movie_player .ytp-prev-button');
    if (prev && prev.offsetParent !== null) {
      prev.click(); // in a playlist
      return true;
    }
    const video = mainVideo();
    if (!video) return false;
    video.currentTime = 0; // otherwise start the video over
    return true;
  }

  function seek(seconds) {
    // Jump forwards or back in the song or video
    const video = mainVideo();
    if (!video || !hasVideo() || !Number.isFinite(video.duration)) return { done: false };
    video.currentTime = Math.min(Math.max(0, video.currentTime + Number(seconds || 0)), video.duration - 0.5);
    return { done: true, position: video.currentTime, duration: video.duration };
  }

  async function run(command) {
    switch (command.action || 'volume') {
      case 'volume':
        return { level: await changeVolume(command.volume) };
      case 'toggle':
        return { done: togglePlay() };
      case 'next':
        return { done: next() };
      case 'previous':
        return { done: previous() };
      case 'seek':
        return seek(command.seconds);
      default:
        return { done: false };
    }
  }

  async function listen() {
    for (;;) {
      // Pages without a video don't hold a connection open: browsers allow
      // only a few to one address, and other tabs need them
      if (!hasVideo()) {
        await sleep(2000);
        continue;
      }
      const text = await send('GET', `/ytmusic/next?kind=${KIND}&tab=${TAB}&playing=${isPlaying() ? 1 : 0}&video=1&level=${volumeLevel() ?? ''}`);

      if (text === null || text === undefined) {
        await sleep(5000); // MouseTune isn't running; try again later
        continue;
      }
      if (!text) continue; // no command this round

      let command;
      try {
        command = JSON.parse(text);
      } catch (e) {
        continue;
      }
      // No timers before replying: browsers slow timers in background
      // tabs (where YouTube Music usually is) to once a second or less
      const result = await run(command);
      send('POST', '/ytmusic/volume', { id: command.id, kind: KIND, tab: TAB, playing: isPlaying(), video: hasVideo(), level: volumeLevel(), ...result });
    }
  }

  // Tell MouseTune right away when playback starts or stops
  let leaving = false;
  const reportState = () =>
    leaving || send('POST', '/ytmusic/state', { kind: KIND, tab: TAB, playing: isPlaying(), video: hasVideo(), level: volumeLevel() });
  for (const event of ['play', 'playing', 'pause', 'ended', 'loadeddata', 'emptied']) {
    document.addEventListener(event, reportState, true);
  }
  // The volume can also be changed on the page. Dragging the slider gives
  // many of these at once, so wait for it to settle a little.
  let volumeTimer = 0;
  document.addEventListener('volumechange', () => {
    clearTimeout(volumeTimer);
    volumeTimer = setTimeout(reportState, 100);
  }, true);
  document.addEventListener('yt-navigate-finish', reportState);
  // ...and when this page closes or reloads, so no command is sent to it
  window.addEventListener('pagehide', () => {
    leaving = true;
    send('POST', '/ytmusic/state', { kind: KIND, tab: TAB, gone: true });
  });
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted) return;
    leaving = false; // back again, through the Back button
    reportState();
  });

  listen();
})();
