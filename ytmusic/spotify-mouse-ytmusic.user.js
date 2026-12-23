// ==UserScript==
// @name         SpotifyMouse: YouTube Music and YouTube controls
// @namespace    https://github.com/moaazrady92/SpotifyMouse
// @version      1.3
// @description  Lets SpotifyMouse play/pause, skip and change the volume of YouTube Music and YouTube with your side mouse buttons.
// @match        https://music.youtube.com/*
// @match        https://www.youtube.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM.xmlHttpRequest
// @connect      127.0.0.1
// @connect      localhost
// @inject-into  content
// @run-at       document-idle
// @noframes
// @downloadURL  https://raw.githubusercontent.com/moaazrady92/SpotifyMouse/master/ytmusic/spotify-mouse-ytmusic.user.js
// @updateURL    https://raw.githubusercontent.com/moaazrady92/SpotifyMouse/master/ytmusic/spotify-mouse-ytmusic.user.js
// ==/UserScript==

// Same logic as extension/content.js; only send() differs.
(function () {
  'use strict';

  // "music" on YouTube Music, "video" on YouTube, so MouseTune can control
  // a song and a video separately even when both play in one browser
  const KIND = location.hostname === 'music.youtube.com' ? 'music' : 'video';
  // Identifies this tab, so commands go to the tab that's playing
  const TAB = Math.random().toString(36).slice(2);

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // SpotifyMouse's local server; it only listens on this PC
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

  async function changeVolume(step) {
    if (!step) return null;

    if (KIND === 'music') {
      const slider = document.querySelector('ytmusic-player-bar #volume-slider');
      if (!slider) return null;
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
    return Math.round((video.muted ? 0 : video.volume) * 100);
  }

  function togglePlay() {
    // The player's own page follows the video element's play/pause
    const video = mainVideo();
    if (!video) return KIND === 'music' && click('ytmusic-player-bar #play-pause-button');
    if (!hasVideo()) return false;
    if (video.paused) video.play().catch(() => {});
    else video.pause();
    return true;
  }

  function next() {
    if (KIND === 'music') return click('ytmusic-player-bar .next-button');
    return click('#movie_player .ytp-next-button');
  }

  function previous() {
    if (KIND === 'music') return click('ytmusic-player-bar .previous-button');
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
      const text = await send('GET', `/ytmusic/next?kind=${KIND}&tab=${TAB}&playing=${isPlaying() ? 1 : 0}&video=1`);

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
      send('POST', '/ytmusic/volume', { id: command.id, kind: KIND, tab: TAB, playing: isPlaying(), video: hasVideo(), ...result });
    }
  }

  // Tell MouseTune right away when playback starts or stops
  const reportState = () =>
    send('POST', '/ytmusic/state', { kind: KIND, tab: TAB, playing: isPlaying(), video: hasVideo() });
  for (const event of ['play', 'playing', 'pause', 'ended', 'loadeddata', 'emptied']) {
    document.addEventListener(event, reportState, true);
  }
  document.addEventListener('yt-navigate-finish', reportState);

  listen();
})();
