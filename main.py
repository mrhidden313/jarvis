"""JARVIS v2. Run:  .venv/Scripts/python main.py   (or double-click RUN.bat)"""
import base64, json, os, queue, re, statistics, threading, time
from collections import deque
from pathlib import Path
import webview
from jarvis import aware, bar, core, echo, hotkey, notes, presence, reminders, tools, turn, uia, vad, voice, worker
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
        self._window = None  # JARVIS's own window, once it is made
        self._bar = bar.Bar(core.settings, {"mute": self._bar_mute, "stop": self._bar_stop, "open": self._open, "mic": self._bar_mic,
                                            "answer": self._bar_answer, "moved": self._bar_moved})
        core.watchers.append(self._bar.heard)
        tools.overlay.aside = self._bar.step_aside
        self._aware = aware.Aware(self._remark, lambda prompt, schema: self._agent.review(prompt, schema, "aware"))
        threading.Thread(target=self._watch, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._speaker, daemon=True).start()
        threading.Thread(target=self._clock, daemon=True).start()
        threading.Thread(target=voice.warm, daemon=True).start()  # the voice's Gemini clients take ~1 s each to make
        threading.Thread(target=lambda: (vad.load(), turn.load()), daemon=True).start()  # Silero and Smart Turn, before the first word
        if self._agent.on_engine():
            self._agent.engine.warm()  # the Antigravity engine takes ~2.5 s to start: not on the first question
        if core.settings["handsfree"]:
            self._listen()
            if self._muted:
                core.log("mic", "Mute pehle se laga hai: mic band. Unmute dabane par sunega")
        if error := self.hotkey()["error"]:
            core.log("err", f"Global shortcut: {error}")

    def send(self, text, kind="user"):
        """A message from the user."""
        if self._replied(text):
            return
        if voice.is_stop(text):  # "ruko", "bas karo", "stop": nothing new to do
            self._stop()
            core.log("you", text)
            core.transcript("you", text)
            core.emit("message", role="user", text=text)
            return
        core.settle(False)  # something else was said: that ends the task, and with it the question it asked
        self._turn += 1  # a new message silences what JARVIS was saying and ends its task at the next step
        self._quiet.clear()
        if self._unheard and voice.is_go_on(text):  # "haan, aage bolo" after "ruko": the rest of it, word for word and at once
            core.log("you", f"{text}  (jahan ruka tha wahin se)")
            core.transcript("you", text)
            core.emit("message", role="user", text=text)
            self._working = self._turn
            self._lines.put((self._turn, self._unheard, True))
            return
        self._inbox.put((self._turn, text, kind))

    def _stop(self):
        """The talk and the task end, and nothing new starts."""
        core.settle(False)
        self._turn += 1
        core.emit("state", value="idle")

    def _replied(self, text):
        """Whether this was the "haan" or "nahi" to an open question: the task that asked then goes on."""
        if not core.reply(text):
            return False
        core.log("you", f"{text}  (ijazat ka jawab)")
        core.transcript("you", text)
        core.emit("message", role="user", text=text)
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
            text, level = self._hear(lambda: self._ptt != (True, t), hold=True)
            if text:
                self._learn(level)  # who holds the button is surely the user
        except Exception as e:  # no mic or Gemini out: show it instead of staying on "listening"
            core.log("err", f"Awaz: {e}")
            text = ""
        if self._ptt == (True, t):  # the recording ended first (30 s, or no mic), or the release got lost: the next press counts again
            self._ptt = (False, t)
        if text:
            self.send(text)
        else:
            core.emit("state", value="idle")

    def _key_down(self):
        """The global key went down, in any app. Hands-free hears anyway; on Mute the held key still lets one thing through."""
        self._key_t = int(time.time() * 1000)
        if not self._key_test and (self._muted or not core.settings["handsfree"]) and self._claim(True, self._key_t):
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

    def _tell_bar(self):
        job = next((f"Kaam{f' {j['done']}/{j['total']}' if j['total'] else ''}: {j['step'] or j['goal']}"
                    for j in worker.recent() if j["status"] in worker.LIVE), "") or tools.downloading()
        self._bar.tell(hands=core.settings["handsfree"], muted=self._muted, woman=core.settings["voice"] == "female", job=job,
                       key=hotkey.label(core.settings["hotkey"]) if core.settings["hotkey_on"] else "")

    def _in_call(self):
        """Whether hands-free's mic is closed for a call (Settings > Aam > Mini bar)."""
        return bool(self._bar.call) and core.settings["bar"] and core.settings["bar_call"] == "pause"

    def _watch(self):
        """Every 2 s: is another program in a call, the jobs on the bar, and awareness. A feature that is off has nothing looked up for it."""
        while True:
            try:
                call, paused = presence.in_call() if core.settings["bar"] or core.settings["aware"] else "", self._in_call()
                if call != self._bar.call:
                    self._bar.call = call
                    self._bar.refresh()
                if paused != self._in_call() and core.settings["handsfree"]:
                    core.log("mic", "Call khatam: phir sun raha hoon" if paused else f"Call chal rahi hai ({call}): hands-free mic band")
                if self._bar.minimized:
                    self._tell_bar()
                if core.settings["aware"]:
                    self._aware.tick(self._busy(), call)
            except Exception as e:  # one bad look must not end the watch
                core.log("err", f"Mini bar / awareness: {type(e).__name__}: {e}")
            time.sleep(2)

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

    def bar_status(self):
        return {"on": core.settings["bar"], "call": self._bar.call, "moved": bool(core.settings["bar_at"])}

    def played(self):
        """The page finished playing a reply."""
        self._edge = False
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
                text, level = self._read(*take)
                if text:
                    self._heard(text, level)
            except Exception as e:  # Gemini out
                core.log("err", f"Awaz: {e}")
                core.emit("state", value="idle")
            self._go_on(n)

    def _go_on(self, n):
        """Recording n is dealt with: JARVIS's voice goes on where it was, if the words didn't end its line and no later one holds it."""
        with self._lock:
            if self._holder <= n:
                self._held.clear()

    def _heard(self, text, level):
        """Hands-free: what becomes of the words just heard. If JARVIS was talking, its voice waits for this: a nod ("hmm, theek hai"), a
        far voice or noise leave its talk as it was; anything else ends it, and the brain is told what the user didn't hear of it."""
        stop = voice.is_stop(text)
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
        if not stop and self._replied(text):
            self._skip()
            return
        nod = voice.is_nod(text) and self._line and "?" not in self._line  # after a question "haan" is the answer
        # a task is running: the words join it, without stopping it; unless they begin with "stop karo", "ruko": then they are a new message,
        # which ends the task (16 Dec: "stop karo yaar stop karo tum kya kar rahe ho" joined it, and it opened one more tab)
        if nod or not stop and not voice.stops_first(text) and self._agent.note(text):
            core.log("you", f"{text}  ({'sirf haami: JARVIS apni baat jaari rakhta hai' if nod else 'kaam ke dauran: chalte kaam mein shamil'})")
            core.transcript("you", text)
            core.emit("message", role="user", text=text)
            if not nod:
                self._skip()
            return
        self.send(text)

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
        """Record until stopped() or quiet. Returns (text, loudness in dB), or ('', 0) when nothing was said."""
        take = self._record(stopped, hold)
        return self._read(*take) if take else ("", 0)

    def _record(self, stopped, hold=False, wait=0):
        """Record until stopped() or quiet; the words stream to Gemini while they are spoken and show under the robot. wait: hands-free's
        number of this recording; from the user's first words in it JARVIS's voice is held. Returns what _read takes, or None for silence."""
        ears, words, loud, usual = [], [""], deque(maxlen=5), self._usual() if wait else None

        def show(text):
            words[0] = text
            core.emit("hearing", text=text)

        def speech(pcm):  # from the first word on: the live line opens then, not for silence
            if not ears:
                ears.append(voice.Ears(show))
            ears[0].feed(pcm)
            if usual is None or self._holder == wait:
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
        """What was said in a recording: (text, loudness in dB); the text is '' for noise."""
        if hold or self._quiet.is_set():  # while JARVIS talks or works its state stays on the robot
            core.emit("state", value="thinking")
        start, audio = time.time(), voice.wav(pcm)
        # the last 20 recordings, to hear what Gemini got when a transcript comes out wrong
        HEARD.mkdir(exist_ok=True)
        for old in sorted(HEARD.glob("*.wav"))[:-19]:
            old.unlink(missing_ok=True)
        (HEARD / f"{time.strftime('%Y%m%d-%H%M%S')}.wav").write_bytes(audio)
        try:
            text, how = ears.finish(), "live"
        except Exception as e:  # every key out of live listening: the whole recording goes the batch way
            core.log("err", f"Live sunna: {e}")
            text, how = self._agent.transcribe(audio), "batch"
        level = voice.level(pcm)
        if not text and how == "live" and (vad.seconds(pcm) or 0) >= SPOKEN and not self._far(level):
            try:  # a voice at the user's own loudness, yet the live line gave nothing back: the whole recording, once more
                text, how = self._agent.transcribe(audio), "live khali, dobara"
            except RuntimeError as e:
                core.log("err", f"Dobara sunna: {e}")
        core.log("mic", f"{len(pcm) / 32000:.1f}s awaz ({level:.0f} dB, peak {voice.peak(pcm)}) → {how} {time.time() - start:.1f}s: "
                        f"{text or '(kuch samajh nahi aaya)'}")
        return text, level

    def _event(self, text):
        """A reminder that is due, or a background job that ended: queued like a message, but it doesn't stop what JARVIS is doing."""
        self._quiet.clear()
        self._inbox.put((None, text, "event"))

    def _clock(self):
        """Every 15 s, reminders whose time has come go to the brain as events; at start, also the ones missed while JARVIS was closed."""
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
                    core.emit("message", role="user", text=text)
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

    def _reply(self, turn, text, kind="user"):
        self._working = turn
        event, unheard = kind == "event", ""
        if not event:
            until = time.time() + 0.5  # a line these words cut off ends within ~0.1 s, and tells then how far it got
            while self._line and time.time() < until:
                time.sleep(0.02)
            unheard, self._unheard = self._unheard, ""
        if kind != "late":  # words said during the last task were shown when they were heard
            core.log("event" if event else "you", text)
            core.transcript("event" if event else "you", text)
            core.emit("message", role="note" if event else "user", text=f"🔔 {text}" if event else text)
        core.emit("state", value="thinking")
        try:
            shown, spoken, lang = self._agent.ask(text, lambda: self._turn != turn, kind, unheard)  # lines from the say tool are spoken meanwhile
        finally:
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

            def started():  # heard from now on; also when it goes on after the user's words
                self._line, self._unheard = voice.plain(text), ""
                core.emit("state", value="speaking")

            def cut(rest):
                if not current():  # ended by a new message, not by words that joined the task
                    self._unheard = rest

            if current():
                start = time.time()
                self._drop.clear()
                try:
                    model = voice.say(text, core.settings["voice"], lambda: not current() or self._drop.is_set(), started, self._held.is_set, cut)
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
