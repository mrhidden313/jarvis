"""Shared config (.env), JARVIS's own folder in Documents, settings, and the event bridge to the UI."""
import ctypes, itertools, json, os, re, threading, time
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
LOUDNESS = DATA / "loudness.json"  # how loud the user's own words come in on each mic (main.Api._usual): numbers only, no sound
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
# brain: classic (default since 2026-12-14: same flash-lite model, ~1.3 s a step against 4-6 s on the engine) = JARVIS's own loop;
# antigravity = every turn through the Antigravity SDK engine (the classic loop takes over when it can't answer).
# worker_backend: which worker takes a job: auto = the CLI on the Google sign-in first, then the SDK on the API keys; cli or sdk = that one first.
# browser, browser_profile: the user's own browser and profile folder, where they are signed in ("" = Chrome, its last-used profile).
# memory_review: when the memory looks after itself (notes.py): idle = after each conversation, daily, off = only on the button;
# memory_model: who reads the new chat for it: cloud = Gemini, local = Ollama; memory_limit: at most so many reviews a day.
# hotkey, hotkey_on: the push-to-talk key that works in every app (hotkey.py), and whether it is on.
# bar, bar_top, bar_at, bar_call: the mini bar on the desktop while the window is minimized (bar.py), whether it stays above other windows,
# the place it was dragged to, and what happens while another program uses the mic (a call, voice typing): pause = the bar hides, hands-free's mic
# is closed and JARVIS's voice waits (default since 16 Dec: it had answered what the user dictated to another app); hide = only the bar; show.
# aware...: what JARVIS says by itself (aware.py), off until the user wants it. pause: a time until which it keeps quiet; from, to: the quiet
# hours; skip: apps during which it never speaks up; often: minutes between two remarks; limit: remarks a day; brief: one at the start of the
# day. Three permissions of their own: window = read the text of a window, of the apps named in apps only; cloud = send that text to Gemini;
# keep = write the remarks into the chats.
# muted: the Mute button of hands-free; kept, so that a restart never opens a mic the user closed (15 Dec: it heard a song and played it).
# history: keep transcripts of the conversations; history_search: JARVIS may look things up in them; history_recall: it goes on after a restart where
# it was and knows the latest ones by name; history_keep: months after which they are deleted, 0 = never. private: nothing is kept of what is said now.
# interrupt: JARVIS falls silent when the user talks over it; off = only a stop word ends its talk. wake: when hands-free needs to hear "Jarvis" in
# a sentence: never, talking = while JARVIS talks or works, always.
# goals: staying at a task in rounds until it is complete (goal.py); goal_rounds, goal_minutes: after so many it stops and asks whether to go on.
# computer_scope: where the mouse and keyboard may be used: all apps, only the ones in computer_apps, all except those. computer_ask: before which steps
# of it to ask: mode = as mode says, send = always before sending, paying and deleting, all = before each.
settings = ({"voice": "male", "mode": "risky", "handsfree": False, "name": os.environ.get("USERNAME", ""),
             "memory": True, "search": True, "reminders": True, "youtube": True, "computer": False, "worker": False, "worker_effort": "low",
             "brain": "classic", "worker_backend": "auto", "echo": True,
             "vad": True, "vad_level": "medium", "turn": True, "turn_wait": "normal",
             "memory_review": "idle", "memory_model": "cloud", "memory_limit": "4", "browser": "", "browser_profile": "", "hotkey": "f9", "hotkey_on": True,
             "bar": True, "bar_top": True, "bar_at": None, "bar_call": "pause", "muted": False,
             "aware": False, "aware_pause": 0, "aware_from": "23:00", "aware_to": "07:00", "aware_skip": "", "aware_often": "60", "aware_limit": "4",
             "aware_brief": False, "aware_window": False, "aware_apps": "", "aware_cloud": False, "aware_keep": False,
             "history": True, "history_search": True, "history_recall": True, "history_keep": "0", "private": False,
             "interrupt": True, "wake": "never", "goals": True, "goal_rounds": "20", "goal_minutes": "60", "computer_scope": "all", "computer_apps": "", "computer_ask": "mode"}
            | (json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}))


