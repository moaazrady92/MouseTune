// ==UserScript==
// @name         SpotifyMouse: YouTube Music volume
// @namespace    https://github.com/moaazrady92/SpotifyMouse
// @version      1.1
// @description  Lets SpotifyMouse move YouTube Music's own volume slider when you scroll while holding a side mouse button.
// @match        https://music.youtube.com/*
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

(function () {
  'use strict';

  // SpotifyMouse's local server; it only listens on this PC
  const SERVER = 'http://127.0.0.1:47821';

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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

  function isPlaying() {
    const video = document.querySelector('video');
    return !!video && !video.paused;
  }

  // Userscript managers run this script in a sandbox (always in Firefox/Zen,
  // and in Chrome's MV3 extensions), where the slider's JavaScript `value`
  // property isn't visible. So drive the slider like a keyboard user does:
  // each arrow key moves it by 1 and YouTube Music applies, unmutes and
  // remembers the level. The level is read back from its aria-valuenow
  // attribute, which the sandbox can see.
  async function changeVolume(step) {
    const slider = document.querySelector('ytmusic-player-bar #volume-slider');
    if (!slider) return null;

    const key = step > 0 ? 'ArrowUp' : 'ArrowDown';
    const keyCode = step > 0 ? 38 : 40;
    for (let i = 0; i < Math.abs(Math.round(step)); i++) {
      slider.dispatchEvent(
        new KeyboardEvent('keydown', { key, code: key, keyCode, which: keyCode, bubbles: true, composed: true })
      );
    }

    await sleep(30);
    const level = Number(slider.getAttribute('aria-valuenow'));
    return Number.isFinite(level) ? level : null;
  }

  async function listen() {
    for (;;) {
      const text = await send('GET', '/ytmusic/next?playing=' + (isPlaying() ? 1 : 0));

      if (text === null) {
        await sleep(5000); // SpotifyMouse isn't running; try again later
        continue;
      }
      if (!text) continue; // no command this round

      let command;
      try {
        command = JSON.parse(text);
      } catch (e) {
        continue;
      }
      const level = await changeVolume(command.volume);
      send('POST', '/ytmusic/volume', { id: command.id, level });
    }
  }

  // Let SpotifyMouse know right away when playback starts or stops, so
  // it knows whether scrolling should go to YouTube Music
  const reportState = () => send('POST', '/ytmusic/state', { playing: isPlaying() });
  document.addEventListener('play', reportState, true);
  document.addEventListener('pause', reportState, true);

  listen();
})();
