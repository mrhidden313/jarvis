"""JARVIS's hands on the user's screen: mouse and keyboard through Windows SendInput, the screenshots it aims with,
and the glow overlay that shows while it works. Positions are fractions of the whole desktop (all monitors), so display
scaling (125 %, 150 %) and several monitors can't throw the aim off."""
import ctypes, io, re, subprocess, sys, threading, time
from ctypes import wintypes
from pathlib import Path
from PIL import ImageGrab

user32 = ctypes.WinDLL("user32", use_last_error=True)
MOVE, LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP, WHEEL, VIRTUALDESK, ABSOLUTE = 0x1, 0x2, 0x4, 0x8, 0x10, 0x800, 0x4000, 0x8000
KEY_UP, UNICODE, EXTENDED = 0x2, 0x4, 0x1
KEYS = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
        "space": 0x20, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        "insert": 0x2D, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B, "capslock": 0x14,
        "printscreen": 0x2C, "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD,
        **{f"f{n}": 0x6F + n for n in range(1, 25)}}
SPELLINGS = {"spacebar": "space", "pgup": "pageup", "pgdn": "pagedown", "pgdown": "pagedown", "ins": "insert", "volup": "volumeup",
             "voldown": "volumedown", "volumemute": "mute", "mediaplaypause": "playpause", "super": "win", "meta": "win"}
EXTENDED_KEYS = {0x2E, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x2D, 0x5B, 0xB3, 0xB0, 0xB1, 0xAF, 0xAE, 0xAD, 0x2C}


class _Mouse(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Input(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _Mouse), ("ki", _Key), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


halt = lambda: ""  # why nothing may be pressed any more: the user stopped the work (tools.py says)
own_esc = 0.0  # when JARVIS itself last pressed Esc, so that it isn't taken for the user's emergency stop


class Halted(OSError):
    """The user stopped the work: whatever was still to be pressed, typed or dragged isn't."""


def _send(*inputs, release=False):
    """release: letting go of what is held down, which is never held back."""
    if not release and (why := halt()):
        raise Halted(why)
    array = (_Input * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), array, ctypes.sizeof(_Input)) != len(inputs):
        raise OSError(f"Windows blocked the input (error {ctypes.get_last_error()}): an admin window may be in front")


def _mouse(flags, x=0.0, y=0.0, data=0):
    # 0..65535 spans the whole virtual desktop, whatever the monitors and their scaling
    return _Input(type=0, mi=_Mouse(round(x * 65535), round(y * 65535), data & 0xFFFFFFFF, flags | ABSOLUTE | VIRTUALDESK, 0, 0))


def _key(vk=0, up=False, char=None):
    flags = (KEY_UP if up else 0) | (UNICODE if char is not None else 0) | (EXTENDED if vk in EXTENDED_KEYS else 0)
    return _Input(type=1, ki=_Key(vk, char or 0, flags, 0, 0))


def cursor():
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def put_pointer(at):
    """Back to where cursor() found it, also once the work has been stopped."""
    user32.SetCursorPos(*at)


def move(x, y):
    """x, y: 0-1 fractions of the whole desktop."""
    _send(_mouse(MOVE, x, y))


def click(x, y, button="left", times=1):
    down, up = (RIGHT_DOWN, RIGHT_UP) if button == "right" else (LEFT_DOWN, LEFT_UP)
    move(x, y)
    time.sleep(0.05)  # let the app see the pointer arrive (hover menus, tooltips)
    for _ in range(times):
        _send(_mouse(down | MOVE, x, y), _mouse(up | MOVE, x, y))


def drag(x1, y1, x2, y2):
    move(x1, y1)
    _send(_mouse(LEFT_DOWN | MOVE, x1, y1))
    x, y = x1, y1
    try:
        for i in range(1, 11):  # a few steps between, so apps that track the drag follow it
            time.sleep(0.02)
            x, y = x1 + (x2 - x1) * i / 10, y1 + (y2 - y1) * i / 10
            _send(_mouse(MOVE, x, y))
    finally:
        _send(_mouse(LEFT_UP | MOVE, x, y), release=True)


