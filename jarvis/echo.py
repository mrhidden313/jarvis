"""Echo cancellation (Feature 01): JARVIS's own voice is taken out of what the mic hears, with WebRTC's AEC3 (the echo canceller in Chrome),
so on speakers it doesn't take its own words for an order and you can talk while it speaks. The reference is the exact audio JARVIS plays,
placed on a clock of when each piece plays; each mic block is cleaned against what was playing when it was heard.
While JARVIS is quiet the mic's audio passes untouched, as before this feature."""
import ctypes, threading, time
import numpy as np
from . import core

try:
    from pywebrtc_audio import EchoCanceller
    MISSING = ""
except ImportError as e:  # a broken install: the mic works as before and Settings says why
    EchoCanceller, MISSING = None, str(e)

RATE = 16000  # the mic's rate
TAIL = 1.0  # seconds the canceller keeps going after JARVIS's last sound: the speaker's delay and the room's echo come after it
KEEP = 5  # seconds of played voice kept for the mic to look back on


def _clock(now=None):
    return round((time.monotonic() if now is None else now) * RATE)


class Timeline:
    """What the speaker plays and when, as 16 kHz samples on the monotonic clock. Pieces play back to back, so a piece handed over
    while earlier ones are still queued starts where they end; after a gap it starts now."""

    def __init__(self):
        self._lock, self._pieces, self._next = threading.Lock(), [], 0

    def played(self, pcm, rate, now=None):
        x = np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16)
        if not len(x):
            return
        n = max(1, round(len(x) * RATE / rate))
        # shortcut: linear resampling to 16 kHz (the voice above 8 kHz folds back ~35 dB down); use a proper filter if echo stays in high tones
        x = np.interp(np.arange(n) * (rate / RATE), np.arange(len(x)), x).astype(np.int16)
        now = _clock(now)
        with self._lock:
            start = max(now, self._next)
            self._pieces.append((start, x))
            self._next = start + n
            while self._pieces[0][0] + len(self._pieces[0][1]) < now - KEEP * RATE:
                self._pieces.pop(0)

    def stopped(self, now=None):
        """The voice was cut off: what was queued but not yet played never reaches the speaker."""
        now = _clock(now)
        with self._lock:
            self._pieces = [(s, x[:now - s]) for s, x in self._pieces if s < now]
            self._next = min(self._next, now)

    def reference(self, end, n):
        """The n samples the speaker played up to `end` (seconds, monotonic), or None if it was quiet for TAIL before them."""
        end = _clock(end)
        start, out, recent = end - n, np.zeros(n, np.int16), False
        with self._lock:
            for s, x in self._pieces:
                e = s + len(x)
                recent |= s < end and e > start - TAIL * RATE
                a, b = max(s, start), min(e, end)
                if a < b:
                    out[a - start:b - start] = x[a - s:b - s]
        return out if recent else None


speaker = Timeline()  # JARVIS's voice as voice.say plays it
_canceller, _canceller_lock = None, threading.Lock()
last_test = None  # the latest Settings test, shown with the status


def on():
    return bool(core.settings["echo"]) and EchoCanceller is not None


def played(pcm, rate=24000):
    """voice.say hands this piece to the speaker now."""
    if on():
        speaker.played(pcm, rate)


def stopped():
    if on():
        speaker.stopped()


def _practised():
    """A new canceller that has already "heard" 10 s of sound which did not come back into the mic (computed in ~0.1 s, nothing is played).
    Without that it took everything in the mic for echo during the first 5-7 s of JARVIS's talk: on a headset the user's "ruko" at 66 dB
    came through at 22 (measured 16 Dec with their own recordings); now at 66. A real echo on speakers is still gone within the first second."""
    canceller, rng = EchoCanceller(RATE), np.random.default_rng(3)
    t = np.arange(10 * RATE) / RATE
    sound = (rng.standard_normal(len(t)) * 2500 * (0.55 + 0.45 * np.sin(2 * np.pi * 3 * t))).clip(-32767, 32767).astype(np.int16)
    room = rng.normal(0, 8, len(t)).astype(np.int16)
    for i in range(0, len(t), RATE // 10):
        canceller.process(room[i:i + RATE // 10], sound[i:i + RATE // 10])
    return canceller


def clean(pcm, at, canceller=None, line=None):
    """A mic block (16-bit bytes, heard up to time `at`) with JARVIS's voice taken out; untouched while JARVIS was quiet."""
    if not on() and canceller is None:
        return pcm
    ref = (line or speaker).reference(at, len(pcm) // 2)
    if ref is None:
        return pcm
    global _canceller
    with _canceller_lock:
        if canceller is None:
            _canceller = _canceller or _practised()  # one for every recording: what it learned about the room carries over
            canceller = _canceller
        return canceller.process(np.frombuffer(pcm, np.int16), ref).tobytes()


def reset():
    """Switched off or on: forget the room and the voice played so far."""
    global _canceller, speaker
    with _canceller_lock:
        _canceller = None
    speaker = Timeline()


class _Caps(ctypes.Structure):  # WAVEOUTCAPSW; WAVEINCAPSW is the same without the last field
    _fields_ = [("mid", ctypes.c_ushort), ("pid", ctypes.c_ushort), ("version", ctypes.c_uint), ("name", ctypes.c_wchar * 32),
                ("formats", ctypes.c_ulong), ("channels", ctypes.c_ushort), ("reserved", ctypes.c_ushort), ("support", ctypes.c_ulong)]


def device(kind):
    """Name of the device Windows uses now for "In" (mic) or "Out" (speaker): JARVIS opens whatever that is each time."""
    try:
        winmm, device, flags, caps = ctypes.windll.winmm, ctypes.c_uint(), ctypes.c_uint(), _Caps()
        message = getattr(winmm, f"wave{kind}Message")
        message.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        if message(0xFFFFFFFF, 0x2015, ctypes.byref(device), ctypes.byref(flags)):  # WAVE_MAPPER, DRVM_MAPPER_PREFERRED_GET
            return "Windows ka default"
        size = ctypes.sizeof(caps) - (4 if kind == "In" else 0)
        if getattr(winmm, f"wave{kind}GetDevCapsW")(ctypes.c_size_t(device.value), ctypes.byref(caps), size):
            return "Windows ka default"
        return caps.name
    except (AttributeError, OSError):  # not Windows
        return "Default"


def status():
    return {"on": bool(core.settings["echo"]), "ready": EchoCanceller is not None, "missing": MISSING,
            "mic": device("In"), "speaker": device("Out"), "test": last_test}
