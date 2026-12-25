(function () {
  'use strict';

  // A page can be given this script twice: by the browser, and by the
  // background when the extension is installed while the page loads. Two
  // copies would do every command twice. (A copy left over from before an
  // update no longer has a working connection, so it doesn't count.)
  if (globalThis.mouseTuneIsRunning?.()) return;
  const runtime = chrome.runtime;
  globalThis.mouseTuneIsRunning = () => {
    try {
      return !!runtime.id;
    } catch (e) {
      return false;
    }
  };

  // "music" on YouTube Music, "video" on YouTube, so MouseTune can control
  // a song and a video separately even when both play in one browser
  const KIND = location.hostname === 'music.youtube.com' ? 'music' : 'video';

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

  const state = () => ({ kind: KIND, playing: isPlaying(), video: hasVideo(), level: volumeLevel() });

  // The extension's background holds the one connection to MouseTune and
  // passes commands on to this page
  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.type === 'getState') {
      sendResponse(state());
    } else if (message.type === 'command') {
      // No timers before replying: browsers slow timers in background
      // tabs (where YouTube Music usually is) to once a second or less
      run(message.command).then((result) => sendResponse({ ...state(), ...result }));
      return true; // reply asynchronously
    }
  });

  // Tell MouseTune right away when playback starts or stops, or a video
  // loads or goes away
  const reportState = () => {
    try {
      chrome.runtime.sendMessage({ type: 'state', ...state() }).catch(() => {});
    } catch (e) {
      // the extension was updated; this page needs a reload
    }
  };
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
  // YouTube changes pages without reloading
  document.addEventListener('yt-navigate-finish', reportState);
  reportState();
  // Now and then too, in case the background was asleep and missed one
  setInterval(reportState, 25000);
})();
