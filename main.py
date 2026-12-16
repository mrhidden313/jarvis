"""JARVIS v2. Run:  .venv/Scripts/python main.py   (or double-click RUN.bat)"""
import base64, itertools, json, os, queue, re, statistics, threading, time
from collections import deque
from pathlib import Path
import webview
from jarvis import aware, bar, core, echo, goal, history, hotkey, notes, presence, reminders, tools, turn, uia, vad, voice, worker
from jarvis.agent import Agent

HEARD = core.ROOT / "heard"
# Hands-free drops speech only when it is surely from far off: this much quieter than the user's own usual speech. A headset mic sits
# ~5 cm from the mouth, so a voice from across the room comes in 25-35 dB lower; in the 2026-12-14 recordings the user spoke at
# 50-61 dB and the quietest words that may have been theirs were ~14 dB under that. 18 dB down is then a far voice with roughly 75%
# certainty (an estimate, still to check with a real far voice), the user's own bar for dropping anything.
FAR_DB = 18
# and JARVIS breaks off its own talk only for a voice that is surely near: at most this much under the usual. In 197 of the user's utterances
# (15-16 Dec) their own words lay at 57-78 dB (median 67), the room's talk at 36-47, next to nothing in between: 12 dB down cuts between them
NEAR_DB = 12
LEARN = 3  # the first utterances on a mic are always taken: they set what "usual" is
# seconds of speech Silero must find in a recording whose live transcript came back empty before it is transcribed once more: the user's
# lost words (15 Dec) held 0.48 and 1.1 s of speech, the noise clips under 0.4 s (a far voice is skipped by FAR_DB); without Silero
# nothing is retried, since Gemini writes out words for noise
SPOKEN = 0.4
# a text with fewer words than this for a second of speech (of at least THIN_FROM s) is probably half of it: whole sentences had 3 to 6, muffled
# ones 0.5 to 0.9 (16 Dec). Listening once more may take AGAIN s when there is a text already: a busy Gemini took 17
THIN, THIN_FROM, AGAIN = 1.5, 3, 6
FOLLOW_UP = 15  # seconds after JARVIS's words in which an answer needs no "Jarvis", when the user has set that it is always needed


def _app(program):
    """A program's name for the user: "Antigravity IDE.exe" without the end."""
    return program.removesuffix(".exe")


