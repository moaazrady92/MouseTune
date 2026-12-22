// Talks to the SpotifyMouse app on this PC. A YouTube Music page can't
// call 127.0.0.1 itself, but the extension's background can.
const SERVER = 'http://127.0.0.1:47821';

async function send(method, path, body) {
  try {
    const response = await fetch(SERVER + path, {
      method,
      headers: { 'X-SpotifyMouse': '1', 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
    return response.ok ? await response.text() : null;
  } catch (e) {
    return null; // SpotifyMouse isn't running
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  send(message.method, message.path, message.body).then(sendResponse);
  return true; // reply asynchronously
});
