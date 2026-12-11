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
        self._quiet = threading.Event()  # set while JARVIS is neither thinking nor talking: hands-free may listen
        self._quiet.set()
        self._followup, self._handsfree_thread = 0, None  # until _followup, hands-free needs no "Jarvis"
        self._hush, self._voice = threading.Event(), None  # set = stop talking now (Space pressed, or a newer reply)
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=voice.warm, daemon=True).start()  # the voice's Gemini clients take ~1 s each to make
        if core.settings["handsfree"]:
            self.set("handsfree", True)

    def send(self, text):
        self._quiet.clear()
        self._inbox.put(text)

    def ptt(self, down, t):
        """Space or the mic button: held = recording, released = send. t orders a press and release that reach Python out of order."""
        if t <= self._ptt[1]:
            return
        self._ptt = (down, t)
        if down and not core.settings["handsfree"]:
            self._hush.set()  # talking over JARVIS cuts it off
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
        self._followup = time.time() + 20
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
        """Voice mode on: always listening. Speech that says "Jarvis", or any speech within 20 s of a reply, is sent."""
        # shortcut: every burst of speech costs one Gemini call, even if it isn't for JARVIS; add a local wake word if the quota runs out
        core.log("mic", "Hands-free on: 'Jarvis' keh kar baat karein")
        while core.settings["handsfree"]:
            self._quiet.wait()
            try:
                text = self._hear(lambda: not (core.settings["handsfree"] and self._quiet.is_set()), wait=True)
            except Exception as e:  # mic unplugged or Gemini out: say so, wait, try again
                core.log("err", f"Awaz: {e}")
                core.emit("state", value="idle")
                time.sleep(3)
                continue
            if text and (voice.WAKE.search(text) or time.time() < self._followup):
                self.send(text)
            elif text:
                core.log("mic", f"(Jarvis nahi kaha, chhod diya) {text}")
                core.emit("state", value="idle")
        core.log("mic", "Hands-free off: Space daba kar bolein")

    def _hear(self, stopped, hold=False, wait=False):
        """Record until stopped() or quiet, then Gemini writes it down; returns the text, or '' when nothing was said."""
        pcm = voice.record(stopped, hold=hold, wait=wait)
        if not pcm:
            return ""
        core.emit("state", value="thinking")
        start, audio = time.time(), voice.wav(pcm)
        # the last 20 recordings, to hear what Gemini got when a transcript comes out wrong
        HEARD.mkdir(exist_ok=True)
        for old in sorted(HEARD.glob("*.wav"))[:-19]:
            old.unlink()
        (HEARD / f"{time.strftime('%Y%m%d-%H%M%S')}.wav").write_bytes(audio)
        text = self._agent.transcribe(audio)
        core.log("mic", f"{len(pcm) / 32000:.1f}s awaz (peak {voice.peak(pcm)}) → {time.time() - start:.1f}s: {text or '(kuch samajh nahi aaya)'}")
        return text

    def _worker(self):
        while True:
            text = self._inbox.get()
            try:
                self._reply(text)
            except Exception as e:
                core.log("err", f"{type(e).__name__}: {e}")
                core.emit("message", role="jarvis", text=str(e)[:300])  # failures show in the chat too, not only in the logs
                core.emit("state", value="idle")
                self._quiet.set()

    def _reply(self, text):
        core.log("you", text)
        core.emit("message", role="user", text=text)
        core.emit("state", value="thinking")
        shown, spoken, lang = self._agent.ask(text)
        core.log("jarvis", shown)
        core.emit("message", role="jarvis", text=shown)
        self._hush.set()  # a reply still playing stops for the new one
        if self._voice:
            self._voice.join()
        self._hush.clear()
        self._voice = threading.Thread(target=self._speak, args=(spoken,), daemon=True)
        self._voice.start()
        self._agent.compact()  # runs while the reply plays

    def _speak(self, spoken):
        start = time.time()
        try:
            model = voice.say(spoken, core.settings["voice"], self._hush.is_set, lambda: core.emit("state", value="speaking"))
        except Exception as e:  # every key out of voice requests, or offline: the Edge voice, played by the page
            core.log("err", f"Gemini awaaz: {e}")
            name = core.VOICES[core.settings["voice"]]["en"]  # the reply is in Latin letters, which the Urdu Edge voice can't read
            audio = voice.speak(voice.plain(spoken), name)
            core.log("tts", f"{name} · {len(audio) // 1024} KB")
            core.emit("speak", audio=base64.b64encode(audio).decode())  # the page calls played() when it ends
            return
        core.log("tts", f"{model} · {voice.VOICE[core.settings['voice']]} · {time.time() - start:.1f}s")
        if not self._hush.is_set():  # cut off: whoever cut it (Space, a newer reply) sets the state
            core.emit("state", value="idle")
            self.played()


if __name__ == "__main__":
    if not core.KEYS:
        raise SystemExit("GEMINI_API_KEY missing: add it to .env")
    window = webview.create_window("JARVIS", str(Path(__file__).parent / "jarvis" / "ui" / "index.html"), js_api=Api(),
                                   width=1360, height=820, min_size=(1100, 680), background_color="#0b0d12")
    window.events.loaded += lambda: core.attach(window.run_js)
    core.log("sys", f"JARVIS ready · {', '.join(core.MODELS)} · {len(core.KEYS)} keys · local {core.LOCAL_MODEL} · {len(tools.ALL)} tools")
    webview.start(http_server=True)
