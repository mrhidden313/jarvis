"""Shared config (.env) and the event bridge to the UI."""
import itertools, json, os, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())

API_KEY = os.environ.get("GEMINI_API_KEY", "")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
HOME = Path.home()
MEMORY = ROOT / "memory.md"
COMPACT_AT = 16_000  # prompt tokens; past this, older turns get summarized
VOICES = {"male": {"ur": "ur-PK-AsadNeural", "en": "en-GB-RyanNeural"},
          "female": {"ur": "ur-PK-UzmaNeural", "en": "en-GB-SoniaNeural"}}

SETTINGS = ROOT / "settings.json"
settings = json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {"voice": "male"}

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


def answer(key, ok):
    if key in _waiting:
        _waiting[key][1] = bool(ok)
        _waiting[key][0].set()
