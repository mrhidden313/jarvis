"""Shared config (.env), JARVIS's own folder in Documents, settings, and the event bridge to the UI."""
import ctypes, itertools, json, os, threading, time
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


def _documents():
    """The user's Documents folder, also when Windows has moved it (OneDrive, another drive)."""
    guid = (ctypes.c_byte * 16).from_buffer_copy(bytes.fromhex("D09AD3FD8F23AF46ADB46C85480369C7"))  # FOLDERID_Documents
    path = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(path)) == 0:
            return Path(path.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(path)
    return HOME / "Documents"


# JARVIS's own folder: what it knows and keeps for the user (memory, settings, reminders, chats) and what it makes (Work, Downloads).
# It works outside this folder too; this is just where its things live. JARVIS_HOME moves it (the tests use a temporary one).
DATA = Path(os.environ.get("JARVIS_HOME") or _documents() / "JARVIS Home")
WORK, DOWNLOADS, CHATS = DATA / "Work", DATA / "Downloads", DATA / "Chats"
for folder in (WORK, DOWNLOADS, CHATS):
    folder.mkdir(parents=True, exist_ok=True)
MEMORY, SETTINGS, REMINDERS = DATA / "memory.md", DATA / "settings.json", DATA / "reminders.json"
if "JARVIS_HOME" not in os.environ:  # only the real folder takes over the files that lived in the program folder until 2026-12-11
    for old, new in ((ROOT / "memory.md", MEMORY), (ROOT / "settings.json", SETTINGS)):
        if old.exists() and not new.exists():
            old.replace(new)
PERSONA = ROOT / "persona.md"  # about the developer; JARVIS reads it only when asked about him, to keep prompts small
COMPACT_AT = 16_000  # prompt tokens; past this, older turns get summarized
VOICES = {"male": {"ur": "ur-PK-AsadNeural", "en": "en-GB-RyanNeural"},
          "female": {"ur": "ur-PK-UzmaNeural", "en": "en-GB-SoniaNeural"}}

LOG = ROOT / "jarvis.log"  # the same lines as the Live logs panel, kept to find out later what went wrong (git ignores it)
if LOG.exists() and LOG.stat().st_size > 2_000_000:
    LOG.replace(LOG.with_suffix(".old.log"))
# mode: when to ask before acting. all = everything, risky = deleting/changing/buying only, none = never.
# memory, search, reminders, youtube, computer, worker: features the user can switch off (or on) in Settings.
# worker_effort: how hard the background worker (Antigravity) thinks by default; low makes its allowance last longest.
# brain: antigravity = every turn through the Antigravity SDK engine (the classic loop takes over when it can't answer), classic = JARVIS's own loop.
# worker_backend: which worker takes a job: auto = the CLI on the Google sign-in first, then the SDK on the API keys; cli or sdk = that one first.
settings = ({"voice": "male", "mode": "risky", "handsfree": False, "name": os.environ.get("USERNAME", ""),
             "memory": True, "search": True, "reminders": True, "youtube": True, "computer": False, "worker": False, "worker_effort": "low",
             "brain": "antigravity", "worker_backend": "auto"}
            | (json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}))


def save(path, text):
    """Write then swap, so a crash mid-write never leaves a broken or half file."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def save_settings():
    save(SETTINGS, json.dumps(settings, indent=1))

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
    t = time.strftime("%H:%M:%S")
    emit("log", t=t, kind=kind, msg=msg)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d')} {t} {kind:6} {msg}\n")


def speak(text):
    """Say a line out loud now, while the work goes on; main.py puts JARVIS's voice here."""


def event(text):
    """Something happened that JARVIS should tell the user about: a reminder is due, a download finished. main.py hands it to the brain."""


_newest = max(CHATS.glob("*.md"), key=lambda p: p.stat().st_mtime, default=None)
last_activity = _newest.stat().st_mtime if _newest else 0.0  # when the last message was said, by anyone, across restarts
away = 0.0  # seconds between the user's latest message and the message before it


def transcript(who, text):
    """Every message goes into Chats/<date>.md: the record the user (and JARVIS, with read_file) can look back at."""
    global last_activity, away
    now = time.time()
    if who == "you":
        away = now - last_activity if last_activity else 0.0
    last_activity = now
    with (CHATS / f"{time.strftime('%Y-%m-%d')}.md").open("a", encoding="utf-8") as f:
        f.write(f"**{time.strftime('%H:%M')} {who}:** {text}\n\n")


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
