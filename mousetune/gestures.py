# What the mouse buttons do, decided from the raw button events. Kept apart
# from the Windows hook so it can be tested without a real mouse.
#
#   Click Mouse 5                Play / pause (a quick click also goes
#                                Forward in a browser, as usual)
#   Hold Mouse 4                 Next track; a quick click goes Back
#   Hold the wheel (middle)      Previous track
#   Hold Mouse 4 or 5 + scroll   Volume
#   Mouse 4 + Mouse 5 together   Switch between music and video (either
#                                order; they needn't be exactly together)
#
# Side buttons are held back until they're let go. Only a quick click is then
# passed on, so holding, scrolling or pressing both doesn't also go Back or
# Forward, and the page doesn't scroll. During a fullscreen game nothing is held back:
# the game gets every click as usual and holds still work.

BACK, FORWARD, MIDDLE = "x1", "x2", "middle"

# Actions handed back to the caller
PLAY_PAUSE = "play_pause"
NEXT = "next"
PREVIOUS = "previous"
VOLUME_UP = "volume_up"
VOLUME_DOWN = "volume_down"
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
            # if the first one was already scrolled with (volume).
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
        held = now - press["at"] >= self.hold_time()
        if button == FORWARD:
            actions = [PLAY_PAUSE]
        else:
            actions = [NEXT] if held else []
        if not held and not press["game"]:
            actions.append((REPLAY, button))  # a game already got the real click
        return block, actions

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
        action = VOLUME_UP if notches > 0 else VOLUME_DOWN
        return block, [action] * min(abs(notches), 10)

    def middle_down(self, now, game):
        self.middle = {"at": now}
        return False, []  # a normal middle click (or autoscroll) still works

    def middle_up(self, now):
        press, self.middle = self.middle, None
        if press and now - press["at"] >= self.hold_time():
            return False, [PREVIOUS]
        return False, []