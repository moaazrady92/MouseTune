// Talks to the MouseTune app on this PC. YouTube pages can't call
// 127.0.0.1 themselves, but the extension's background can.
//
// The background keeps ONE connection to the app for all tabs and passes
// commands on to the right tab. (Browsers allow only 6 connections to one
// address, so with a connection per tab, a few YouTube tabs would block
// each other.)
const SERVER = 'http://127.0.0.1:47821';
const PAGES = ['https://music.youtube.com/*', 'https://www.youtube.com/*'];
// Tells this browser apart from others running the extension
const HUB = Math.random().toString(36).slice(2);

// Browser tab id -> { kind, playing, video } as each page last reported
const tabs = new Map();

async function send(method, path, body) {
  try {
    const response = await fetch(SERVER + path, {
      method,
      headers: { 'X-SpotifyMouse': '1', 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
    return response.ok ? await response.text() : null;
  } catch (e) {
    return null; // MouseTune isn't running
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function tabList() {
  return [...tabs].map(([id, state]) => ({ tab: String(id), ...state }));
}

function report(id) {
  const state = tabs.get(id);
  send('POST', '/ytmusic/state', state ? { tab: String(id), hub: HUB, ...state } : { tab: String(id), hub: HUB, gone: true });
}

async function runInTab(command) {
  const id = Number(command.tab);
  try {
    const reply = await chrome.tabs.sendMessage(id, { type: 'command', command }, { frameId: 0 });
    if (reply) tabs.set(id, { kind: reply.kind, playing: reply.playing, video: reply.video });
    return { id: command.id, tab: command.tab, hub: HUB, ...reply };
  } catch (e) {
    tabs.delete(id); // the tab was closed or left YouTube
    return { id: command.id, tab: command.tab, hub: HUB, kind: command.kind, playing: false, video: false, done: false, gone: true };
  }
}

let listening = false;

async function listen() {
  if (listening) return;
  listening = true;
  for (;;) {
    const list = encodeURIComponent(JSON.stringify(tabList()));
    const text = await send('GET', `/ytmusic/next?hub=${HUB}&tabs=${list}`);
    // Using an extension API keeps the browser from putting this
    // background to sleep between polls
    chrome.runtime.getPlatformInfo(() => {});

    if (text === null || text === undefined) {
      await sleep(3000); // MouseTune isn't running; try again soon
      continue;
    }
    if (!text) continue; // no command this round

    let command;
    try {
      command = JSON.parse(text);
    } catch (e) {
      continue;
    }
    // Reply without waiting for the next poll
    runInTab(command).then((reply) => send('POST', '/ytmusic/volume', reply));
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  // A YouTube page saying what it's doing
  if (message.type === 'state' && sender.tab && sender.frameId === 0) {
    tabs.set(sender.tab.id, { kind: message.kind, playing: message.playing, video: message.video });
    report(sender.tab.id);
    listen();
    sendResponse(true);
  }
});

chrome.tabs.onRemoved.addListener((id) => {
  if (tabs.delete(id)) report(id);
});

// The background may have been asleep or just installed: ask the open
// YouTube pages what they're doing. Right after installing or updating,
// pages that were already open have no (working) content script, so
// add it, instead of making the user reload them.
async function findTabs(addScript) {
  let found = [];
  try {
    found = await chrome.tabs.query({ url: PAGES });
  } catch (e) {
    return;
  }
  const ask = (id) => chrome.tabs.sendMessage(id, { type: 'getState' }, { frameId: 0 });
  await Promise.all(
    found.map(async (tab) => {
      try {
        tabs.set(tab.id, await ask(tab.id));
        return;
      } catch (e) {
        // no content script in this page
      }
      if (!addScript || tab.discarded || !chrome.scripting) return;
      try {
        await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['content.js'] });
        tabs.set(tab.id, await ask(tab.id));
      } catch (e) {
        // the page isn't loaded (e.g. an unloaded tab); it loads the script itself later
      }
    })
  );
}

chrome.runtime.onInstalled.addListener(() => findTabs(true));

findTabs(false).then(listen);