def save(path, text):
    """Write then swap, so a crash mid-write never leaves a broken or half file."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def save_settings():
    save(SETTINGS, json.dumps(settings, indent=1))

_sink, _backlog, _waiting, _ids = None, [], {}, itertools.count(1)
watchers = []  # what else is told every event: the mini bar


def emit(event, **data):
    """Push an event to the UI; queued until the page has loaded."""
    for watcher in watchers:
        watcher(event, data)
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


# The secret bracket of memory.md (the user's wish, 15 Dec): what is between [SECRET] and [/SECRET] stays on this PC. The model is told the names
# only, and the application puts the value in where it is typed. A bracket that was never closed goes on to the end: better too much hidden
SECRET_BOX = re.compile(r"^\[SECRET\][^\n]*(?:\n|\Z)(.*?)(?:^\[/SECRET\][^\n]*(?:\n|\Z)|\Z)", re.S | re.M | re.I)
SECRET_HEAD = "[SECRET] Sirf is PC par. JARVIS naam dekhta hai, value likhte waqt yahan se uthata hai. Har line: - kis cheez ka: value"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


_told = {}  # passwords given in the box (password) that the user didn't want kept: known until JARVIS closes, and in no file


def secrets():
    """{what it is for: the value}: those of the secret bracket, and those told for now."""
    return _kept() | _told


def _kept():
    """The secret bracket. A line the user wrote without a colon counts too: its last word is the value."""
    box, found = SECRET_BOX.search(MEMORY.read_text(encoding="utf-8")) if MEMORY.exists() else None, {}
    for line in box[1].splitlines() if box else ():
        line = line.strip().removeprefix("- ")
        name, sep, value = line.partition(":") if ":" in line else line.rpartition(" ")
        if name.strip() and value.strip():
            found[name.strip()] = value.strip()
    return found


def save_secret(name, value):
    """Put one into the bracket, in place of an older one with the same name."""
    text = MEMORY.read_text(encoding="utf-8") if MEMORY.exists() else ""
    kept = {n: v for n, v in _kept().items() if n.lower() != name.lower()} | {name: value}
    box = "\n".join([SECRET_HEAD, *(f"- {n}: {v}" for n, v in kept.items()), "[/SECRET]"]) + "\n"
    save(MEMORY, SECRET_BOX.sub(lambda m: box, text, count=1) if SECRET_BOX.search(text) else (text.rstrip("\n") + "\n\n" + box).lstrip("\n"))


def secrets_in(text):
    """The names of the saved secrets whose value stands in this text. An email address alone is none."""
    return [n for n, v in secrets().items() if len(v) > 3 and not EMAIL.fullmatch(v) and re.search(rf"(?<!\w){re.escape(v)}(?!\w)", text)]


def hide(text):
    """The text without the values of the saved secrets: for what the model reads, says and writes in the chat (the user's rule, 16 Dec: JARVIS uses
    a password but never tells it). One of letters only, which may be any word, is only taken out of the bracket itself."""
    if "[SECRET]" in text.upper():
        text = SECRET_BOX.sub("[SECRET] (hidden) [/SECRET]\n", text)
    for name in secrets_in(text):
        if not (value := secrets()[name]).isalpha():
            text = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", "•••", text)
    return text


# Passwords, keys and card numbers never reach another file: not the log, not the chats
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----|\b(?:AIza[\w-]{30,}|AQ\.[\w-]{20,}|sk-[\w-]{16,}|"
                    r"gsk_\w{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16})", re.S)
PASSWORD_WORD = r"(?:\b(?:pass\s?(?:word|code|wort)|passwd|pwd)\b|پاس\s?ورڈ|पास\s?वर्ड)"
PASSWORD = re.compile(rf"({PASSWORD_WORD})(\W*(?:(?:is|hai|ہے|है)\b|=|:)?\W*)(\S+)", re.I)
PIN = re.compile(r"\b(pin|otp|cvv)\b(\D{0,12}?)(\d{3,8})\b", re.I)
CARD = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")


def _luhn(digits):
    total = sum(int(d) if i % 2 == 0 else (int(d) * 2 - 9 if int(d) > 4 else int(d) * 2) for i, d in enumerate(reversed(digits)))
    return total % 10 == 0


def redact(text, said=False):
    """The text without its secrets. said: a person's own sentence, where the password may stand anywhere ("739164, yeh password yaad
    rakho"): when it speaks of one, every word with digits in it goes too."""
    for name in secrets_in(text):
        text = re.sub(rf"(?<!\w){re.escape(secrets()[name])}(?!\w)", "[hidden]", text)
    text = SECRET.sub("[hidden key]", text)
    if said and re.search(PASSWORD_WORD, text, re.I):
        text = re.sub(r"(?=\S*\d)\S{3,}", "[hidden]", text)
    text = PASSWORD.sub(lambda m: m[1] + m[2] + "[hidden]", text)
    text = PIN.sub(lambda m: m[1] + m[2] + "[hidden]", text)
    # card numbers pass the Luhn check; a CNIC (12345-1234567-1) or a phone number is left as it is
    return CARD.sub(lambda m: "[hidden card]" if _luhn(re.sub(r"\D", "", m[0])) and not re.fullmatch(r"\d{5}-\d{7}-\d", m[0]) else m[0], text)


