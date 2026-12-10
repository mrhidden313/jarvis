"""JARVIS v2. Run:  .venv/Scripts/python main.py   (or double-click RUN.bat)"""
import base64, json, queue, threading
from pathlib import Path
import webview
from jarvis import core, tools, voice
from jarvis.agent import Agent


class Api:
    """What the page calls as window.pywebview.api.<name>(); names starting with _ stay private."""

    def __init__(self):
        self._agent, self._inbox, self._listening = Agent(), queue.Queue(), False
        threading.Thread(target=self._worker, daemon=True).start()

    def send(self, text):
        self._inbox.put(text)

    def mic(self):
        if self._listening:
            voice.stop()
        else:
            self._inbox.put(None)  # None = record from the mic

    def answer(self, key, ok):
        core.answer(key, ok)

    def setup(self):
        return {"voice": core.settings["voice"], "tools": [[f.__name__, f.__doc__.split(".")[0]] for f in tools.ALL]}

    def set_voice(self, gender):
        core.settings["voice"] = gender
        core.SETTINGS.write_text(json.dumps(core.settings))

    def reset(self):
        self._agent.reset()
        core.log("ctx", "Nayi baat-cheet shuru")

    def _worker(self):
        while True:
            text = self._inbox.get()
            try:
                text = text if text is not None else self._listen()
                if text:
                    self._reply(text)
                else:
                    core.emit("state", value="idle")
            except Exception as e:
                core.log("err", "Gemini ki free limit abhi poori hai, ek minute baad koshish karein" if getattr(e, "code", 0) == 429 else f"{type(e).__name__}: {e}")
                core.emit("state", value="idle")

    def _listen(self):
        self._listening = True
        core.emit("state", value="listening")
        core.log("mic", "Sun raha hoon... chup hone pe khud ruk jayega")
        try:
            wav = voice.record()
        finally:
            self._listening = False
        if not wav:
            core.log("mic", "Koi awaz nahi aayi")
            return None
        core.log("mic", f"{len(wav) / 32000:.1f}s awaz record hui")
        core.emit("state", value="thinking")
        return self._agent.transcribe(wav)

    def _reply(self, text):
        core.log("you", text)
        core.emit("message", role="user", text=text)
        core.emit("state", value="thinking")
        shown, spoken, lang = self._agent.ask(text)
        core.log("jarvis", shown)
        core.emit("message", role="jarvis", text=shown)
        name = core.VOICES[core.settings["voice"]][lang]
        audio = voice.speak(spoken, name)
        core.log("tts", f"{name} · {len(audio) // 1024} KB")
        core.emit("speak", audio=base64.b64encode(audio).decode())
        self._agent.compact()  # runs while the reply plays


if __name__ == "__main__":
    if not core.API_KEY:
        raise SystemExit("GEMINI_API_KEY missing: add it to .env")
    window = webview.create_window("JARVIS", str(Path(__file__).parent / "jarvis" / "ui" / "index.html"), js_api=Api(),
                                   width=1360, height=820, min_size=(1100, 680), background_color="#0b0d12")
    window.events.loaded += lambda: core.attach(window.run_js)
    core.log("sys", f"JARVIS ready · {core.MODEL} · {len(tools.ALL)} tools")
    webview.start(http_server=True)
