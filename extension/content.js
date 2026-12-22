(function () {
  'use strict';

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function send(method, path, body) {
    try {
      return await chrome.runtime.sendMessage({ method, path, body });
    } catch (e) {
      return null; // extension was reloaded or updated; page needs a reload
    }
  }

  function isPlaying() {
    const video = document.querySelector('video');
    return !!video && !video.paused;
  }

  // Extensions can't see the slider's JavaScript `value`, so move it the
  // way a keyboard user does: each arrow key moves it by 1, and YouTube
  // Music applies, unmutes and remembers the level. The level is read back
  // from the slider's aria-valuenow attribute.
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

      if (text === null || text === undefined) {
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

  // Tell SpotifyMouse right away when playback starts or stops, so it
  // knows whether scrolling should go to YouTube Music
  const reportState = () => send('POST', '/ytmusic/state', { playing: isPlaying() });
  document.addEventListener('play', reportState, true);
  document.addEventListener('pause', reportState, true);

  listen();
})();
