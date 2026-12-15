"""Speech detection (Feature 02): Silero VAD (v6.3, MIT, in jarvis/models) tells a voice from noise, on the PC. A fan, typing or a cough
no longer opens a cloud listening session, and a soft voice is not missed for being quiet. If the model can't run, the old loudness
check takes over and Settings says why."""
import threading
import numpy as np
from . import core

MODEL = core.ROOT / "jarvis" / "models" / "silero_vad.onnx"
LEVELS = {"high": 0.35, "medium": 0.5, "low": 0.65}  # sensitivity -> how sure Silero must be; medium is Stonic's 0.5
FRAME, CONTEXT = 512, 64  # Silero reads 32 ms at 16 kHz, plus the 4 ms before it
START = 2  # frames in a row (~64 ms) before it counts as speech; Stonic waits 60 ms
_session, _lock, problem = None, threading.Lock(), ""


def load():
    """The model, loaded once (~0.1 s; JARVIS does it at start). None if it can't run."""
    global _session, problem
    with _lock:
        if _session is None and not problem:
            try:
                import onnxruntime
                options = onnxruntime.SessionOptions()
                options.inter_op_num_threads = options.intra_op_num_threads = 1  # 0.2 ms a frame on one core is plenty
                _session = onnxruntime.InferenceSession(str(MODEL), sess_options=options, providers=["CPUExecutionProvider"])
            except Exception as e:  # package or model missing: the loudness check keeps working
                problem = f"{type(e).__name__}: {e}"[:200]
                core.log("err", f"Silero nahi chala ({problem}); purana volume wala tareeqa")
    return _session


def on():
    return bool(core.settings["vad"]) and load() is not None


class Detector:
    """One recording's speech detector: Silero carries a memory from frame to frame."""

    def __init__(self):
        self.state, self.context, self.rest = np.zeros((2, 1, 128), np.float32), np.zeros(CONTEXT, np.float32), np.zeros(0, np.float32)
        self.run, self.threshold = 0, LEVELS.get(core.settings["vad_level"], LEVELS["medium"])

    def speech(self, pcm):
        """True if this block of 16-bit audio holds speech: START frames in a row at the chosen sensitivity, counted across blocks."""
        x = np.concatenate([self.rest, np.frombuffer(pcm, np.int16).astype(np.float32) / 32768])
        heard, end = False, len(x) // FRAME * FRAME
        for i in range(0, end, FRAME):
            frame = np.concatenate([self.context, x[i:i + FRAME]])[None]
            p, self.state = _session.run(None, {"input": frame, "state": self.state, "sr": np.array(16000, np.int64)})
            self.context = frame[0, -CONTEXT:]
            self.run = self.run + 1 if p[0, 0] >= self.threshold else 0
            heard |= self.run >= START
        self.rest = x[end:]  # the part of a frame left over: it starts the next block's first frame
        return heard


def seconds(pcm):
    """How many seconds of this recording are speech; None when Silero is off or can't run."""
    if not on():
        return None
    detector, step = Detector(), FRAME * 2  # one frame at a time: each True is one more frame of speech
    return sum(detector.speech(pcm[i:i + step]) for i in range(0, len(pcm) - step + 1, step)) * FRAME / 16000


def status():
    return {"on": bool(core.settings["vad"]), "ready": load() is not None, "problem": problem, "level": core.settings["vad_level"]}
