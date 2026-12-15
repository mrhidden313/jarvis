"""Has the user finished, or only paused to think? (Feature 03) Two witnesses, asked each time the user goes quiet: Smart Turn v3.2 (BSD-2,
in jarvis/models) hears on this PC how the last 8 seconds were spoken, a falling voice or one left hanging; and the live transcript shows
whether the sentence stops at a joining word ("aur", "ke"). Off, or the model can't run: 0.9 s of silence ends the turn, as before."""
import re, threading
import numpy as np
from . import core, voice

MODEL = core.ROOT / "jarvis" / "models" / "smart-turn-v3.2-cpu.onnx"
RATE, SAMPLES, WINDOW, HOP, MELS = 16000, 8 * 16000, 400, 160, 80  # the model reads Whisper's picture of sound: 800 steps of 10 ms, 80 pitches
# Seconds of silence, counted from the last speech, that end a turn: (finished, the voice left hanging but the sentence written as whole,
# unfinished). The user's own pauses (16 Dec): up to 0.8 s between two whole sentences, 2.3 and 2.4 s inside one, which 0.9 s had cut
# into three orders. 1.2 and 3 s are Stonic's
PATIENCE = {"fast": (0.6, 1.0, 2.0), "normal": (0.9, 1.2, 3.0), "patient": (1.4, 2.0, 4.5)}
# Seconds into a silence at which the model is asked: once, ~0.1 s of work. On 252 labelled English and 35 Hindi clips of its makers it took an
# unfinished sentence for a whole one in 13 and 2 cases at 0.2 s, 26 and 4 at 0.8 s: a longer silence only makes it lean to "finished"
LOOK = 0.2
# Words a sentence can't stop at, in Latin, Urdu and Hindi letters and in English. The live ears write "ہے نا" for the "you know" of someone
# looking for words, and a question mark after a real "hai na?"
JOINS = frozenset("""aur ya lekin magar balke balkay agar kyunke kyunki kyonke kyonki ke kay ka ki ko se mein mai main par pe pay to toh phir jo jab jis ne matlab yaani yani
and or but because so if then the a an of for with from my your
اور یا لیکن مگر بلکہ اگر کیونکہ کہ کے کا کی کو سے میں پر پہ تو پھر جو جب جس نے مطلب یعنی
और या लेकिन मगर बल्कि अगर क्योंकि कि के का की को से में पर पे तो फिर जो जब जिस ने मतलब यानी""".split())
HANGS = re.compile(r"(?:\b(?:jo|hai|he) na|(?:جو|ہے) نا|(?:जो|है) ना|,|،|…|\.\.)$")
AGAIN = re.compile(r"(?:\bphir se|پھر سے|फिर से)$")  # "do it again" is whole
_session, _lock, problem = None, threading.Lock(), ""


def _filters():
    """Whisper's 80 pitch bands (Slaney's scale: even steps up to 1000 Hz, then even ratios) over the 201 frequencies of one window."""
    mels = np.linspace(0, 15 + np.log(RATE / 2 / 1000) * 27 / np.log(6.4), MELS + 2)
    edges = np.where(mels < 15, mels * 200 / 3, 1000 * np.exp((mels - 15) * np.log(6.4) / 27))
    slopes, width = edges[None] - np.linspace(0, RATE / 2, WINDOW // 2 + 1)[:, None], np.diff(edges)
    return np.maximum(0, np.minimum(-slopes[:, :-2] / width[:-1], slopes[:, 2:] / width[1:])) * 2 / (edges[2:] - edges[:-2])


_hann, _bands = np.hanning(WINDOW + 1)[:-1], _filters().T


def picture(pcm):
    """The last 8 s of 16-bit audio the way the model was taught to see it; a shorter recording has its silence in front."""
    x = np.frombuffer(pcm, np.int16)[-SAMPLES:].astype(np.float32) / 32768
    x = np.pad(x, (SAMPLES - len(x), 0))
    x = np.pad(((x - x.mean()) / np.sqrt(x.var() + 1e-7)).astype(np.float64), WINDOW // 2, mode="reflect")
    windows = np.lib.stride_tricks.sliding_window_view(x, WINDOW)[::HOP][:-1]
    log = np.log10(np.maximum(1e-10, _bands @ (np.abs(np.fft.rfft(windows * _hann)) ** 2).T))
    return ((np.maximum(log, log.max() - 8) + 4) / 4).astype(np.float32)


def load():
    """The model, loaded once (~0.2 s; JARVIS does it at start). None if it can't run."""
    global _session, problem
    with _lock:
        if _session is None and not problem:
            try:
                import onnxruntime
                options = onnxruntime.SessionOptions()
                options.inter_op_num_threads, options.intra_op_num_threads = 1, 2
                _session = onnxruntime.InferenceSession(str(MODEL), sess_options=options, providers=["CPUExecutionProvider"])
            except Exception as e:  # package or model missing: the silence rule keeps working
                problem = f"{type(e).__name__}: {e}"[:200]
                core.log("err", f"Smart Turn nahi chala ({problem}); purana 0.9 second khamoshi wala tareeqa")
    return _session


def on():
    return bool(core.settings["turn"]) and load() is not None


def sure(pcm):
    """How sure the model is (0-1) that the speaker of this recording has finished."""
    return float(_session.run(None, {"input_features": picture(pcm)[None]})[0].item())


def hangs(text):
    """Whether the words stop where a sentence can't end."""
    text = text.strip().lower()
    if not text or text[-1] in "?؟!" or AGAIN.search(text.rstrip(".۔। ")):
        return False
    words = text.rstrip(".۔। ").split()
    return bool(HANGS.search(text)) or bool(words) and words[-1] in JOINS


class Turn:
    """One recording's turn: over() is asked after every 0.1 s."""

    def __init__(self, words):  # words(): what the live ears have written down so far
        self.words, self.p, self.quiet, self.waits = words, None, 0.0, PATIENCE.get(core.settings["turn_wait"], PATIENCE["normal"])

    def over(self, audio, quiet):
        """Whether the user has finished, `quiet` seconds after their last sound."""
        self.quiet = quiet
        if quiet < LOOK:
            self.p = None  # they speak, or went on speaking: what the last pause looked like doesn't count any more
            return False
        if self.p is None:
            self.p = sure(audio)
        return quiet >= self.wait()

    def wait(self):
        """Seconds of silence this pause needs before it ends the turn."""
        text, (done, whole, unfinished) = self.words(), self.waits
        if hangs(text):
            return unfinished
        if self.p >= 0.5 or voice.is_nod(text) or voice.is_stop(text):
            return done
        # no words 1.2 s after the sound: it was no speech (theirs are there within 0.9 s, measured)
        return whole if not text or text[-1] in ".۔।?؟!" else unfinished


def status():
    return {"on": bool(core.settings["turn"]), "ready": load() is not None, "problem": problem}
