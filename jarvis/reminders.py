"""Reminders and scheduled tasks, kept in Documents/JARVIS Home/reminders.json so they survive a restart.
A reminder that came due while JARVIS was closed is told at the next start, marked late."""
import json, secrets, threading
from datetime import datetime, timedelta
from . import core

REPEATS = {"once": None, "hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekdays": timedelta(days=1), "weekly": timedelta(weeks=1)}
FORMAT = "%Y-%m-%d %H:%M"
_lock = threading.Lock()  # the agent adds and removes while the clock in main.py takes due ones


def _load():
    return json.loads(core.REMINDERS.read_text(encoding="utf-8")) if core.REMINDERS.exists() else []


def _save(items):
    items.sort(key=lambda r: r["at"])
    core.save(core.REMINDERS, json.dumps(items, ensure_ascii=False, indent=1))
    core.emit("reminders")  # the Settings page refreshes its list


def _next(at, repeat, now):
    """The first time after now that a repeating reminder comes again."""
    step = REPEATS[repeat]
    while at <= now or (repeat == "weekdays" and at.weekday() >= 5):  # weekdays: Saturday and Sunday are skipped
        at += step
    return at


def upcoming():
    with _lock:
        return _load()


def add(when, text, repeat="once", now=None):
    """when: 'YYYY-MM-DD HH:MM' local time. Returns the saved reminder; raises ValueError with a reason the model can act on."""
    now = now or datetime.now()
    if repeat not in REPEATS:
        raise ValueError(f"repeat must be one of: {', '.join(REPEATS)}")
    if not text.strip():
        raise ValueError("say what to remind or do")
    try:
        at = datetime.strptime(when.strip().replace("T", " ")[:16], FORMAT)
    except ValueError:
        raise ValueError(f"when must look like {now:%Y-%m-%d} 17:30") from None
    if at <= now:
        if repeat == "once":
            raise ValueError(f"{at:%d %b %H:%M} has already passed (it is now {now:%d %b %H:%M})")
        at = _next(at, repeat, now)
    elif repeat == "weekdays" and at.weekday() >= 5:
        at = _next(at, repeat, now)
    item = {"id": secrets.token_hex(2), "at": at.strftime(FORMAT), "repeat": repeat, "text": text.strip()}
    with _lock:
        items = _load()
        items.append(item)
        _save(items)
    return item


def remove(key):
    """key: an id, or words from the text. Returns the removed reminders."""
    key = key.strip().lower()
    with _lock:
        items = _load()
        gone = [r for r in items if key and (r["id"] == key or key in r["text"].lower())]
        if gone:
            _save([r for r in items if r not in gone])
    return gone


def due(now=None):
    """Takes the reminders whose time has come: one-offs are removed, repeating ones move to their next time.
    Each comes back with 'late' = minutes past its time (JARVIS was closed, or the PC was asleep)."""
    now = now or datetime.now()
    with _lock:
        items, fired = _load(), []
        for r in items:
            at = datetime.strptime(r["at"], FORMAT)
            if at <= now:
                fired.append(r | {"late": int((now - at).total_seconds() // 60)})
                if r["repeat"] != "once":
                    r["at"] = _next(at, r["repeat"], now).strftime(FORMAT)
        if fired:
            _save([r for r in items if not (r["repeat"] == "once" and any(f["id"] == r["id"] for f in fired))])
    return fired


def describe(r):
    at = datetime.strptime(r["at"], FORMAT)
    return f"{at:%a %d %b %H:%M}{'' if r['repeat'] == 'once' else ' (' + r['repeat'] + ')'}: {r['text']} [id {r['id']}]"