class Api:
    """What the page calls as window.pywebview.api.<name>(); each call runs on its own thread. Names starting with _ stay private."""

    def __init__(self):
        self._agent, self._inbox = Agent(), queue.Queue()
        self._ptt = (False, 0)  # latest (pressed, time in ms) of Space, the mic button or the global key: one recording at a time
        self._key, self._key_t, self._key_test = hotkey.Hotkey(self._key_down, self._key_up), 0, None
        self._quiet = threading.Event()  # set while JARVIS is neither working nor talking: hands-free may listen
        self._quiet.set()
        self._handsfree_thread, self._muted = None, core.settings["muted"]
        self._edge = False  # the page is playing the Edge voice, which echo cancellation can't hear
        # the mic in use, and how loud (dB) the user's last words on it were; kept per mic on this PC, so a restart needn't learn them again
        self._mic, self._voices = None, deque(maxlen=10)
        self._known = json.loads(core.LOUDNESS.read_text(encoding="utf-8")) if core.LOUDNESS.exists() else {}
        # Talking over JARVIS in hands-free: its voice is held from the user's first words until it is clear what they are (_heard)
        self._held, self._drop = threading.Event(), threading.Event()  # silent for now; the line being spoken isn't wanted any more
        self._holder, self._lock = 0, threading.Lock()  # the number of the recording that holds it
        self._line, self._unheard = None, ""  # the line being spoken; what the user didn't hear of one that new words ended
        # Lines to speak, in order: updates while JARVIS works (the say tool), then the reply. Each line carries its turn,
        # and a newer turn (a new message, or Space pressed) silences every older line at once.
        self._lines, self._turn, self._working = queue.Queue(), 0, 0
        core.speak, core.event = self._update, self._event
        # the words of the task at hand; the turn whose lines aren't spoken ("chup"); when JARVIS last finished talking; a private talk ends with this reply
        self._task, self._hushed, self._spoke, self._unprivate = "", -1, 0.0, False
        self._length = 0.0  # seconds of the latest recording
        self._called = -1  # the turn the user began by typing or with the key while another app had the mic: its answer is spoken all the same
        self._window = None  # JARVIS's own window, once it is made
        self._bar = bar.Bar(core.settings, {"mute": self._bar_mute, "stop": self._bar_stop, "open": self._open, "mic": self._bar_mic,
                                            "answer": self._bar_answer, "moved": self._bar_moved})
        core.watchers.append(self._bar.heard)
        core.watchers.append(self._password_asked)
        self._escape = hotkey.Escape(self._emergency)
        tools.overlay.aside = self._hands
        tools.listening, tools.private = self._held.is_set, self.private
        goal.decide = lambda prompt, schema: self._agent.review(prompt, schema, "goal")
        # a goal takes the keyboard for its next message only while JARVIS is free and the user speaks neither to it nor into another app
        goal.busy = lambda: not self._quiet.is_set() or self._ptt[0] or self._held.is_set() or self._in_call()
        self._aware = aware.Aware(self._remark, lambda prompt, schema: self._agent.review(prompt, schema, "aware"))
        threading.Thread(target=self._watch, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._speaker, daemon=True).start()
        threading.Thread(target=self._clock, daemon=True).start()
        threading.Thread(target=voice.warm, daemon=True).start()  # the voice's Gemini clients take ~1 s each to make
        threading.Thread(target=lambda: (vad.load(), turn.load()), daemon=True).start()  # Silero and Smart Turn, before the first word
        if self._agent.on_engine():
            self._agent.engine.warm()  # the Antigravity engine takes ~2.5 s to start: not on the first question
        if self._agent.recall():  # the last conversation isn't over: JARVIS goes on where it was
            core.log("ctx", f"Pichhli baat-cheet jaari hai: {core.conversation.stem}")
            self._replay()
        if core.settings["handsfree"]:
            self._listen()
            if self._muted:
                core.log("mic", "Mute pehle se laga hai: mic band. Unmute dabane par sunega")
        if error := self.hotkey()["error"]:
            core.log("err", f"Global shortcut: {error}")
        goal.wake()

    def send(self, text, kind="user"):
        """A message from the user. kind "unclear": heard badly, so it is no yes to a question, and nothing is done on it before one."""
        if self._replied(text, kind != "unclear"):
            return
        if voice.stops_all(text):
            self._note(text)
            self.stop_all()
            return
        if voice.hushes(text) and self._agent.busy() and (self._line or voice.is_stop(text)):  # "chup": only the voice; the task goes on in silence
            self._note(text, "sirf awaaz band, kaam jaari")
            self._hushed = self._turn
            self._skip()
            return
        if voice.is_stop(text) or voice.stops_first(text) and self._quiet.is_set():  # while JARVIS itself does nothing, "ruko, ..." means the goal
            goal.stop_all()
        if voice.is_stop(text) or voice.hushes(text) and self._line:  # "ruko", "bas karo", "stop": nothing new to do
            self._stop()
            self._note(text)
            if left := [job for job in self.running() if job["id"] != "now"]:
                core.emit("message", role="note", text="⏳ Peeche abhi chal raha hai: " + "; ".join(f"{j['id']} {j['what'][:60]}" for j in left)
                          + '. Rokna ho to "sab kaam rok do" kahein, ya Settings > Rokna.')
            return
        if core.password_open() and len(text.split()) <= 3:  # the password, perhaps, but not heard clearly enough to be sure of it
            core.emit("message", role="note", text="🔒 Password saaf samajh nahi aaya: box mein type kar dein.")
            return
        core.settle(False)  # something else was said: that ends the task, and with it the question it asked
        self._turn += 1  # a new message silences what JARVIS was saying and ends its task at the next step
        self._called = self._turn if self._in_call() else -1
        self._quiet.clear()
        if self._unheard and voice.is_go_on(text):  # "haan, aage bolo" after "ruko": the rest of it, word for word and at once
            self._note(text, "jahan ruka tha wahin se")
            self._working = self._turn
            self._lines.put((self._turn, self._unheard, True))
            return
        self._inbox.put((self._turn, text, kind))

    def _note(self, text, how=""):
        """The user's words are shown and kept, without going to the brain as a message."""
        core.log("you", f"{text}  ({how})" if how else text)
        core.transcript("you", text)
        core.emit("message", role="user", text=core.hide(text))

    # What runs, and ending one thing or all of it (Settings > Rokna, "sab kaam rok do", Esc)
    def running(self):
        """[{id, what}]: the task at hand, the goals, the background jobs, the downloads."""
        goals = goal.recent()
        now = [{"id": "now", "what": self._task}] if self._task and self._working == self._turn and not self._quiet.is_set() else []
        return (now + [{"id": g["id"], "what": g["what"]} for g in goals]
                + [{"id": j["id"], "what": j["goal"]} for j in worker.recent() if j["status"] in worker.LIVE and j["id"] not in [g["job"] for g in goals]]
                + [{"id": f"#{n}", "what": f"Download: {j['title']}"} for n, j in list(tools._jobs.items()) if j["state"] == "downloading"])

    def stop_one(self, key):
        core.log("mic", f"Settings: {key} roka")
        if key == "now":
            self._stop()
        elif key.startswith("#"):
            tools._jobs[int(key[1:])]["stop"].set()
        elif key.startswith("g"):
            goal.stop(key)
        else:
            worker.cancel(key)

    def stop_all(self):
        """The voice, the task, every goal, background job and download. What they have done by then stays done."""
        ended = self.running()
        self._stop()
        for job in ended:
            if job["id"] != "now":
                self.stop_one(job["id"])
        core.log("mic", f"Sab roka: {', '.join(j['id'] for j in ended) or 'kuch nahi chal raha tha'}")
        self._quiet.clear()
        self._working = self._turn
        self._lines.put((self._turn, "Sab rok diya." if ended else "Kuch chal hi nahi raha tha.", True))  # what ran in the background can't be seen to stop
        core.emit("message", role="note", text="🛑 Sab rok diya" + (": " + "; ".join(j["what"][:60] for j in ended) if ended else "")
                  + ". Jo ho chuka tha woh wapas nahi hota.")

    def _hands(self, on):
        """JARVIS starts or ends using the mouse and keyboard: the mini bar makes way, and Esc is the emergency stop for as long as the glow shows."""
        self._escape.watch(on)
        self._bar.step_aside(on)

    def _emergency(self):
        core.log("mic", "Esc: emergency stop, mouse aur keyboard chhor diye")
        self._stop()
        goal.stop_all()
        tools.overlay.hide()
        core.emit("message", role="note", text="🛑 Esc: JARVIS ne mouse aur keyboard foran chhor diye. Jo ho chuka tha woh wapas nahi hota.")

    def _stop(self):
        """The talk and the task end, and nothing new starts."""
        core.settle(False)
        self._turn += 1
        core.emit("state", value="idle")

    def _replied(self, text, sure=True):
        """Whether this was the "haan" or "nahi" to an open question: the task that asked then goes on."""
        secretly = core.password_open()
        if secretly and not sure:  # it may be the password: neither for the chat nor for the task
            core.emit("message", role="note", text="🔒 Password saaf samajh nahi aaya: box mein type kar dein.")
            return True
        if not core.reply(text, sure):
            return False
        if secretly:
            self._note("(password ka jawab)")
        else:
            self._note(text, "ijazat ka jawab")
        return True

    def ptt(self, down, t, by="Space"):
        """Space or the mic button: held = recording, released = send. t orders a press and release that reach Python out of order."""
        if not (down and core.settings["handsfree"]) and self._claim(down, t) and down:
            self._talk(t, by)

    def _claim(self, down, t):
        """Take a press or release; False for a late one, and for a press while another button already records."""
        if t <= self._ptt[1] or down and self._ptt[0]:
            return False
        self._ptt = (down, t)
        return True

    def _talk(self, t, by):
        """Record while the press of time t lasts, then send what was said. by: the button, for the log."""
        if not core.asking():
            self._turn += 1  # talking over JARVIS cuts off its voice, and its task at the next step
        core.log("mic", f"{by} dabi hai: sun raha hoon")
        core.emit("state", value="listening")
        try:
            text, level, sure = self._hear(lambda: self._ptt != (True, t), hold=True)
            if text:
                self._learn(level)  # who holds the button is surely the user
        except Exception as e:  # no mic or Gemini out: show it instead of staying on "listening"
            core.log("err", f"Awaz: {e}")
            text, sure = "", True
        if self._ptt == (True, t):  # the recording ended first (30 s, or no mic), or the release got lost: the next press counts again
            self._ptt = (False, t)
        if text:
            self.send(text, "user" if sure else "unclear")
        else:
            core.emit("state", value="idle")

    def _key_down(self):
        """The global key went down, in any app. Hands-free hears anyway; on Mute, or while another app has the mic, the held key still lets one
        thing through."""
        self._key_t = int(time.time() * 1000)
        if not self._key_test and (self._muted or self._in_call() or not core.settings["handsfree"]) and self._claim(True, self._key_t):
            threading.Thread(target=self._talk, args=(self._key_t, f"Global key {hotkey.label(core.settings['hotkey'])}"), daemon=True).start()

    def _key_up(self):
        if self._key_test:
            self._key_test.put(time.time() - self._key_t / 1000)
        elif self._ptt == (True, self._key_t):  # its own press, not one of Space meanwhile
            self._claim(False, self._key_t + 1)

    # Settings > Aam > Global shortcut
    def hotkey(self, combo=None, on=None):
        """What the Settings show of it; with combo or on, change it first. One that can't be had leaves all as it was."""
        now = {k: core.settings[k] for k in ("hotkey", "hotkey_on")}
        new = {"hotkey": now["hotkey"] if combo is None else combo, "hotkey_on": now["hotkey_on"] if on is None else on}
        if new["hotkey_on"] and not new["hotkey"]:
            new["hotkey"] = hotkey.DEFAULT  # switched on again after it was cleared
        error = self._key.use(new["hotkey"] if new["hotkey_on"] else "")
        if error and new != now:
            self._key.use(now["hotkey"] if now["hotkey_on"] else "")
        elif new != now:
            core.settings.update(new)
            core.save_settings()
            core.log("sys", f"Global shortcut: {hotkey.label(new['hotkey']) if new['hotkey_on'] else 'off'}")
        return {"key": hotkey.label(core.settings["hotkey"]), "on": core.settings["hotkey_on"], "error": error}

    def hotkey_free(self):
        """Give the key back while the Settings wait for a new one: Windows would not let the page see it."""
        self._key.use("")

    def hotkey_test(self):
        """Wait up to 10 s for one press, in any app. Nothing is recorded."""
        self._key_test = queue.Queue()
        try:
            return f"✅ Key kaam kar rahi hai: {self._key_test.get(timeout=10):.1f} second dabi rahi."
        except queue.Empty:
            return "Key nahi dabi (10 second intezar kiya)."
        finally:
            self._key_test = None

    def mute(self, on):
        """The Mute button of hands-free: the mic stays closed until it is pressed again. Work, voice and typing go on, and what was said
        before the press still counts. It stays after a restart."""
        self._muted = core.settings["muted"] = bool(on)
        core.save_settings()
        core.log("mic", "Mute: mic band, kuch nahi sunta" if on else "Unmute: phir sun raha hoon")

    # The mini bar (bar.py): its buttons, and what it shows besides the events
    def _bar_mute(self):
        self.mute(not self._muted)
        core.emit("mute", on=self._muted)  # the page's own button follows
        self._tell_bar()

    def _bar_stop(self):
        core.log("mic", "Mini bar: Stop dabaya")
        self._stop()
        goal.stop_all()

    def _bar_mic(self, press):
        self.ptt(press == "down", int(time.time() * 1000), "Mini bar ka mic")

    def _bar_answer(self, words):
        key, answer = words.split()
        core.answer(int(key), answer == "yes")

    def _bar_moved(self, words):
        core.settings["bar_at"] = [int(n) for n in words.split()]
        core.save_settings()

    def _open(self):
        """Back to the window, as large as it was."""
        uia.activate(self._window.native.Handle.ToInt64())

    def _password_asked(self, event, data):
        """The box for a password has to be seen: JARVIS's window comes to the front with it."""
        if event == "password" and self._window:
            self._open()

    def password(self, key, value, keep=False):
        """What was typed into that box ('' = Cancel). It is written nowhere."""
        core.give(key, value, keep)

    def _tell_bar(self):
        job = next((g["what"] for g in goal.recent()), "") or next((f"Kaam{f' {j['done']}/{j['total']}' if j['total'] else ''}: {j['step'] or j['goal']}"
                    for j in worker.recent() if j["status"] in worker.LIVE), "") or tools.downloading()
        self._bar.tell(hands=core.settings["handsfree"], muted=self._muted, woman=core.settings["voice"] == "female", job=job,
                       key=hotkey.label(core.settings["hotkey"]) if core.settings["hotkey_on"] else "")

    def _in_call(self):
        """Whether JARVIS neither listens nor talks because another app uses the mic: a call, voice typing (Settings > Aam > Mini bar)."""
        return bool(self._bar.call) and core.settings["bar_call"] == "pause"

    def _theirs(self, pcm):
        """The app a recording that has just ended was really spoken to, or ''. Windows tells the moment that app opened the mic: what was said
        before it was said to JARVIS and counts."""
        if core.settings["bar_call"] != "pause":
            return ""
        began = time.time() - len(pcm) / 2 / voice.RATE
        app, opened = presence.mic_user(began)
        return app if app and (vad.seconds(pcm[:max(0, round((opened - began) * voice.RATE)) * 2]) or 0) < SPOKEN else ""

    def _watch(self):
        """Every 0.5 s: does another program use the mic; every 2 s the jobs on the bar, and awareness. A feature that is off has nothing looked up
        for it."""
        paused = False
        for n in itertools.count():
            try:
                wanted = core.settings["bar"] or core.settings["aware"] or core.settings["bar_call"] == "pause"
                call = presence.in_call() if wanted else ""
                if call != self._bar.call:
                    self._bar.call = call
                    self._bar.refresh()
                if paused != self._in_call():
                    paused = not paused
                    core.log("mic", f"{_app(call)} mic use kar rahi hai: JARVIS chup hai aur nahi sun raha" if paused else "Mic wapas mil gaya: JARVIS phir haazir")
                    core.emit("elsewhere", app=_app(call) if paused else "")
                if n % 4:
                    time.sleep(0.5)
                    continue
                if self._bar.minimized:
                    self._tell_bar()
                if core.settings["aware"]:
                    self._aware.tick(self._busy(), call)
            except Exception as e:  # one bad look must not end the watch
                core.log("err", f"Mini bar / awareness: {type(e).__name__}: {e}")
            time.sleep(0.5)

    def _busy(self):
        """Whether a word from JARVIS itself would come in between: it works or talks, the user speaks, or they spoke a minute ago."""
        return not self._quiet.is_set() or self._ptt[0] or self._held.is_set() or time.time() - core.last_activity < 60

    def _remark(self, text, why):
        """JARVIS says something by itself (aware.py): words only, no tool runs for it."""
        core.emit("message", role="jarvis", text=f"💡 {text}\n(Abhi kyun: {why})")
        core.log("aware", "Khud se ek baat kahi; wajah chat mein aur Settings > Awareness mein hai")  # the log is kept, the words need not be
        if core.settings["aware_keep"]:
            core.transcript("jarvis", f"{text} (khud se, wajah: {why})")
        self._agent.recent.append(f"JARVIS, by itself, because {why}: {text[:300]}")
        self._quiet.clear()
        self._working = self._turn
        self._lines.put((self._turn, text, True))

    # Settings > Awareness
    def aware_status(self):
        return aware.status(self._aware, self._busy(), self._bar.call)

    def aware_pause(self, minutes):
        aware.pause(minutes)

    def aware_reset(self):
        aware.reset()
        core.log("aware", "Reset: ginti aur 'yeh bata chuka hoon' wali fehrist saaf")

    def aware_open(self):
        """The programs with an open window, to choose from."""
        return sorted({name.removesuffix(".exe") for w in uia.windows() if (name := presence.front(w.hwnd))})

    def computer_open(self):
        """The programs with an open window, by the names that Settings > Rokna knows them by."""
        return sorted({w.app for w in uia.windows() if w.app})

    # Settings > Baat-cheet: the transcripts
    def history_list(self, words=""):
        """The conversations, or with words the places where they were said."""
        if words.strip():
            return [{"id": h["id"], "n": h["n"], "when": h["at"], "what": f"{h['who']}: {history.excerpt(h['text'], words)}"} for h in history.search(words, count=25)]
        return [{"id": h["id"], "n": 0, "when": h["to"], "what": f"{h['title']}\n{h['count']} messages", "now": bool(core.conversation and h["id"] == core.conversation.stem)}
                for h in history.listing()[:100]]  # older ones are found by searching

    def history_show(self, key, n=0):
        return history.show(key, str(n or ""), room=40_000)

    def history_resume(self, key):
        """Go on with an old conversation: its end is what the brain starts from, and the chat shows its last words."""
        self._stop()
        history.resume(key)
        if core.conversation:
            self._agent.recall()
        else:  # a day file from before the transcripts
            self._agent.reset()
            self._agent.summary = "The user goes on with this earlier conversation, a record of what is done already:\n" + history.show(key, room=3000)
        core.log("ctx", f"Purani baat-cheet jaari: {key}")
        self._replay(key)

    def history_linked(self, key):
        """How many lines of the memory rest on this conversation alone."""
        return len(notes.linked({at for at, _, _ in history.read(history._path(key))}))

    def history_delete(self, key, lines=False):
        now = core.conversation and core.conversation.stem == key
        notes.forget_chat(f"{key}.md", history.delete(key), lines)
        if now:
            self._agent.reset()
        core.log("sys", "Ek baat-cheet mitayi gayi" + (", us se bani memory ki lines bhi" if lines else ""))

    def history_old(self, months):
        return len(history.older(months))

    def _prune(self):
        for key in history.older(core.settings["history_keep"]):
            notes.forget_chat(f"{key}.md", history.delete(key), False)
            core.log("sys", f"Purani baat-cheet mitayi (Settings ki muddat): {key}")

    def _replay(self, key=""):
        rows = history.tail(core.CHATS / f"{key or core.conversation.stem}.md", 20)
        core.emit("replay", rows=[["user" if who == "you" else "jarvis", text] for who, text, _ in rows])

    def private(self, on):
        """A private talk: from now on nothing that is said is kept. When it ends, it is gone from the brain too; asked for by voice, after the reply."""
        if on == core.settings["private"]:
            return
        if not on and self._agent.busy():
            self._unprivate = True
            return
        self._unprivate = False
        core.settings["private"] = on
        core.save_settings()
        if not on:
            self._unheard = ""
            self._agent.recall()  # back to what was before it
        core.log("sys", "Private baat-cheet: shuru, kuch save nahi hoga" if on else "Private baat-cheet khatam: JARVIS use bhool gaya, ab phir save hota hai")
        core.emit("private", on=on)

    def bar_status(self):
        return {"on": core.settings["bar"], "call": _app(self._bar.call), "quiet": self._in_call(), "moved": bool(core.settings["bar_at"])}

    def played(self):
        """The page finished playing a reply."""
        self._edge, self._spoke = False, time.time()
        self._quiet.set()

    def answer(self, key, ok):
        core.answer(key, ok)

    def setup(self):
        return {**core.settings, "folder": str(core.DATA), "tools": [[f.__name__, re.split(r"\.\s", f.__doc__, maxsplit=1)[0]] for f in tools.active()]}  # "Word .docx" is no sentence end

    def set(self, key, value):
        if key not in core.settings:
            return
        core.settings[key] = value
        if key == "handsfree":
            self._muted = core.settings["muted"] = False  # switching it on means listen
        core.save_settings()
        if key in tools.FEATURES.values():
            core.log("sys", f"Feature {key}: {'on' if value else 'off'}")
        if key == "handsfree" and value:
            self._listen()
        if key == "brain":
            core.log("sys", f"Dimagh: {'Antigravity SDK' if value == 'antigravity' else 'classic (JARVIS ka apna loop)'}")
            if self._agent.on_engine():
                self._agent.engine.warm()
        if key == "worker_backend":
            core.log("sys", f"Worker ka pehla raasta: {value}")
        if key == "echo":
            echo.reset()
            core.log("sys", f"Echo cancellation: {'on' if value else 'off'}")
        if key in ("vad", "vad_level"):  # the next recording uses it
            core.log("sys", f"Speech detection (Silero): {'on' if core.settings['vad'] else 'off'}, {core.settings['vad_level']}")
        if key in ("turn", "turn_wait"):  # the next recording uses it
            core.log("sys", f"Baat poori hone ki pehchan (Smart Turn): {'on' if core.settings['turn'] else 'off'}, {core.settings['turn_wait']}")
        if key == "aware":
            core.log("sys", f"Awareness: {'on' if value else 'off'}")
            if not value:
                self._aware.off()
        if key == "history_keep":
            self._prune()
        if key.startswith("history") or key in ("interrupt", "wake", "computer_scope", "computer_ask", "goal_rounds", "goal_minutes"):
            core.log("sys", f"{key}: {value}")
        if key.startswith("bar"):  # bar_at: None puts it back where it started
            self._bar.refresh()
            core.log("sys", f"Mini bar: {'on' if core.settings['bar'] else 'off'}, call mein: {core.settings['bar_call']}")
        if key in ("browser", "browser_profile"):
            core.log("sys", f"Browser: {core.settings['browser'] or 'Chrome'}, profile {core.settings['browser_profile'] or '(browser ki apni)'}")

    def browsers(self):
        """Settings > Aam > Browser: {browser: [[profile folder, its name], ...]}."""
        return {name: list(profiles.items()) for name, (_, profiles) in tools.browsers().items()}

    # Settings > Aam > Echo cancellation
    def echo_status(self):
        return echo.status()

    def vad_status(self):
        return vad.status()

    def turn_status(self):
        return turn.status()

    def echo_test(self):
        try:
            return voice.echo_test()
        except Exception as e:  # no mic or speaker
            core.log("err", f"Echo test: {e}")
            return {"text": f"Test nahi ho saka: {e}"}

    def memory_text(self):
        return core.MEMORY.read_text(encoding="utf-8") if core.MEMORY.exists() else tools.MEMORY_HEAD

    def save_memory(self, text, sure=False):
        """Returns '' once saved, or the line that looks like a password outside the secret bracket."""
        odd = notes.save_manual(text, sure)
        core.log("sys", "Memory save nahi hui: ek line mein password lagta hai" if odd else "Memory save ho gayi (Settings se)")
        return odd

    # Settings > Memory: the part that looks after itself
    def memory_status(self):
        return notes.status()

    def memory_review(self):
        return notes.review(self._agent.review)

    def memory_pin(self, file):
        notes.pin(file)

    def memory_delete(self, file):
        notes.backup("topic note mitane se pehle")
        notes.delete(file)

    def memory_settle(self, a, b, keep):
        notes.settle(a, b, keep)

    def memory_restore(self, name=""):
        return notes.restore(name)

    def memory_clear_backups(self):
        notes.clear_backups()

    def reminder_list(self):
        return [r | {"label": reminders.describe(r).split(" [id")[0]} for r in reminders.upcoming()]

    def remove_reminder(self, key):
        reminders.remove(key)

    def open_folder(self, name=""):
        os.startfile(core.DATA / name)

    # Settings > Antigravity: the brain, and the background worker on its two backends
    def worker_status(self):
        return worker.status() | {"on": core.settings["worker"], "effort": core.settings["worker_effort"], "brain": core.settings["brain"],
                                  "engine_on": self._agent.on_engine()}

    def worker_connect(self):
        threading.Thread(target=worker.connect, daemon=True).start()  # install and sign-in take minutes; steps come as events

    def worker_switch(self):
        threading.Thread(target=worker.switch_account, daemon=True).start()  # sign out, then the browser sign-in for another account

    def worker_code(self, code):
        worker.send_code(code)

    def worker_open(self, url):
        if str(url).startswith("https://"):  # only a web link: startfile would also run a program path
            os.startfile(url)

    def worker_disconnect(self):
        worker.logout()
        self.set("worker", False)

    def worker_jobs(self):
        return worker.recent()

    def worker_cancel(self, key):
        return worker.cancel(key)

    def reset(self):
        self._agent.reset()
        core.conversation = None  # the next word begins a new transcript
        core.log("ctx", "Nayi baat-cheet shuru")

    def _listen(self):
        if not (self._handsfree_thread and self._handsfree_thread.is_alive()):
            self._handsfree_thread = threading.Thread(target=self._handsfree, daemon=True)
            self._handsfree_thread.start()

    def _handsfree(self):
        """Voice mode on: always listening, also while JARVIS works or talks, and nothing said is dropped (the user's rule, 2026-12-15):
        while a task runs the words join it at its next step, otherwise they are a new message. The one exception is speech that is
        surely from far off (_far): someone else in the room, or a TV."""
        # shortcut: every burst of speech costs one Gemini call, even if it isn't for JARVIS; add a local wake word if the quota runs out
        core.log("mic", "Hands-free on: seedha bolein, 'Jarvis' kehna zaroori nahi")
        # what was recorded is understood on a thread of its own: that takes 0.5-3 s, in which the mic must not be closed
        takes, n = queue.Queue(), 0
        reader = threading.Thread(target=self._understand, args=(takes,), daemon=True)
        reader.start()
        while core.settings["handsfree"]:
            if self._muted or self._ptt[0] or self._in_call():  # _ptt: unmuted while the global key still records
                time.sleep(0.1)
                continue
            n, take = n + 1, None
            try:
                take = self._record(lambda: self._muted or self._in_call() or not core.settings["handsfree"], wait=n)
            except Exception as e:  # mic unplugged: say so, wait, try again
                core.log("err", f"Awaz: {e}")
                core.emit("state", value="idle")
                self._go_on(n)
                time.sleep(3)
                continue
            if take and (app := self._theirs(take[0])):
                core.log("mic", f"(yeh {_app(app)} se kaha gaya tha, JARVIS se nahi: chhod diya)")
                take[1].feed(None)
                core.emit("hearing", text="")
                take = None
            if take:
                takes.put((n, take))
            else:
                self._go_on(n)
        takes.put(None)
        reader.join()
        core.log("mic", "Hands-free off: Space daba kar bolein")

    def _understand(self, takes):
        """Hands-free's recordings, one after another in the order they were spoken."""
        while item := takes.get():
            n, take = item
            try:
                text, level, sure = self._read(*take)
                if text:
                    self._heard(text, level, sure)
            except Exception as e:  # Gemini out
                core.log("err", f"Awaz: {e}")
                core.emit("state", value="idle")
            self._go_on(n)

    def _go_on(self, n):
        """Recording n is dealt with: JARVIS's voice goes on where it was, if the words didn't end its line and no later one holds it."""
        with self._lock:
            if self._holder <= n:
                self._held.clear()

    def _heard(self, text, level, sure=True):
        """Hands-free: what becomes of the words just heard. If JARVIS was talking, its voice waits for this: a nod ("hmm, theek hai"), a
        far voice or noise leave its talk as it was; anything else ends it, and the brain is told what the user didn't hear of it.
        sure: False when they were heard badly (_read): then they are no yes, and nothing is done on them before one."""
        stop = voice.is_stop(text) or voice.stops_all(text) or bool(self._line) and voice.hushes(text)
        if self._edge and echo.on() and not stop:  # the mic may be hearing JARVIS itself
            core.log("mic", f"(Edge awaaz ke dauran sirf 'ruko' maana jata hai) {text}")
            return
        # from far off nothing counts, not "ruko" either (the user's rule, 16 Dec), unless JARVIS is called by name: so it isn't deaf to its
        # user for good when the mic is turned down in Windows
        far = 0 if voice.WAKE.search(text) else self._far(level)
        if far:
            core.log("mic", f"(door ki awaaz lagi: aap ki aam awaaz se {far:.0f} dB halki, chhod di) {text}")
            core.emit("hearing", text="(door ki awaaz samajh kar chhod di)")  # so it doesn't look like JARVIS didn't hear
            if self._quiet.is_set():
                core.emit("state", value="idle")
            return
        if not stop and (self._near(level) or voice.WAKE.search(text)):  # only what is surely the user's shifts the measure
            self._learn(level)
        if not stop and self._replied(text, sure):
            self._skip()
            return
        if not stop and not self._for_me(text):
            core.log("mic", f"('Jarvis' nahi kaha, Settings ke mutabiq chhod di) {text}")
            core.emit("hearing", text="(\"Jarvis\" keh kar bolein)")
            if self._quiet.is_set():
                core.emit("state", value="idle")
            return
        nod = voice.is_nod(text) and self._line and "?" not in self._line  # after a question "haan" is the answer
        # a task is running: the words join it, without stopping it; unless they begin with "stop karo", "ruko": then they are a new message,
        # which ends the task (16 Dec: "stop karo yaar stop karo tum kya kar rahe ho" joined it, and it opened one more tab)
        # a question is open and this is no yes or no: it ends the question and is the new message, instead of waiting behind it for 2 minutes
        instead = sure and core.asking() and not core.password_open() and not voice.is_nod(text)
        if nod or not stop and not instead and not voice.stops_first(text) and self._agent.note(text if sure else text + tools.UNCLEAR):
            self._note(text, "sirf haami: JARVIS apni baat jaari rakhta hai" if nod else "kaam ke dauran: chalte kaam mein shamil")
            if not nod and core.settings["interrupt"]:
                self._skip()
            return
        if self._line and not stop and not instead and not core.settings["interrupt"] and not voice.stops_first(text):  # its talk isn't broken off: this comes after it
            self._quiet.clear()
            self._inbox.put((self._turn, text, "user" if sure else "unclear"))
            return
        self.send(text, "user" if sure else "unclear")
        self._called = -1  # said before another app took the mic, if one has it now: the answer waits until the mic is free

    def _for_me(self, text):
        """Whether hands-free takes these words as meant for JARVIS (Settings > Rokna > wake). A stop word and the answer to its question always are."""
        free = self._quiet.is_set()
        return (core.settings["wake"] == "never" or voice.named(text) or core.settings["wake"] == "talking" and free
                or free and time.time() - self._length - self._spoke < FOLLOW_UP)  # counted to the moment they began to speak

    def _skip(self):
        """The line being spoken isn't wanted any more; the task, if one runs, goes on."""
        if self._line:
            self._drop.set()

    def _usual(self):
        """How loud (dB) the user's words usually are on the mic in use: the median of their last ones; None while that is still being learned."""
        mic = echo.device("In")
        if mic != self._mic:
            self._mic, self._voices = mic, deque(self._known.get(mic, ()), maxlen=10)
        return statistics.median(self._voices) if len(self._voices) >= LEARN else None

    def _learn(self, level):
        self._usual()
        self._voices.append(level)
        self._known[self._mic] = [round(v) for v in self._voices]
        core.save(core.LOUDNESS, json.dumps(self._known, indent=1))

    def _near(self, level):
        """Whether this is as loud as the user's own words on the mic; True while that is still being learned."""
        usual = self._usual()
        return usual is None or level >= usual - NEAR_DB

    def _far(self, level):
        """How many dB quieter than the user's usual speech this was, when that is FAR_DB or more (a voice from far off); else 0."""
        below = (self._usual() or level) - level
        return below if below >= FAR_DB else 0

    def _hear(self, stopped, hold=False):
        """Record until stopped() or quiet. Returns what _read does, or ('', 0, True) when nothing was said."""
        take = self._record(stopped, hold)
        return self._read(*take) if take else ("", 0, True)

    def _record(self, stopped, hold=False, wait=0):
        """Record until stopped() or quiet; the words stream to Gemini while they are spoken and show under the robot. wait: hands-free's
        number of this recording; from the user's first words in it JARVIS's voice is held. Returns what _read takes, or None for silence."""
        ears, words, loud, usual = [], [""], deque(maxlen=5), self._usual() if wait else None

        def show(text):
            words[0] = text
            core.emit("hearing", text="🔒 •••" if core.password_open() else text)  # it may be the password

        def speech(pcm):  # from the first word on: the live line opens then, not for silence
            if not ears:
                ears.append(voice.Ears(show))
            ears[0].feed(pcm)
            if usual is None or self._holder == wait or not core.settings["interrupt"]:
                return
            loud.extend(voice.level(pcm[i:i + 3200]) >= usual - NEAR_DB for i in range(0, len(pcm), 3200))  # each 0.1 s of it
            if sum(loud) >= 2:  # the user is speaking, near the mic: JARVIS is silent, and listens
                with self._lock:
                    self._holder = wait
                    self._held.set()
                if self._line:
                    core.log("mic", "Aap bol rahe hain: JARVIS chup ho kar sun raha hai")
                    core.emit("state", value="listening", quiet=True)

        # shortcut: an order longer than this is cut in two (the rest joins the task); a TV next to the mic must not keep it open for ever
        most = 120 if hold else 60  # a held button ends only when it is let go; the limit is for a release that got lost
        smart = turn.Turn(lambda: words[0]) if not hold and turn.on() else None
        pcm = voice.record(stopped, hold=hold, wait=wait, speech=speech, max_seconds=most, **({"over": smart.over} if smart else {}))
        if pcm and smart:
            ears[0].quiet = smart.quiet
            sure = "" if smart.p is None else f", lehja {smart.p:.0%} poora"
            core.log("mic", f"Baat poori samjhi: {smart.quiet:.1f}s khamoshi ke baad{sure}")
        if not pcm:
            if ears:
                ears[0].feed(None)  # too short to be speech: close the line
            return None
        return pcm, ears[0], hold

    def _read(self, pcm, ears, hold):
        """What was said in a recording: (text, loudness in dB, whether it was surely heard right); the text is '' for noise. A text that is
        empty, unfinished or thin for so much speech is not taken as it is: the whole recording is listened to once more (_again)."""
        if hold or self._quiet.is_set():  # while JARVIS talks or works its state stays on the robot
            core.emit("state", value="thinking")
        start, audio, self._length = time.time(), voice.wav(pcm), len(pcm) / 32000
        # the last 20 recordings, to hear what Gemini got when a transcript comes out wrong
        if not core.settings["private"] and not core.password_open():
            HEARD.mkdir(exist_ok=True)
            for old in sorted(HEARD.glob("*.wav"))[:-19]:
                old.unlink(missing_ok=True)
            (HEARD / f"{time.strftime('%Y%m%d-%H%M%S')}.wav").write_bytes(audio)
        level, sure = voice.level(pcm), True
        try:
            text, how = ears.finish(), "live"
        except Exception as e:  # every key out of live listening: the whole recording goes the batch way
            core.log("err", f"Live sunna: {e}")
            text, how = self._agent.transcribe(audio), "batch"
        else:
            if not self._far(level) and (why := self._half(text, ears.whole, pcm)):
                text, sure = self._again(text, ears.whole, pcm, audio)
                how = f"live {why}, dobara ({'pakka' if sure else 'shak' if text else 'kuch nahi'})"
        core.log("mic", f"{len(pcm) / 32000:.1f}s awaz ({level:.0f} dB, peak {voice.peak(pcm)}) → {how} {time.time() - start:.1f}s: "
                        f"{text or '(kuch samajh nahi aaya)'}")
        return text, level, sure

    def _half(self, text, whole, pcm):
        """Why the live text can't be all that was said, for the log; '' when it can."""
        if text:
            return "adhoora" if not whole else "kam alfaaz" if self._thin(text, pcm) else ""
        return "khali" if (vad.seconds(pcm) or 0) >= SPOKEN else ""  # a voice at the user's own loudness, yet nothing came back

    def _thin(self, text, pcm):
        """Whether these are too few words for so much speech."""
        words = len(text.split())
        if words >= THIN * len(pcm) / 2 / voice.RATE:  # enough even if every moment were speech: the usual case, without a look at the sound
            return False
        spoken = vad.seconds(pcm) or 0
        return spoken >= THIN_FROM and words < THIN * spoken

    def _again(self, text, whole, pcm, audio):
        """A recording whose live text can't be trusted, listened to once more. Returns (text, whether it is sure). Sure is only what another model
        hears too: the live one hears the same few words in a muffled voice every time, and calls them finished (tried 16 Dec). But it answers when
        the others are busy, and then at least brings the rest of a sentence that it hadn't finished."""
        ways = [lambda: self._agent.transcribe(audio)] + ([lambda: voice.hear(pcm)] if not whole else [])
        heard, done, end = [""] * 2, queue.Queue(), time.time() + (AGAIN if text else 20)

        def listen(i):
            try:
                heard[i] = ways[i]()
            except Exception as e:
                core.log("err", f"Dobara sunna: {e}")
            done.put(i)

        for i in range(len(ways)):
            threading.Thread(target=listen, args=(i,), daemon=True).start()
        for _ in ways:
            try:
                done.get(timeout=max(0, end - time.time()))
            except queue.Empty:
                core.log("err", "Dobara sunna: waqt par jawab nahi aaya")
                break
            if heard[0]:
                break
        other, rest = heard
        text = max(text, rest, key=lambda t: len(t.split()))
        if voice.agree(text, other):
            text = max(text, other, key=lambda t: len(t.split()))
            return text, not self._thin(text, pcm)
        return text or other, False

    def _event(self, text):
        """A reminder that is due, or a background job that ended: queued like a message, but it doesn't stop what JARVIS is doing."""
        self._quiet.clear()
        self._inbox.put((None, text, "event"))

    def _clock(self):
        """Once at the start: conversations past the time the user keeps them go. Every 15 s, reminders whose time has come go to the brain as
        events; at start, also the ones missed while JARVIS was closed."""
        try:
            self._prune()
        except Exception as e:
            core.log("err", f"Purani baat-cheet: {e}")
        while True:
            if core.settings["reminders"]:
                try:
                    for r in reminders.due():
                        late = f" It was due {r['late']} minutes ago, while JARVIS was closed or the PC was asleep." if r["late"] > 2 else ""
                        self._event(f"Reminder due now: {r['text']}.{late}")
                except Exception as e:  # a broken reminders file must not stop the clock
                    core.log("err", f"Reminders: {e}")
            try:
                if self._quiet.is_set() and notes.due():  # the conversation is over: what was new in it goes into the memory
                    threading.Thread(target=notes.review, args=(self._agent.review,), daemon=True).start()
            except Exception as e:
                core.log("err", f"Memory review: {e}")
            time.sleep(15)

    def _worker(self):
        carry = []  # messages a newer one overtook before they could start: they go along with it, not lost
        while True:
            turn, text, kind = self._inbox.get()
            if turn is None:
                turn = self._turn  # an event belongs to whatever turn is current when its time comes
            elif turn != self._turn:
                if self._inbox.empty():  # nothing newer is waiting, so a stop word overtook it: the user called it off
                    core.log("you", f"{text}  (ruko kaha gaya, is liye nahi kiya)")
                    core.emit("message", role="user", text=core.hide(text))
                    carry.clear()
                    self._quiet.set()
                else:
                    carry.append(text)
                continue
            if carry and kind != "event":
                text, carry = " ".join(carry + [text]), []
            try:
                self._reply(turn, text, kind)
            except Exception as e:
                core.log("err", f"{type(e).__name__}: {e}")
                core.emit("message", role="jarvis", text=str(e)[:300])  # failures show in the chat too, not only in the logs
                core.emit("state", value="idle")
                self._quiet.set()
                self._hushed = -1
            if self._unprivate:
                self.private(False)

    def _reply(self, turn, text, kind="user"):
        self._working, self._task = turn, text
        event, unheard = kind == "event", ""
        if not event:
            until = time.time() + 0.5  # a line these words cut off ends within ~0.1 s, and tells then how far it got
            while self._line and time.time() < until:
                time.sleep(0.02)
            unheard, self._unheard = self._unheard, ""
        if kind != "late":  # words said during the last task were shown when they were heard
            core.log("event" if event else "you", text + ("  (saaf nahi suna)" if kind == "unclear" else ""))
            core.transcript("event" if event else "you", text)
            core.emit("message", role="note" if event else "user", text=f"🔔 {text}" if event else core.hide(text) + ("  (saaf nahi suna)" if kind == "unclear" else ""))
        core.emit("state", value="thinking")
        try:
            shown, spoken, lang = self._agent.ask(text, lambda: self._turn != turn, kind, unheard)  # lines from the say tool are spoken meanwhile
        finally:
            self._task = ""
            tools.overlay.hide()  # the screen glow ends with the turn
        if event and core.settings["aware"] and presence.idle() > 300:  # nobody was there to hear it: told again when they are back
            self._aware.missed.append(shown)
        if self._agent.leftover and self._turn == turn:  # said as the task was ending, too late for it: the next message
            self._quiet.clear()
            self._inbox.put((turn, " / ".join(self._agent.leftover), "late"))
        core.log("jarvis", shown)
        core.transcript("jarvis", shown)
        core.emit("message", role="jarvis", text=shown)
        self._lines.put((turn, spoken, True))
        self._agent.compact()  # runs while the reply plays

    def _update(self, text):
        """The say tool: a line said out loud while the work goes on."""
        core.log("jarvis", voice.plain(text))
        core.transcript("jarvis", voice.plain(text))
        core.emit("message", role="jarvis", text=voice.plain(text))
        self._lines.put((self._working, text, False))

    def _speaker(self):
        """Speaks the queued lines one after another, in Stonic's voice."""
        while True:
            turn, text, final = self._lines.get()
            current = lambda: turn == self._turn
            waits = lambda: self._in_call() and turn != self._called  # another app has the mic: a call or voice typing would hear JARVIS

            def started():  # heard from now on; also when it goes on after the user's words
                self._line, self._unheard = voice.plain(text), ""
                core.emit("state", value="speaking")

            def cut(rest):
                if not current():  # ended by a new message, not by words that joined the task
                    self._unheard = rest

            if final and waits() and current():
                core.emit("state", value="idle")  # the page then says who has the mic
            while waits() and current() and turn != self._hushed:
                time.sleep(0.2)
            if current() and turn != self._hushed:
                start = time.time()
                self._drop.clear()
                try:
                    model = voice.say(text, core.settings["voice"], lambda: not current() or self._drop.is_set(), started, lambda: self._held.is_set() or waits(), cut)
                    core.log("tts", f"{model} · {voice.VOICE[core.settings['voice']]} · {time.time() - start:.1f}s")
                except Exception as e:
                    core.log("err", f"Gemini awaaz: {e}")
                    if final and current():  # every key out of voice requests, or offline: the Edge voice, played by the page
                        name = core.VOICES[core.settings["voice"]]["en"]  # the reply is in Latin letters, which the Urdu Edge voice can't read
                        audio = voice.speak(voice.plain(text), name)
                        core.log("tts", f"{name} · {len(audio) // 1024} KB")
                        self._edge = True
                        core.emit("speak", audio=base64.b64encode(audio).decode())  # the page calls played() when it ends
                        continue
                finally:
                    self._line = None
            if final and turn == self._hushed:
                self._hushed = -1  # a reminder that comes later in this turn is spoken again
            if final and self._inbox.empty() and self._working == turn:  # nothing newer to work on: hands-free may listen again
                if current():
                    core.emit("state", value="idle")
                self.played()
            elif current() and not final:
                core.emit("state", value="thinking")  # the work goes on

if __name__ == "__main__":
    if not core.KEYS:
        raise SystemExit("GEMINI_API_KEY missing: add it to .env")
    api = Api()
    window = webview.create_window("JARVIS", str(Path(__file__).parent / "jarvis" / "ui" / "index.html"), js_api=api,
                                   width=1360, height=820, min_size=(1100, 680), background_color="#0b0d12")
    window.events.loaded += lambda: core.attach(window.run_js)
    api._window = window
    window.events.minimized += lambda: (api._tell_bar(), api._bar.window(True))
    window.events.restored += lambda: api._bar.window(False)
    window.events.maximized += lambda: api._bar.window(False)
    core.log("sys", f"JARVIS ready · {', '.join(core.MODELS)} · {len(core.KEYS)} keys · local {core.LOCAL_MODEL} · {len(tools.ALL)} tools"
                    f" · dimagh {'Antigravity SDK' if api._agent.on_engine() else 'classic'}")
    webview.start(http_server=True)
    if api._agent.engine:
        api._agent.engine.close()  # the engine's process ends with JARVIS