def scroll(notches):
    """Positive scrolls up, negative down, where the pointer is."""
    _send(_Input(type=0, mi=_Mouse(0, 0, (notches * 120) & 0xFFFFFFFF, WHEEL, 0, 0)))


def type_text(text):
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            _send(_key(0x0D), _key(0x0D, up=True))
            continue
        units = ch.encode("utf-16-le")  # emoji and other characters past U+FFFF go as two halves
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            _send(_key(char=code), _key(char=code, up=True))


def parse_keys(combo):
    """'ctrl+shift+s' -> virtual-key codes in press order. Raises ValueError for a name it doesn't know."""
    codes = []
    for name in re.split(r"\s*\+\s*", combo.strip().lower()):
        name = name.strip("{}[]<>") or name  # "{ESC}", "[enter]": the model writes keys the way other tools spell them
        if len(name) > 1:  # "uparrow", "Arrow Up", "page_down", "enter key"
            name = re.sub(r"[\s_-]+|arrow|key$", "", name)
            name = SPELLINGS.get(name, name)
        if name in KEYS:
            codes.append(KEYS[name])
        elif len(name) == 1:
            vk = user32.VkKeyScanW(ord(name))
            if vk == -1:
                raise ValueError(f"no key for '{name}' on this keyboard")
            codes.append(vk & 0xFF)
        else:
            raise ValueError(f"unknown key '{name}'; use names like ctrl, alt, shift, win, enter, tab, esc, f5, a, 1")
    return codes


def press(combo):
    global own_esc
    codes = parse_keys(combo)
    if KEYS["esc"] in codes:
        own_esc = time.time()
    _send(*[_key(c) for c in codes], *[_key(c, up=True) for c in reversed(codes)])


def grab(area=None, windows=()):
    """A JPEG of every monitor together, or of one area of the desktop (the overlay hides itself from captures), at most 1600 px wide.
    windows: ((left, top, right, bottom), hidden) of the open windows from front to back: what shows of the hidden ones is painted black."""
    image = ImageGrab.grab(area, all_screens=True)
    if windows:
        left, top = area[:2] if area else (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77))
        whole = image.copy()
        for place, hidden in reversed(windows):  # the back one first, so that what lies over a hidden window shows again
            x1, y1, x2, y2 = (max(0, place[0] - left), max(0, place[1] - top), min(image.width, place[2] - left), min(image.height, place[3] - top))
            if x1 < x2 and y1 < y2:
                image.paste((0, 0, 0) if hidden else whole.crop((x1, y1, x2, y2)), (x1, y1, x2, y2))
    image.thumbnail((1600, 1600))
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=85)
    return out.getvalue()


class Overlay:
    """The glow and step card, drawn by overlay.py in its own process so a slow screen step can't freeze it.
    It hides by itself a while after the last step."""

    aside = staticmethod(lambda working: None)  # told when the mouse work starts and ends: the mini bar makes way

    def __init__(self, idle=12):
        self._proc, self._idle, self._last, self._lock = None, idle, 0.0, threading.Lock()
        threading.Thread(target=self._watch, daemon=True).start()

    def _write(self, line):
        with self._lock:
            try:
                if self._proc is None or self._proc.poll() is not None:
                    self._proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name("overlay.py"))], stdin=subprocess.PIPE,
                                                  text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
                self._proc.stdin.write(line.replace("\n", " ") + "\n")
                self._proc.stdin.flush()
            except OSError:  # no overlay is no reason to stop the work
                self._proc = None

    def show(self, step):
        self.aside(True)
        self._last = time.time()
        self._write(f"show {step}")

    def result(self, ok):
        self._write("ok" if ok else "fail")

    def hide(self):
        if self._last:
            self._last = 0.0
            self._write("hide")
            self.aside(False)

    def _watch(self):
        while True:
            time.sleep(1)
            if self._last and time.time() - self._last > self._idle:
                self.hide()
