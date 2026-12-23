# What the mouse buttons do, decided from the raw button events. Kept apart
# from the Windows hook so it can be tested without a real mouse.
#
#   Tap Mouse 4 / Mouse 5        Back / Forward, as usual (the click is
#                                held back, then passed on when let go)
#   Hold Mouse 5                 Play / pause
#   Hold Mouse 4                 Next track
#   Hold the wheel (middle)      Previous track
#   Hold Mouse 5 + scroll        Volume
#   Hold Mouse 4 + scroll        Jump back / forwards in the song or video
#   Mouse 4 + Mouse 5 together   Switch between music and video (either
#                                order; they needn't be exactly together)
#
# A side-button press that turns into a music control never reaches the
# window under the cursor, so the browser doesn't go Back or Forward and
# the page doesn't scroll. During a fullscreen game nothing is held back:
# the game gets every click as usual and holds still work.

BACK, FORWARD, MIDDLE = "x1", "x2", "middle"

# Actions handed back to the caller
PLAY_PAUSE = "play_pause"
NEXT = "next"
PREVIOUS = "previous"
VOLUME_UP = "volume_up"
VOLUME_DOWN = "volume_down"
SEEK_FORWARD = "seek_forward"
SEEK_BACK = "seek_back"
SWITCH = "switch"
REPLAY = "replay"  # pass the tap on: ("replay", "x1") or ("replay", "x2")

# A side button "held" this long without scrolling was probably let go where
# the app couldn't see it (the lock screen, an administrator window)
STALE_AFTER = 15


class Gestures:
    def __init__(self, hold_time):
        # hold_time() -> seconds a press must last to be a music control
        self.hold_time = hold_time
        self.held = {}  # side button -> {"at": time, "used": bool, "game": bool}
        self.middle = None  # {"at": time}
        self.wheel_rest = 0  # part of a notch scrolled so far
        self.given_up = {}  # stale presses: only their release is still blocked

    def _drop_stale(self, now):
        for button, press in list(self.held.items()):
            if now - press.get("last", press["at"]) > STALE_AFTER:
                self.given_up[button] = self.held.pop(button)

    def side_down(self, button, now, game):
        """A side button went down. Returns (block, actions)."""
        self._drop_stale(now)
        self.given_up.pop(button, None)
        if button in self.held:
            # A repeated down without an up (the up was lost): start over
            self.held.pop(button)
        if self.held:
            # Both side buttons: switch music / video, and nothing else. Not
            # if the first one was already scrolled with (volume or seek).
            switch = not any(press["used"] for press in self.held.values())
            for press in self.held.values():
                press["used"] = True
            self.held[button] = {"at": now, "used": True, "game": game}
            return not game, [SWITCH] if switch else []
        else:
            self.held[button] = {"at": now, "used": False, "game": game}
            self.wheel_rest = 0
        return not game, []

    def side_up(self, button, now):
        press = self.held.pop(button, None)
        if press is None:
            press = self.given_up.pop(button, None)
            # None: went down before the app started
            return bool(press) and not press["game"], []
        block = not press["game"]
        if press["used"]:
            return block, []
        if now - press["at"] >= self.hold_time():
            return block, [PLAY_PAUSE if button == FORWARD else NEXT]
        # A quick tap: Back / Forward. A game already got the real click.
        return block, [] if press["game"] else [(REPLAY, button)]

    def wheel(self, delta, now):
        """Scrolled by delta (120 per notch; + up / away, - towards you).
        Smooth-scrolling mice send parts of a notch; they add up."""
        if self.held:
            self._drop_stale(now)
        if not self.held:
            self.wheel_rest = 0
            return False, []
        for press in self.held.values():
            press["used"] = True
            press["last"] = now
        block = not any(press["game"] for press in self.held.values())
        total = self.wheel_rest + delta
        notches = int(total / 120)  # towards zero
        self.wheel_rest = total - notches * 120
        if len(self.held) > 1 or not notches:
            return block, []
        if FORWARD in self.held:
            action = VOLUME_UP if notches > 0 else VOLUME_DOWN
        else:
            action = SEEK_FORWARD if notches > 0 else SEEK_BACK
        return block, [action] * min(abs(notches), 10)

    def middle_down(self, now, game):
        self.middle = {"at": now}
        return False, []  # a normal middle click (or autoscroll) still works

    def middle_up(self, now):
        press, self.middle = self.middle, None
        if press and now - press["at"] >= self.hold_time():
            return False, [PREVIOUS]
        return False, []