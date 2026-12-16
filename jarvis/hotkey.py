"""The push-to-talk key that works in every app, also while JARVIS is minimized. Windows itself tells when the chosen combination goes down
(RegisterHotKey), so nothing else that is typed is ever seen here; only that key's release is looked up."""
import ctypes, queue, threading, time
from ctypes import wintypes
from . import screen

user32 = ctypes.WinDLL("user32", use_last_error=True)
DEFAULT, ESC = "f9", 0x1B
MODIFIERS = {0x11: 2, 0x12: 1, 0x10: 4, 0x5B: 8}  # ctrl, alt, shift, win: key code -> what RegisterHotKey calls it
NO_REPEAT, WM_HOTKEY, WM_QUIT, TAKEN = 0x4000, 0x312, 0x12, 1409
SPACE, F1, F4, F12, F24 = 0x20, 0x70, 0x73, 0x7B, 0x87


def label(combo):
    return " + ".join(part.strip().capitalize() for part in combo.split("+"))


def check(combo):
    """(its modifiers, its key) as key codes. Raises ValueError with words for the user when it would take a key away from their typing:
    Windows gives the combination to JARVIS alone, so Ctrl+C would no longer copy anywhere."""
    try:
        codes = screen.parse_keys(combo)
    except ValueError:
        raise ValueError(f"Yeh key nahi chal sakti: {label(combo)}.") from None
    mods, keys = [c for c in codes if c in MODIFIERS], [c for c in codes if c not in MODIFIERS]
    if len(keys) != 1:
        raise ValueError("Ek asal key bhi chahiye, jaise F9 ya Ctrl + Space.")
    key = keys[0]
    if key == F12 or key == F4 and mods:
        raise ValueError(f"{label(combo)} Windows ki apni key hai. Doosri chunein.")
    if not F1 <= key <= F24 and len(mods) < 2 and not (key == SPACE and mods and mods != [0x10]):
        raise ValueError(f"{label(combo)} likhne ya doosri apps mein kaam aati hai. Koi F key, Ctrl + Space, ya do modifiers ke saath key "
                         "(jaise Ctrl + Alt + J) chunein.")
    return mods, key


def held(codes):
    """Whether all these keys are down now. A locked screen or an admin window in front hides them, which reads as released."""
    return all(user32.GetAsyncKeyState(c) & 0x8000 for c in codes)


class Hotkey:
    """use(combo) to have it, use("") to give it back. down() and up() are called on its own thread, one press at a time."""

    def __init__(self, down, up):
        self._down, self._up, self._thread, self.combo = down, up, None, ""  # _thread: the Windows id of the thread that has the key

    def use(self, combo):
        """Change to this combination. Returns '' or why not, in the user's words; then the one before stays."""
        if combo == self.combo:
            return ""
        new = None
        if combo:
            try:
                mods, key = check(combo)
            except ValueError as e:
                return str(e)
            answer = queue.Queue()
            threading.Thread(target=self._listen, args=(mods, key, answer), daemon=True).start()
            new, error = answer.get()
            if error:
                return (f"{label(combo)} kisi aur app ne le rakhi hai. Doosri chunein." if error == TAKEN
                        else f"Windows ne {label(combo)} nahi di (error {error}).")
        if self._thread:
            user32.PostThreadMessageW(self._thread, WM_QUIT, 0, 0)
        self._thread, self.combo = new, combo
        return ""

    def _listen(self, mods, key, answer):
        message = wintypes.MSG()
        if not user32.RegisterHotKey(None, 1, sum(MODIFIERS[m] for m in mods) | NO_REPEAT, key):
            return answer.put((None, ctypes.get_last_error()))
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # makes the queue that use() posts to
        answer.put((threading.get_native_id(), 0))
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and held([*mods, key]):  # not held any more: JARVIS's own press() of that key, down and up at once
                self._down()
                while held([*mods, key]):
                    time.sleep(0.02)
                self._up()
        user32.UnregisterHotKey(None, 1)


class Escape:
    """The emergency stop: Esc pressed in any app while JARVIS has the mouse and keyboard calls stop(), on its own thread. Only that one key is
    looked up, and only during that time; the app in front gets it too. JARVIS's own press of Esc doesn't count."""

    def __init__(self, stop):
        self._stop, self._on = stop, threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def watch(self, on):
        if on and not self._on.is_set():
            user32.GetAsyncKeyState(ESC)  # forget a press from before
        (self._on.set if on else self._on.clear)()

    def _watch(self):
        while True:
            self._on.wait()
            if user32.GetAsyncKeyState(ESC) & 0x8001 and time.time() - screen.own_esc > 0.4:  # down now, or pressed since the last look
                self._on.clear()
                self._stop()
            time.sleep(0.03)
