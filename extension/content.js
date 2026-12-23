(function () {
  'use strict';

  // "music" on YouTube Music, "video" on YouTube, so MouseTune can control
  // a song and a video separately even when both play in one browser
  const KIND = location.hostname === 'music.youtube.com' ? 'music' : 'video';
  // Identifies this tab, so commands go to the tab that's playing
  const TAB = Math.random().toString(36).slice(2);

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function send(method, path, body) {
    try {
      return await chrome.runtime.sendMessage({ method, path, body });
    } catch (e) {
      return null; // extension was reloaded or updated; page needs a reload
    }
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
      const text = await send('GET', `/ytmusic/next?kind=${KIND}&tab=${TAB}&playing=${isPlaying() ? 1 : 0}`);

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
      send('POST', '/ytmusic/volume', { id: command.id, kind: KIND, tab: TAB, playing: isPlaying(), ...result });
    }
  }

  // Tell MouseTune right away when playback starts or stops
  const reportState = () => send('POST', '/ytmusic/state', { kind: KIND, tab: TAB, playing: isPlaying() });
  document.addEventListener('play', reportState, true);
  document.addEventListener('pause', reportState, true);

  listen();
})();