def log(kind, msg):
    t, msg = time.strftime("%H:%M:%S"), redact(str(msg), said=kind in ("you", "mic", "jarvis") or str(msg).startswith("say("))
    emit("log", t=t, kind=kind, msg=msg)
    if password_open() and kind in ("mic", "you"):  # what is said now may be the password
        msg = "(password ka waqt: yahan nahi likha jata)"
    if settings["private"] and kind not in ("sys", "llm", "tts", "ctx"):  # the panel shows it, the file doesn't keep it
        msg = "(private)"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d')} {t} {kind:6} {msg}\n")


def speak(text):
    """Say a line out loud now, while the work goes on; main.py puts JARVIS's voice here."""


def event(text):
    """Something happened that JARVIS should tell the user about: a reminder is due, a download finished. main.py hands it to the brain."""


_newest = max(CHATS.glob("*.md"), key=lambda p: p.stat().st_mtime, default=None)
last_activity = _newest.stat().st_mtime if _newest else 0.0  # when the last message was said, by anyone, across restarts
away = 0.0  # seconds between the user's latest message and the message before it


GAP = 3 * 3600  # seconds of silence after which the next word begins a new conversation
# the transcript of the conversation that goes on: after a restart the last one, if it isn't over yet. None: the next word begins a new one
conversation = _newest if _newest and len(_newest.stem) > 10 and time.time() - last_activity < GAP and settings["history_recall"] else None


def transcript(who, text):
    """Every word said and every step taken goes into the transcript of its conversation, Chats/<date>-<time>.md: the record that the user and
    JARVIS itself look back at (history.py). who: you, jarvis, event (the application), source (a page that was read), step (a tool and its result)."""
    global last_activity, away, conversation
    now = time.time()
    quiet = now - last_activity
    if who == "you":
        away = quiet if last_activity else 0.0
    last_activity = now
    if not settings["history"] or settings["private"]:
        return
    if not conversation or not conversation.exists() or quiet >= GAP:
        name, n = time.strftime("%Y-%m-%d-%H%M"), 2
        conversation = CHATS / f"{name}.md"
        while conversation.exists():
            conversation, n = CHATS / f"{name}-{n}.md", n + 1
    with conversation.open("a", encoding="utf-8") as f:
        f.write(f"**{time.strftime('%Y-%m-%d %H:%M')} {who}:** {redact(text, said=True)}\n\n")


def confirm(command, voice=False):
    """Show the command in the UI and wait for Haan/Nahi. No answer in 2 minutes counts as Nahi.
    voice: JARVIS asks out loud too (in these words, if they are given), and a spoken or typed "haan" or "nahi" counts as the button does (reply)."""
    key, done = next(_ids), threading.Event()
    _waiting[key] = [done, False, voice]
    emit("confirm", id=key, command=command)
    if voice:
        speak(voice if isinstance(voice, str) else "Is ke liye aap ki ijazat chahiye, screen par dekhein. Haan ya nahi?")
    done.wait(120)
    emit("confirmed")  # the card goes away, however it was answered
    return _waiting.pop(key)[1]


