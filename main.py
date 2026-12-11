"""JARVIS v2. Run:  .venv/Scripts/python main.py   (or double-click RUN.bat)"""
import base64, json, queue, threading, time
from pathlib import Path
import webview
from jarvis import core, tools, voice
from jarvis.agent import Agent

HEARD = core.ROOT / "heard"


class Api:
    """What the page calls as window.pywebview.api.<name>(); each call runs on its own thread. Names starting with _ stay private."""

    def __init__(self):
        self._agent, self._inbox = Agent(), queue.Queue()
        self._ptt = (False, 0)  # latest (pressed, page time in ms) of Space or the mic button
        self._quiet = threading.Event()  # set while JARVIS is neither working nor talking: hands-free may listen
        self._quiet.set()
        self._followup, self._handsfree_thread = 0, None  # until _followup, hands-free needs no "Jarvis"
        # Lines to speak, in order: updates while JARVIS works (the say tool), then the reply. Each line carries its turn,
        # and a newer turn (a new message, or Space pressed) silences every older line at once.
        self._lines, self._turn, self._working = queue.Queue(), 0, 0
        core.speak = self._update
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._speaker, daemon=True).start()
        threading.Thread(target=voice.warm, daemon=True).start()  # the voice's Gemini clients take ~1 s each to make
        if core.settings["handsfree"]:
            self.set("handsfree", True)

    def send(self, text, overheard=False):
        self._turn += 1  # a new message silences what JARVIS was saying and ends its task at the next step
        if voice.is_stop(text):  # "ruko", "bas karo", "stop": nothing new to do
            core.log("you", text)
            core.emit("message", role="user", text=text)
            core.emit("state", value="idle")
            return
        self._quiet.clear()
        self._inbox.put((self._turn, text, overheard))

    def ptt(self, down, t):
        """Space or the mic button: held = recording, released = send. t orders a press and release that reach Python out of order."""
        if t <= self._ptt[1]:
            return
        self._ptt = (down, t)
        if down and not core.settings["handsfree"]:
            self._turn += 1  # talking over JARVIS cuts off its voice, and its task at the next step
            core.emit("state", value="listening")
            try:
                text = self._hear(lambda: self._ptt != (True, t), hold=True)
            except Exception as e:  # no mic or Gemini out: show it instead of staying on "listening"
                core.log("err", f"Awaz: {e}")
                text = ""
            if text:
                self.send(text)
            else:
                core.emit("state", value="idle")

    def played(self):
        """The page finished playing a reply."""
        self._followup = time.time() + 30
        self._quiet.set()

    def answer(self, key, ok):
        core.answer(key, ok)

    def setup(self):
        return {**core.settings, "tools": [[f.__name__, f.__doc__.split(".")[0]] for f in tools.ALL]}

    def set(self, key, value):
        if key not in core.settings:
            return
        core.settings[key] = value
        core.SETTINGS.write_text(json.dumps(core.settings))
        if key == "handsfree" and value and not (self._handsfree_thread and self._handsfree_thread.is_alive()):
            self._handsfree_thread = threading.Thread(target=self._handsfree, daemon=True)
            self._handsfree_thread.start()

    def reset(self):
        self._agent.reset()
        core.log("ctx", "Nayi baat-cheet shuru")

    def _handsfree(self):
        """Voice mode on: always listening, also while JARVIS works or talks. When it is quiet, speech that says "Jarvis", or any speech
        within 30 s of a reply, is sent; while it is busy only "Jarvis ..." (a new order) or a stop word counts, so its own voice can't."""
        # shortcut: every burst of speech costs one Gemini call, even if it isn't for JARVIS; add a local wake word if the quota runs out
        core.log("mic", "Hands-free on: 'Jarvis' keh kar baat karein")
        while core.settings["handsfree"]:
            try:
                text = self._hear(lambda: not core.settings["handsfree"], wait=True)
            except Exception as e:  # mic unplugged or Gemini out: say so, wait, try again
                core.log("err", f"Awaz: {e}")
                core.emit("state", value="idle")
                time.sleep(3)
                continue
            busy, named = not self._quiet.is_set(), voice.WAKE.search(text)
            if text and (named or voice.is_stop(text) or (not busy and time.time() < self._followup)):
                self.send(text, overheard=not named)
            elif text and busy:
                core.log("mic", f"(kaam ke dauran 'Jarvis' ya 'ruko' nahi kaha, chhod diya) {text}")
            elif text:
                core.log("mic", f"(Jarvis nahi kaha, chhod diya) {text}")
                core.emit("hearing", text='(yeh baat chhod di: "Jarvis" keh kar bolein)')  # so it doesn't look like JARVIS didn't hear
                core.emit("state", value="idle")
        core.log("mic", "Hands-free off: Space daba kar bolein")

    def _hear(self, stopped, hold=False, wait=False):
        """Record until stopped() or quiet; the words stream to Gemini while they are spoken and show under the robot.
        Returns the text, or '' when nothing was said."""
        ears = []

        def speech(pcm):  # from the first word on: the live line opens then, not for silence
            if not ears:
                ears.append(voice.Ears(lambda words: core.emit("hearing", text=words)))
            ears[0].feed(pcm)

        pcm = voice.record(stopped, hold=hold, wait=wait, speech=speech)
        if not pcm:
            if ears:
                ears[0].feed(None)  # too short to be speech: close the line
            return ""
        if hold or self._quiet.is_set():  # while JARVIS talks or works its state stays on the robot
            core.emit("state", value="thinking")
        start, audio = time.time(), voice.wav(pcm)
        # the last 20 recordings, to hear what Gemini got when a transcript comes out wrong
        HEARD.mkdir(exist_ok=True)
        for old in sorted(HEARD.glob("*.wav"))[:-19]:
            old.unlink()
        (HEARD / f"{time.strftime('%Y%m%d-%H%M%S')}.wav").write_bytes(audio)
        try:
            text, how = ears[0].finish(), "live"
        except Exception as e:  # every key out of live listening: the whole recording goes the batch way
            core.log("err", f"Live sunna: {e}")
            text, how = self._agent.transcribe(audio), "batch"
        core.log("mic", f"{len(pcm) / 32000:.1f}s awaz (peak {voice.peak(pcm)}) → {how} {time.time() - start:.1f}s: {text or '(kuch samajh nahi aaya)'}")
        return text

    def _worker(self):
        while True:
            turn, text, overheard = self._inbox.get()
            try:
                self._reply(turn, text, overheard)
            except Exception as e:
                core.log("err", f"{type(e).__name__}: {e}")
                core.emit("message", role="jarvis", text=str(e)[:300])  # failures show in the chat too, not only in the logs
                core.emit("state", value="idle")
                self._quiet.set()

    def _reply(self, turn, text, overheard=False):
        self._working = turn
        core.log("you", text)
        core.emit("message", role="user", text=text)
        core.emit("state", value="thinking")
        shown, spoken, lang = self._agent.ask(text, lambda: self._turn != turn, overheard)  # lines from the say tool are spoken meanwhile
        if "<quiet>" in spoken:  # heard by the open mic, but not meant for JARVIS
            core.log("mic", "(yeh baat JARVIS se nahi thi: jawab nahi diya)")
            core.emit("state", value="idle")
            return self._quiet.set()
        core.log("jarvis", shown)
        core.emit("message", role="jarvis", text=shown)
        self._lines.put((turn, spoken, True))
        self._agent.compact()  # runs while the reply plays

    def _update(self, text):
        """The say tool: a line said out loud while the work goes on."""
        core.log("jarvis", voice.plain(text))
        core.emit("message", role="jarvis", text=voice.plain(text))
        self._lines.put((self._working, text, False))

    def _speaker(self):
        """Speaks the queued lines one after another, in Stonic's voice."""
        while True:
            turn, text, final = self._lines.get()
            current = lambda: turn == self._turn
            if current():
                start = time.time()
                try:
                    model = voice.say(text, core.settings["voice"], lambda: not current(), lambda: core.emit("state", value="speaking"))
                    core.log("tts", f"{model} · {voice.VOICE[core.settings['voice']]} · {time.time() - start:.1f}s")
                except Exception as e:
                    core.log("err", f"Gemini awaaz: {e}")
                    if final and current():  # every key out of voice requests, or offline: the Edge voice, played by the page
                        name = core.VOICES[core.settings["voice"]]["en"]  # the reply is in Latin letters, which the Urdu Edge voice can't read
                        audio = voice.speak(voice.plain(text), name)
                        core.log("tts", f"{name} · {len(audio) // 1024} KB")
                        core.emit("speak", audio=base64.b64encode(audio).decode())  # the page calls played() when it ends
                        continue
            if final and self._inbox.empty() and self._working == turn:  # nothing newer to work on: hands-free may listen again
                if current():
                    core.emit("state", value="idle")
                self.played()
            elif current() and not final:
                core.emit("state", value="thinking")  # the work goes on

if __name__ == "__main__":
    if not core.KEYS:
        raise SystemExit("GEMINI_API_KEY missing: add it to .env")
    window = webview.create_window("JARVIS", str(Path(__file__).parent / "jarvis" / "ui" / "index.html"), js_api=Api(),
                                   width=1360, height=820, min_size=(1100, 680), background_color="#0b0d12")
    window.events.loaded += lambda: core.attach(window.run_js)
    core.log("sys", f"JARVIS ready · {', '.join(core.MODELS)} · {len(core.KEYS)} keys · local {core.LOCAL_MODEL} · {len(tools.ALL)} tools")
    webview.start(http_server=True)
