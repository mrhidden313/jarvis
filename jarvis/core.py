"""Shared config (.env) and the event bridge to the UI."""
import itertools, json, os, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())

# GEMINI_API_KEY, GEMINI_API_KEY_2, ...: keys from different accounts; when one is used up the next takes over
KEYS = [os.environ[k] for k in sorted(os.environ, key=lambda k: (len(k), k))
        if (k == "GEMINI_API_KEY" or k.startswith("GEMINI_API_KEY_")) and os.environ[k].strip()]
MODELS = os.environ.get("GEMINI_MODELS", "gemini-3.5-flash-lite,gemini-2.5-flash,gemini-3.6-flash").replace(" ", "").split(",")
LOCAL_MODEL = os.environ.get("LOCAL_MODEL", "qwen3.5:4b")  # Ollama; answers when every Gemini key is out
HOME = Path.home()
MEMORY = ROOT / "memory.md"
PERSONA = ROOT / "persona.md"  # about the developer; JARVIS reads it only when asked about him, to keep prompts small
COMPACT_AT = 16_000  # prompt tokens; past this, older turns get summarized
VOICES = {"male": {"ur": "ur-PK-AsadNeural", "en": "en-GB-RyanNeural"},
          "female": {"ur": "ur-PK-UzmaNeural", "en": "en-GB-SoniaNeural"}}

SETTINGS = ROOT / "settings.json"
# mode: when to ask before acting. all = everything, risky = deleting/changing/buying only, none = never
settings = {"voice": "male", "mode": "risky", "handsfree": False, "name": os.environ.get("USERNAME", "")} | (json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {})

_sink, _backlog, _waiting, _ids = None, [], {}, itertools.count(1)


def emit(event, **data):
    """Push an event to the UI; queued until the page has loaded."""
    js = f"onJarvis({json.dumps({'event': event, **data})})"
    if _sink:
        _sink(js)
    else:
        _backlog.append(js)


def attach(sink):
    global _sink
    _sink = sink
    while _backlog:
        sink(_backlog.pop(0))


def log(kind, msg):
    emit("log", t=time.strftime("%H:%M:%S"), kind=kind, msg=msg)


def confirm(command):
    """Show the command in the UI and wait for Haan/Nahi. No answer in 2 minutes counts as Nahi."""
    key, done = next(_ids), threading.Event()
    _waiting[key] = [done, False]
    emit("confirm", id=key, command=command)
    done.wait(120)
    return _waiting.pop(key)[1]


def allowed(action, risky=True):
    """Ask Haan/Nahi as the command mode in Settings says; True means go ahead."""
    mode = settings["mode"]
    return mode == "none" or (mode == "risky" and not risky) or confirm(action)


def answer(key, ok):
    if key in _waiting:
        _waiting[key][1] = bool(ok)
        _waiting[key][0].set()