YES = frozenset("haan han haanji haa ji jee yes yeah ok okay theek thik bilkul zaroor kardo save sahi ہاں جی ٹھیک بالکل ضرور کردو صحیح سہی हाँ हां जी ठीक बिल्कुल ज़रूर सही".split())
NAY = frozenset("nahi nahin nai no mat cancel rehne نہیں نہ مت رہنے नहीं नही मत रहने".split())
WITH = frozenset("jarvis hai he kar karo do dein de den please plz bhai yaar yehi yahi yeh ye kaha bola maine ne tha ہے کر کرو دو دیں یہی یہ کہا بولا میں نے تھا "
                 "है कर करो दो दें यही यह ये कहा बोला मैंने ने था".split())  # may stand beside them


def password(name, place, again=False):
    """Ask the user for a password in a box of its own: typed there, or said out loud. It goes to the application alone, never to the model, the
    log or the chat. place: where it will be put; again: the one before was refused. Returns (value, keep it?); '' when the user gives none in 3 minutes."""
    key, done = next(_ids), threading.Event()
    _waiting[key] = [done, ("", False), True, "password"]
    emit("password", id=key, name=name, place=place, again=again, keep=not re.search(r"\b(code|otp)\b", name, re.I))  # a code works only once
    speak(f"{name} sahi nahi nikla. Sahi wala box mein type kar dein, ya bol dein." if again else f"{name} chahiye. Box mein type kar dein, ya bol dein.")
    done.wait(180)
    emit("passworded")
    return _waiting.pop(key)[1] or ("", False)


def password_open():
    """The key of the password box that is open, or None."""
    return next((k for k, w in list(_waiting.items()) if len(w) > 3 and not w[0].is_set()), None)


def give(key, value, keep=False):
    """The user's answer in that box."""
    if key in _waiting:
        _waiting[key][1] = (value, keep)
        _waiting[key][0].set()


def _spoken(text):
    """The password in a spoken sentence: its digits, or the one word of it that has digits; '' when there is none to be sure of. Words of letters
    only are left to the keyboard: the ears spell them in their own way."""
    words = [w for w in re.split(r"[\s,،]+", text.strip(" .!?؟۔।")) if re.search(r"\d", w) or w.lower() not in SAID_WITH and not re.fullmatch(PASSWORD_WORD, w, re.I)]
    value = "".join(words) if len(words) == 1 or all(w.isdigit() for w in words) else ""
    return value if len(value) > 2 and re.search(r"\d", value) else ""


SAID_WITH = WITH | frozenset("mera meri mere yeh ye woh wo is it its it's my the ka ki ke pass password passcode pin code otp number likho likh lagao laga daalo daal type enter "
                             "میرا میری یہ وہ کا کی کوڈ نمبر لکھو لکھ لگاؤ لگا ڈالو मेरा मेरी यह ये वो का की कोड नंबर लिखो लिख लगाओ लगा डालो".split())


def asking():
    """Whether a question that can be answered by voice is open."""
    return any(w[2] and not w[0].is_set() for w in list(_waiting.values()))


def reply(text, sure=True):
    """Take a spoken or typed yes or no, and nothing but that, as the answer to the open question. False when it is something else.
    sure: False when it was heard badly: a yes is then asked for once more."""
    words = set(re.split(r"[\s.,!?؟۔،।…-]+", text.lower())) - {""}
    if key := password_open():
        no = bool(words & NAY) and not words - NAY - WITH
        if no or _spoken(text):
            give(key, "" if no else _spoken(text))
            return True
        return False
    if not asking() or not words & (YES | NAY) or words - YES - NAY - WITH:
        return False
    if sure or words & NAY:
        settle(not words & NAY)
    else:
        speak("Saaf nahi suna. Dobara kahein: haan ya nahi?")
    return True


def settle(ok):
    """Answer the questions that can be answered by voice."""
    for key in [k for k, w in list(_waiting.items()) if w[2]]:
        answer(key, ok)


def allowed(action, risky=True):
    """Ask Haan/Nahi as the command mode in Settings says; True means go ahead."""
    mode = settings["mode"]
    return mode == "none" or (mode == "risky" and not risky) or confirm(action)


def answer(key, ok):
    if key in _waiting and len(_waiting[key]) > 3:  # a yes is no password; anything else closes the box
        return None if ok else give(key, "")
    if key in _waiting:
        _waiting[key][1] = bool(ok)
        _waiting[key][0].set()
