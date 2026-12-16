"""Checks for JARVIS. Offline: .venv/Scripts/python test_jarvis.py   With Gemini (brain and voice), Edge TTS, Ollama and Chrome: add --live"""
import array, asyncio, contextlib, io, json, os, queue, re, shutil, subprocess, sys, tempfile, threading, time, wave, zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-")  # the test run's memory, reminders and chats stay out of the real JARVIS Home
from google.genai import errors, types
from jarvis import agent, core, goal, presence, reminders, screen, sound, tools, uia, voice, worker
from jarvis.agent import Agent

sys.stdout.reconfigure(encoding="utf-8")
core.LOG = Path(tempfile.gettempdir()) / "jarvis-test.log"  # keep test lines out of the real log
LIVE = "--live" in sys.argv
core.attach(lambda js: (e := json.loads(js[len("onJarvis("):-1]))["event"] == "log" and LIVE and print(f"   {e['kind']:6} {e['msg']}"))
approve, asked = [True], []
real_confirm = core.confirm
core.confirm = lambda command, voice=False: asked.append(command) or approve[0]  # stands in for the Haan/Nahi dialog
core.settings["mode"] = "risky"
live_keys, core.KEYS = core.KEYS, []  # isolate chat, voice and worker tests even on a configured PC
core.settings["brain"] = "classic"

# command modes: risky asks only for commands that change something
for c in ["Get-ChildItem C:/ | Sort-Object Length | Select-Object -First 5", "dir; ipconfig /all", "Get-Process | Where-Object { $_.CPU -gt 5 } | ft Name",
          "$f = Get-Item x; $f.Length", "Get-Content a.txt 2>$null | Measure-Object -Line", "nslookup google.com", "Test-Path C:/x",
          'gci | Select-Object -First 5 Name, @{Name="MB";Expression={"{0:N2}" -f ($_.Length / 1MB)}} | Format-Table -AutoSize']:
    assert tools.read_only(c), c
for c in ["Remove-Item x", "Get-ChildItem | Remove-Item", "gci | % { $_.Delete() }", "Get-Process | % Kill", "Get-Date > out.txt",
          "[IO.File]::Delete('x')", "$(Stop-Process -Name x)", "Get-Content x | Set-Content y", "iex 'calc'", "& calc.exe", "ipconfig /release",
          "Format-Volume -DriveLetter E", "Start-Process notepad", "Get-Process | Stop-Process", "cmd /c del x", "Invoke-WebRequest http://x -OutFile y",
          "Select-Object @{n='x';e={Remove-Item C:/x}}"]:
    assert not tools.read_only(c), c



def came(check, secs=10):
    """Wait for something that another thread does; whether it came."""
    end = time.time() + secs
    while not check() and time.time() < end:
        time.sleep(0.02)
    return check()


# tools
assert len(tools.clip("x" * 10_000)) < 4100
assert tools.resolve("Downloads") == core.HOME / "Downloads" and tools.resolve("C:/x").is_absolute()
assert "main.py" in tools.list_folder(folder=str(core.ROOT))
assert tools.list_folder(folder="C:/no/such/folder").startswith("Error")
assert "[lines 1-" in tools.read_file(file=__file__)
assert "test_jarvis.py" in tools.find_files(name="test_jarvis", folder=str(core.ROOT))
note = Path(tempfile.mkdtemp()) / "new" / "note.txt"
assert "Wrote 2 lines" in tools.write_file(file=str(note), content="a\nb") and note.read_text() == "a\nb" and not asked  # a new file: no question
said_lines, core.speak = [], lambda text: said_lines.append(text)
assert "Keep working" in tools.say(message="[cheerful] Shuru!") and said_lines == ["[cheerful] Shuru!"]
assert tools.say(message="Ab click karti hoon").startswith("Not spoken") and len(said_lines) == 1  # an update per click is not spoken
approve[0] = False
assert tools.run_command(command='Write-Output "a b"; 6*7') == "a b\n42" and not asked  # read-only: runs without asking
assert "said no" in tools.run_command(command="Remove-Item C:/nothing")
assert "said no" in tools.open_item(target="C:/Windows/System32/calc.exe")
assert "said no" in tools.write_file(file=str(note), content="x") and note.read_text() == "a\nb"  # overwriting asks first
assert "said no" in tools.edit_file(file=str(note), old="b", new="c") and note.read_text() == "a\nb"  # editing asks too
core.settings["mode"] = "none"
code = note.with_name("code.py")
code.write_bytes(b"def f():\r\n    return 1\r\n\r\nprint(f())\r\n")  # Windows line endings, as Notepad writes them
assert "Edited" in tools.edit_file(file=str(code), old="def f():\n    return 1", new="def f():\n    return 2  # changed")
assert code.read_bytes() == b"def f():\r\n    return 2  # changed\r\n\r\nprint(f())\r\n"  # only that part changed, endings kept
code.write_bytes(b"x = 1\nx = 1\n")
assert "2 times" in tools.edit_file(file=str(code), old="x = 1", new="x = 2") and code.read_bytes() == b"x = 1\nx = 1\n"
assert "not in" in tools.edit_file(file=str(code), old="y = 1", new="y = 2")
assert "does not exist" in tools.edit_file(file=str(code.with_name("none.py")), old="a", new="b")
assert "edit_file" not in [f.__name__ for f in agent.Agent._engine_tools()]  # the engine has its own
assert tools.run_command(command="Set-Variable x 5; $x") == "5"
assert tools.run_command(command="Write-Output failed; exit 3") == "failed\n(exit code 3)"  # a failure says so, even with output
tools.COMMAND_WAIT, start = 1, time.time()  # a program that keeps running (an app window) must not freeze JARVIS
assert "Still running" in tools.run_command(command=f'& "{sys.executable}" -c "import time; time.sleep(4)"') and time.time() - start < 3
tools.COMMAND_WAIT = 120
core.settings["mode"] = "all"
assert "said no" in tools.run_command(command="Get-Date")
core.settings["mode"], asked[:] = "risky", []

# mic: a fake stream feeds levels; speech then ~0.9 s of quiet ends the recording by itself
core.settings["vad"] = False  # these fake levels aren't a voice: the loudness check first, Silero below
def fake_mic(levels):
    class Mic:
        active = False
        def __init__(self, callback, **kwargs):
            for v in levels:
                callback(array.array("h", [v, -v] * 800).tobytes())
        __enter__ = lambda self: self
        __exit__ = lambda self, *exc: None
    return Mic
voice.sd.RawInputStream = fake_mic([0] * 3 + [3000] * 10 + [20] * 12)
assert len(voice.record(lambda: False)) == 22 * 3200  # 3 blocks before speech, 10 loud, 9 quiet
fed = []
voice.sd.RawInputStream = fake_mic([0] * 3 + [3000] * 10 + [20] * 12)
pcm = voice.record(lambda: False, speech=fed.append)
assert b"".join(fed) == pcm and len(fed[0]) == 4 * 3200 and len(fed) == 19  # the first word comes with the quiet before it, then block by block
voice.sd.RawInputStream = fake_mic([20] * 90)
assert voice.record(lambda: False) is None
voice.sd.RawInputStream = fake_mic([20] * 20)
assert len(voice.record(lambda: False, hold=True, max_seconds=1)) == 32000  # push-to-talk keeps quiet audio too; Gemini sorts it out
def failing_mic(*opens):  # what the mic sends each time it is opened, then silence; after the last one nothing at all
    opens = [list(o) for o in opens]
    return lambda **kwargs: fake_mic(opens.pop(0) if opens else [])(**kwargs)
voice.sd.RawInputStream = failing_mic([20] * 5)
try:
    voice.record(lambda: False)  # the mic is gone (unplugged): a clear error, so hands-free waits and tries again
    raise AssertionError("expected an error")
except RuntimeError as e:
    assert "device" in str(e)
# the mic stops sending in the middle of a sentence (the user's headset, six times on 14 and 16 Dec): opened again at once, and the words
# from before it are kept; also when it is gone for good
voice.sd.RawInputStream = failing_mic([0] * 3 + [3000] * 5, [3000] * 5 + [20] * 12)
assert len(voice.record(lambda: False)) == 22 * 3200
voice.sd.RawInputStream = failing_mic([0] * 3 + [3000] * 5)
assert len(voice.record(lambda: False)) == 8 * 3200

# echo cancellation (Feature 01): JARVIS's voice on the speaker's clock, taken out of the mic; the mic untouched while JARVIS is quiet
from jarvis import echo
import numpy as np
line = echo.Timeline()
line.played(np.full(2400, 1000, np.int16).tobytes(), 24000, now=10.0)  # 0.1 s at 24 kHz = 1600 samples at 16 kHz, from t=10
line.played(np.full(2400, 2000, np.int16).tobytes(), 24000, now=10.0)  # handed over while the first still plays: starts after it
ref = line.reference(10.2, 3200)
assert ref[:1600].min() == ref[:1600].max() == 1000 and ref[1600:].min() == 2000
assert not line.reference(10.05, 1600)[:800].any() and line.reference(10.05, 1600)[800:].min() == 1000
assert not line.reference(11.15, 1600).any()  # quiet, but within TAIL: the room's echo of the last words still comes
assert line.reference(11.4, 1600) is None  # quiet for TAIL: the mic passes untouched
line.played(np.full(24000, 500, np.int16).tobytes(), 24000, now=20.0)  # 1 s queued...
line.stopped(now=20.25)  # ...cut off after 0.25 s
ref = line.reference(20.5, 8000)
assert ref[:4000].min() == 500 and not ref[4000:].any()
t = np.arange(4 * 24000) / 24000  # a voice-like sound: harmonics of a gliding pitch, in syllables
far = sum(np.sin(k * 2 * np.pi * np.cumsum(140 + 40 * np.sin(2 * np.pi * 0.7 * t)) / 24000) / k for k in range(1, 20))
far = (far * (np.sin(2 * np.pi * 3.5 * t) > -0.2) / np.abs(far).max() * 12000).astype(np.int16)
line, canceller = echo.Timeline(), echo.EchoCanceller(echo.RATE)
for k in range(40):
    line.played(far[k * 2400:(k + 1) * 2400].tobytes(), 24000, now=100 + k * 0.1)
far16 = line.reference(104.0, 64000).astype(float)
mic = (np.concatenate([np.zeros(1600), far16[:-1600] * 0.5]) + np.random.default_rng(5).standard_normal(64000) * 30).astype(np.int16)  # the room: 0.1 s later, half as loud
out = np.frombuffer(b"".join(echo.clean(mic[i:i + 1600].tobytes(), 100 + (i + 1600) / 16000, canceller, line) for i in range(0, 64000, 1600)), np.int16)
db = lambda x: 10 * np.log10(np.mean(x[32000:].astype(float) ** 2))  # after the first 2 s
assert db(mic) - db(out) > 20, (db(mic), db(out))
block = mic[:1600].tobytes()
assert echo.clean(block, 200.0, canceller, line) is block  # nothing played near t=200: untouched, as before this feature
# the user's first word over JARVIS's first word, on a headset (no echo in the mic): it comes through whole, not taken for echo (16 Dec)
def voicelike(n, pitch):
    t = np.arange(n) / 16000
    x = sum(np.sin(k * 2 * np.pi * np.cumsum(pitch + 40 * np.sin(2 * np.pi * 0.7 * t)) / 16000) / k for k in range(1, 20))
    return x * (np.sin(2 * np.pi * 3.5 * t) > -0.2) / np.abs(x).max() * 12000
talk, headset = voicelike(24000, 140).astype(np.int16), np.random.default_rng(1).normal(0, 8, 24000)
headset[8000:17600] += voicelike(9600, 220) * 0.3  # 0.6 s of the user's, half a second into JARVIS's line
headset = headset.astype(np.int16)
def through(c):
    return voice.level(b"".join(c.process(headset[i:i + 1600], talk[i:i + 1600]).tobytes() for i in range(0, 24000, 1600))[16000:35200])
spoke_at = voice.level(headset[8000:17600].tobytes())
assert through(echo._practised()) > spoke_at - 3 and through(echo.EchoCanceller(16000)) < spoke_at - 20, (spoke_at, through(echo._practised()), through(echo.EchoCanceller(16000)))
with patch.object(echo, "clean", lambda pcm, at: bytes(len(pcm))):  # every block cleaned to silence, as when only JARVIS's echo was heard
    voice.sd.RawInputStream = fake_mic([3000] * 90)
    assert voice.record(lambda: False) is None  # the recording gate hears the cleaned audio

# speech detection (Feature 02): Silero tells a voice from noise; the loudness check took a fan for speech
from jarvis import vad
core.settings["vad"] = True
assert vad.on() and vad.status()["ready"]
def fake_mic_audio(pcm):  # real audio, 0.1 s at a time
    class Mic:
        def __init__(self, callback, **kwargs):
            for i in range(0, len(pcm), 3200):
                callback(pcm[i:i + 3200])
        __enter__ = lambda self: self
        __exit__ = lambda self, *exc: None
    return Mic
rng = np.random.default_rng(7)
fan = np.concatenate([rng.standard_normal(3 * 16000) * 600, rng.standard_normal(6 * 16000) * 20]).astype(np.int16).tobytes()  # 3 s loud fan, then quiet
voice.sd.RawInputStream = fake_mic_audio(fan)
assert voice.record(lambda: False) is None  # Silero: no voice, so nothing goes to the cloud
core.settings["vad"] = False
voice.sd.RawInputStream = fake_mic_audio(fan)
assert voice.record(lambda: False) is not None  # the old loudness check would have sent the fan
core.settings["vad"] = True
real_session, probs = vad._session, iter([0.9, 0.1, 0.9, 0.9, 0.2, 0.0, 0.0, 0.0, 0.0])
vad._session = SimpleNamespace(run=lambda names, feed: (np.array([[next(probs)]], np.float32), feed["state"]))
d = vad.Detector()  # 0.1 s = 3 frames of 32 ms, and what is left over starts the next block
assert not d.speech(bytes(3200))  # 0.9 0.1 0.9: never two in a row
assert d.speech(bytes(3200))  # 0.9 again: two in a row across the blocks
assert not d.speech(bytes(3200))
core.settings["vad_level"], probs = "low", iter([0.6] * 6)  # "Kam": 0.6 isn't sure enough
assert not vad.Detector().speech(bytes(6400))
core.settings["vad_level"], probs = "high", iter([0.6] * 6)  # "Zyada": it is
assert vad.Detector().speech(bytes(6400))
core.settings["vad_level"] = "medium"
probs = iter([0.9, 0.9, 0.9, 0.1, 0.9] + [0.0] * 5)  # how much of a recording is speech: frames 2 and 3 (the first needs a second in a row)
assert abs(vad.seconds(bytes(1024 * 10)) - 2 * 0.032) < 1e-9
vad._session, vad.problem = None, "FileNotFoundError: test"  # model missing: the loudness check takes over
assert not vad.on() and not vad.status()["ready"] and vad.seconds(bytes(2048)) is None
vad._session, vad.problem = real_session, ""

# finished, or only paused? (Feature 03): the way the last words were spoken and where the sentence stops decide how long a silence ends the turn
from jarvis import turn
assert turn.on() and turn.status()["ready"] and 0 <= turn.sure(b"\x10\x27" * 16000) <= 1
assert turn.picture(b"").shape == turn.picture(bytes(20 * 32000)).shape == (80, 800)
tone = (np.sin(2 * np.pi * 1000 * np.arange(8 * 16000) / 16000) * 9000).astype(np.int16).tobytes()
assert abs(int(turn.picture(tone)[:, 400].argmax()) - 27) <= 1  # 1000 Hz is 15 on Slaney's scale of 0-45.2, in 80 bands
assert all(turn.hangs(t) for t in ["Chrome kholo aur", "file ko", "isko matlab", "open it and", "اس کو", "کھولو اور", "بات یہ جو ہے نا", "खोलो और", "pehla, ", "woh...", "yeh hai na"])
assert not any(turn.hangs(t) for t in ["", "Chrome kholo", "theek hai na?", "video bhej do.", "phir se", "kya", "بھیج دو۔", "बंद करो।", "stop"])
real_sure, says = turn.sure, [0.0]
turn.sure = lambda pcm: asks.append(len(pcm)) or says[0]
def ends_after(p, text, wait="normal"):  # the silence, in seconds, at which this turn ends
    core.settings["turn_wait"], says[0] = wait, p
    asks.clear()
    t = turn.Turn(lambda: text)
    return next(q / 10 for q in range(60) if t.over(b"", q / 10))
asks = []
assert ends_after(0.98, "video bhej do") == 0.9 and len(asks) == 1  # whole: no slower than before, and the model is asked once a pause
assert ends_after(0.05, "video bhej do") == 3.0 and ends_after(0.05, "Video bhej do.") == 1.2  # it hangs; it hangs, but is written as whole
assert ends_after(0.98, "video bhejo aur") == 3.0  # whole by its sound, but "aur" ends no sentence
assert ends_after(0.05, "haan") == ends_after(0.05, "ruko") == 0.9  # short answers are whole
assert ends_after(0.05, "") == 1.2  # no words: it was no speech
assert (ends_after(0.98, "kholo", "fast"), ends_after(0.05, "kholo", "fast")) == (0.6, 2.0) and ends_after(0.05, "kholo", "patient") == 4.5
core.settings["turn_wait"], says[0], said_so_far = "normal", 0.98, ["Chrome kholo aur"]
t = turn.Turn(lambda: said_so_far[0])
assert not any(t.over(b"", q / 10) for q in range(25)) and not t.over(b"", 0.0) and t.p is None  # 2.4 s of thinking, then they go on: one turn
said_so_far[0] = "Chrome kholo aur gaana chalao"
assert not t.over(b"", 0.8) and t.over(b"", 0.9)
said_so_far[0] = "Chrome kholo aur"  # words that come late change the answer, without a new wait
t = turn.Turn(lambda: said_so_far[0])
assert not t.over(b"", 1.5)
said_so_far[0] = "Chrome kholo aur gaana chalao"
assert t.over(b"", 1.6)
turn.sure, core.settings["vad"] = real_sure, False
voice.sd.RawInputStream = fake_mic([0] * 3 + [3000] * 10 + [20] * 40)
assert len(voice.record(lambda: False, over=lambda audio, quiet: quiet >= 3)) == 43 * 3200  # the recorder asks, and goes by the answer
core.settings["vad"], real_turn = True, turn._session
turn._session, turn.problem = None, "FileNotFoundError: test"  # model missing: 0.9 s of silence, as before
assert not turn.on() and not turn.status()["ready"]
turn._session, turn.problem = real_turn, ""
core.settings["turn"] = False
assert not turn.on()
core.settings["turn"] = True
assert all(voice.WAKE.search(t) for t in ["Jarvis, time kya hai", "jaarvis sun", "Jervis", "Jarvees", "جارویس میرے", "جاروس", "جاروِس", "जार्विस", "जारवीस", "जारविस"])
assert not any(voice.WAKE.search(t) for t in ["what time is it", "jars of jam", "service", "जरूर"])
assert all(voice.is_stop(t) for t in ["Jarvis ruko", "ruko ruko", "Bas karo.", "Bas!", "Stop.", "Jarvis, band karo", "chup ho jao", "جارویس رکو", "बस करो", "रुको"])
assert not any(voice.is_stop(t) for t in ["Chrome band karo", "bas ek file bana do", "Jarvis, Downloads kholo", "achha ruko main sochta hoon", "rukhsana ko call karo",
                                                "bas start karo", "بس سٹارٹ", "stop the music", "cancel download", "band karo video", "Jarvis", ""])
assert voice.is_stop("Garmi, garmi, ruk, ruk, ruk, stop.") and voice.is_stop("Jaris ruko") and voice.is_stop("Garvis, stop")  # the name misheard (15 Dec)
assert not any(voice.is_stop(t) for t in ["gaana roko", "video stop karo", "garmi band karo", "kaise ruk gaya", "service band karo", "garmi", "gaana ruk ruk"])
assert all(voice.is_stop(t) for t in ["bas karo yaar", "ruko ek minute", "stop it now", "بس کرو", "رک جاؤ", "ruk jao abhi"])
# a stop order with more words after it: the task ends and the words go to the brain; not a thing's name, nor the opposite
assert all(voice.stops_first(t) and not voice.is_stop(t) for t in [
    "Stop karo yaar, stop karo, tum kya kar rahe ho yaar.", "Jarvis ruko, pehle Downloads kholo", "ruk jao main batata hoon", "Stop it, what are you doing",
    "bas kar do yeh kya hai", "Jaris rukiye main sochta hoon", "رکو پہلے یہ کرو", "स्टॉप करो यार तुम क्या कर रहे हो"])
assert not any(voice.stops_first(t) for t in ["stop wala button dabao", "ruko mat chalte raho", "stop the music", "gaana stop karo", "bas start karo", "bas kar diya hai maine",
                                              "ruka hua kaam chalao", "band karo video", "rukhsana ko call karo", "stop kar ke dikhao", "Jarvis", ""])
assert voice.peak(array.array("h", [1000, -2000, 500]).tobytes()) == 2000

# fallback: a used-up key hands over to the next key, a busy model to the next model
def fake_key(fails):  # model -> error code this key gets
    def generate_content(model, **kwargs):
        if model in fails:
            raise errors.APIError(fails[model], {"error": {"message": "test", "details": [{"retryDelay": "50000s"}]}})
        return types.GenerateContentResponse(model_version=model)
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
core.MODELS, saved_models = ["m1", "m2"], core.MODELS
a = Agent()
a.clients = [fake_key({"m1": 429}), fake_key({"m1": 503}), fake_key({})]
assert a._call("hi", "test").model_version == "m1" and a.resting[(1, "m1")] > time.time() + 40  # used up, busy, then key 3
a.resting.clear()
a.clients = [fake_key({"m1": 504}), fake_key({}), fake_key({})]
assert a._call("hi", "test").model_version == "m2"  # a hung model is skipped, not waited on with every key
# a silent model doesn't keep the user waiting (66 s on 15 Dec): the next one is asked too, the first answer counts, and the silent one rests.
# One that is only slow still gets to answer when nobody else can
def slow_key(seconds, fails={}):
    quick = fake_key(fails)
    return SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, **kw: (time.sleep(seconds if model == "m1" else 0),
                                                                                     quick.models.generate_content(model, **kw))[1]))
a.resting.clear()
a.clients, agent.SLOW, began = [slow_key(1.5)], (0.1, 0.1), time.time()
assert a._call("hi", "test").model_version == "m2" and time.time() - began < 1 and a.resting["m1"] > time.time() + 40
a.resting.clear()
a.clients = [slow_key(0.4, {"m2": 429})]
assert a._call("hi", "test").model_version == "m1" and "m1" not in a.resting
# the same model on the next key comes first: it answers, and only the silent key rests. Both silent: then the next model
a.resting.clear()
a.clients, began = [slow_key(1.5), slow_key(0)], time.time()
assert a._call("hi", "test").model_version == "m1" and time.time() - began < 1 and (1, "m1") in a.resting and "m1" not in a.resting
a.resting.clear()
a.clients, began = [slow_key(1.5), slow_key(1.5), slow_key(0)], time.time()
assert a._call("hi", "test").model_version == "m2" and time.time() - began < 1 and "m1" in a.resting
a.clients, agent.SLOW = [fake_key({})], (4, 8)
a.resting.clear()
a.clients = [fake_key({"m1": 429, "m2": 429})] * 3
try:
    a._call("hi", "test")
    raise AssertionError("expected every key and model to be out")
except RuntimeError as e:
    assert "free had" in str(e)

# every key out: the local model answers, with the same tools
said = []
def fake_ollama(model, messages, **kwargs):
    said.append(messages[-1])
    if len(said) == 1:
        call = SimpleNamespace(function=SimpleNamespace(name="list_folder", arguments={"folder": str(core.ROOT)}))
        return SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call]))
    return SimpleNamespace(message=SimpleNamespace(content="Wahan main.py hai.<ur>وہاں مین ہے</ur>", tool_calls=None))
agent.ollama.chat, real_chat = fake_ollama, agent.ollama.chat
a.history = []
assert a.ask("is folder mein kya hai?") == ("Wahan main.py hai.", "Wahan main.py hai.", "ur")  # an old-style <ur> part is dropped
assert "main.py" in said[1]["content"] and len(a.history) == 2
agent.ollama.chat = real_chat
# a long task: a key that turns busy mid-task costs that one step on the next key, the steps already done don't run again
def fake_step(busy_at=None):
    def generate_content(model, contents, config):
        if len(contents) == busy_at:
            raise errors.APIError(503, {"error": {"message": "test"}})
        done = contents[-1].parts[0].function_response
        part = types.Part.from_text(text="Ho gaya.") if done else types.Part.from_function_call(name="say", args={"message": "Shuru!"})
        return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))])
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
a = Agent()
a.clients, said_lines[:], tools._said["at"] = [fake_step(busy_at=3), fake_step()], [], 0
assert a.ask("Ek project banao")[1] == "Ho gaya." and said_lines == ["Shuru!"] and len(a.history) == 4  # turn, call, result, reply
# "maine band kar diya" before any tool did it, or right after one that failed, isn't spoken (16 Dec); a plan, and a deed that was done, are
say_call = lambda text: types.FunctionCall(name="say", args={"message": text})
for text, did, spoken in (("Maine ek off kar diya hai.", {}, False), ("Ek band karti hoon.", {}, True), ("Maine ek off kar diya hai.", {("youtube", "{}"): "Error: nothing was done."}, False),
                          ("Maine ek off kar diya hai.", {("youtube", "{}"): "Paused now: x"}, True), ("Maine ek off kar diya hai.", {("say", "{}"): "Said."}, False)):
    said_lines[:], tools._said["at"] = [], 0
    assert (agent._run(say_call(text), {"say": tools.say}, dict(did), [0]) == agent.EARLY) is not spoken and bool(said_lines) is spoken, (text, did)
# the brain thinks a little before it acts; hearing, summaries and the like don't need it
levels = []
def level_of(model, contents, config):
    levels.append(config.thinking_config.thinking_level)
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text="Theek.")]))])
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=level_of))]
a._call("x", "chat", chat=True), a._call("x", "compact")
assert levels == [types.ThinkingLevel.LOW, types.ThinkingLevel.MINIMAL], levels
# stopped mid-task: the step under way finishes, no new step starts, and the history has no call left without its result
a.clients, said_lines[:], tools._said["at"] = [fake_step()], [], 0
assert a.ask("Ek project banao", stopped=lambda: bool(said_lines))[1] == "Ji, rok diya." and said_lines == ["Shuru!"]
assert [c.role for c in a.history[-4:]] == ["user", "model", "user", "model"] and "Stopped" in a.history[-1].parts[0].text
# words said while a task runs join it at its next step; words too late for it come back as leftover: nothing said is lost
seen_notes = []
def noted(model, contents, config):
    seen_notes.append(contents[-1].parts[0].text or "")
    if len(seen_notes) == 1:
        assert a.note("aur Downloads bhi dekh lo")  # said while the model was thinking
        part = types.Part.from_function_call(name="list_folder", args={"folder": str(core.ROOT)})
    else:
        assert a.note("phir YouTube bhi")  # said while the final answer was being written
        part = types.Part.from_text(text="Dono dekh liye.")
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))])
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=noted))]
assert a.ask("Desktop dekho")[1] == "Dono dekh liye." and "aur Downloads bhi dekh lo" in seen_notes[1] and a.leftover == ["phir YouTube bhi"]
assert not a.note("koi kaam nahi chal raha")  # no task running: the words become a message of their own
# short-term memory: the last messages ride in the system prompt, word for word, also after older turns are summarized
prompt = a._system()
assert "User (" in prompt and "): Desktop dekho" in prompt and "while you worked): aur Downloads" in prompt and "JARVIS: Dono dekh liye." in prompt
a.history = []
assert "Desktop dekho" in a._system()
for i in range(12):
    a.recent.append(f"User: {i}")
assert len(a.recent) == agent.RECENT and "User: 11" in a._system() and "User: 3\n" not in a._system()
answers = iter([[], [types.Part.from_text(text="Ji.")]])  # an empty answer first, as seen in real use
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, contents, config: types.GenerateContentResponse(
    candidates=[types.Candidate(content=types.Content(role="model", parts=next(answers)))])))]
assert a.ask("Kya haal hai?")[1] == "Ji."
# a reply that only promises the work (no tool ran) gets one reminder, then the work happens; a second promise is not pushed again
def scripted(*parts):
    replies, heard = iter(parts), []
    def generate_content(model, contents, config):
        heard.append(contents[-1].parts[0].text or "")
        return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[next(replies)]))])
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)), heard
client, heard = scripted(types.Part.from_text(text="[cheerful] Bilkul, abhi banata hoon!"),
                         types.Part.from_function_call(name="list_folder", args={"folder": str(core.ROOT)}), types.Part.from_text(text="Ho gaya."))
a.clients = [client]
assert a.ask("Ek calculator bana do")[1] == "Ho gaya." and "ends your turn" in heard[1] and len(heard) == 3
client, heard = scripted(types.Part.from_text(text="Main bana rahi hoon."), types.Part.from_text(text="Main bana rahi hoon."))
a.clients = [client]
assert a.ask("Ek calculator bana do")[1] == "Main bana rahi hoon." and len(heard) == 2
client, heard = scripted(types.Part.from_text(text="Wa alaikum salam!"))  # an ordinary answer is not touched
a.clients = [client]
assert a.ask("Salam")[1] == "Wa alaikum salam!" and len(heard) == 1
story = "Ek din woh boli ke main roz subah jaldi uthti hoon aur kaam karti hoon. " * 5  # a long answer full of "-ti hoon" is the answer
client, heard = scripted(types.Part.from_text(text=story))
a.clients = [client]
assert a.ask("Ek kahani sunao")[1].strip() == story.strip() and len(heard) == 1
# "I'll remember" without the memory tool is sent back once, also after other work; with it, or with memory switched off, it stands
claim, saved = types.Part.from_text(text="Theek hai, main yaad rakhungi."), core.MEMORY.read_text(encoding="utf-8") if core.MEMORY.exists() else None
client, heard = scripted(types.Part.from_function_call(name="list_folder", args={"folder": str(core.ROOT)}), claim,
                         types.Part.from_function_call(name="memory", args={"action": "add", "note": "Likes short answers"}), claim)
a.clients = [client]
assert a.ask("Jawab chhote diya karo")[1] == claim.text and len(heard) == 4 and "memory tool was not called" in heard[2]
assert "- Likes short answers" in core.MEMORY.read_text(encoding="utf-8")
core.MEMORY.unlink() if saved is None else core.MEMORY.write_text(saved, encoding="utf-8")
client, heard = scripted(claim, claim)
a.clients = [client]
assert a.ask("Jawab chhote diya karo")[1] == claim.text and len(heard) == 2  # one reminder, no loop
core.settings["memory"] = False
client, heard = scripted(claim)
a.clients = [client]
assert a.ask("Jawab chhote diya karo")[1] == claim.text and len(heard) == 1
core.settings["memory"] = True
assert all(agent.REMEMBERS.search(t) for t in ("yaad rakhoongi ji", "Maine yaad rakh liya", "yaad kar liya hai", "I'll remember that"))
assert not any(agent.REMEMBERS.search(t) for t in ("Mujhe yaad hai", "main yaad dila dungi", "yaad rakhiye ke kal chutti hai", "Do you remember?"))
# a reply right after a step that failed, or whose result isn't known, goes back once: "sent" was said three times of messages that weren't
for bad in ("Error: the text did NOT arrive", "Typed. It is not certain that it was sent: look before you report it.", "Its controls can't be read: look with a question.", tools.NO):
    assert agent._unkept("Ho gaya hai.", {"computer"}, ["ok", bad])[1].startswith("Aakhri qadam"), bad
assert agent._unkept("Ho gaya hai.", {"computer"}, ["Error: no window", "Typed 5 characters, pressed Enter."]) is None
assert agent._unkept("Yeh profile nahi mili. Kaun si kholun?", {"open_chrome"}, ["Error: no such profile"]) is None  # it asks: nothing is claimed
assert agent._unkept("Khol diya hai. Aur kuch?", {"open_chrome"}, ["Error: no such profile"])[1].startswith("Aakhri qadam")
# "sent" needs a step of this turn that sent something; "not sent" and turns without the computer are left alone
for text in ("Bilal ko message bhej diya hai.", "Photo bhej di gayi hai!", "I have sent it.", "Wo nahi mila tha, lekin message bhej diya hai."):
    assert agent._unkept(text, {"computer"}, ["Switched to Chat."])[0] == agent.NOT_SENT, text
    for proof in ("Typed 5 characters into field \"Message\", pressed Enter, and the field has let go of them.", 'Did click on button "Send".', "Pressed Enter."):
        assert agent._unkept(text, {"computer"}, [proof, "Switched to Chat."]) is None, proof
for text in ("Picture nahi bheji gayi.", "Message abhi tak nahi bhej diya gaya.", "It was not sent."):
    assert agent._unkept(text, {"computer"}, ["Switched to Chat."]) is None, text
assert agent._unkept("Message bhej diya hai.", {"worker"}, ["Started job w1"]) is None
# a browser the results don't name isn't where it was opened (16 Dec); a "not", plain "Chrome" and a turn without a browser are no such claim
beta, plain = ["Opened in Chrome Beta, in a new window: https://x.org"], ["Opened in Chrome (profile Amna · Amna Khan), in a new window: https://x.org"]
for text, results, right in (("Maine regular Chrome mein website khol di hai.", beta, "Chrome Beta"), ("Google Chrome mein khol diya hai.", beta, "Chrome Beta"),
                             ("Chrome Beta mein khol di hai.", plain, "Chrome"), ("Maine Edge khol diya hai.", beta, "Chrome Beta")):
    told = agent._unkept(text, {"open_chrome"}, results)
    assert told and f"the results of this turn name {right}:" in told[0], text
for text, results in (("Chrome mein khol di hai.", beta), ("Google Chrome Beta mein khol di hai.", beta), ("Normal Chrome mein khol di hai.", plain),
                      ("Chrome Beta mein khol di hai, normal Chrome mein nahi.", beta), ("Normal Chrome mein khol diya hai.", ["ok"]), ("Normal Chrome mein kholun?", beta)):
    assert agent._unkept(text, {"open_chrome"}, results) is None, text
# a deed is told, and no tool ran at all (15 Dec: "I have told him", after nothing): back once. Talk, refusals and older deeds may stand
for text in ("Ji, maine Bilal ko keh diya hai ke gaari tayyar hai. Sab set hai!", "YouTube khol diya hai.", "I've opened it for you.", "Note kar liya hai."):
    assert agent._unkept(text, set())[0] == agent.NOT_DONE and agent._unkept(text, {"say"}, ["Said. Keep working."])[0] == agent.NOT_DONE, text
for text in ("Maine abhi tak nahi bheja.", "Wo message main ne pehle hi bhej diya tha.", "Aap ne bohat achha kaam kar liya hai!", "Kya aap ne file bana li hai?",
             "Agar aap ne khol diya hai to bata dein.", "Pakistan ne match jeet liya hai.", "Main theek hoon, aap sunaiye."):
    assert agent._unkept(text, set()) is None, text
assert agent._unkept("YouTube khol diya hai.", {"open_chrome"}, ["Opened in Chrome Beta"]) is None
assert agent._unkept("Bilal ko keh diya hai.", {"computer"}, ["Switched to Chat."])[0] == agent.NOT_SENT
assert agent._unkept("Message bhej diya hai.", {"computer"}) is None  # an engine that doesn't show its steps' results can't be judged by them
assert agent._unkept("Bhej diya hai.", {"computer"}, ["Did click on Send.\nNothing on the screen changed, so it may have had no effect. Don't repeat it blindly: look first."])
# after some work too, a reply must not end on a deed to come; a report, a state, or a word handed to the user may stand
for text in ("File window khul gayi hai, main abhi bhej deti hoon!", "[cheerful] Main dobara koshish karti hoon.", "Opened it. I'll send it now."):
    assert agent._unkept(text, {"computer"}, ["has let go of them"])[0] == agent.NUDGE, text
for text in ("Photo bhej di hai.", "Main ye nahi kar sakti hoon.", "Aap bata dein, main bhej deti hoon.", "Kya main bhej doon?", "Jab aap kahein ge main bhej deti hoon.",
             "Main dekh rahi hoon ke ye khula hai. Sab theek hai.", "Main aap ke jawab ka intezar kar rahi hoon."):
    assert agent._unkept(text, {"computer"}, ["has let go of them"]) is None, text
# words said as the last task ended are marked, so that a repeated sentence isn't done twice
client, heard = scripted(types.Part.from_text(text="Ji, wo ho chuka hai."))
a.clients = [client]
assert a.ask("usko bhi keh do", kind="late")[1] == "Ji, wo ho chuka hai." and " · late] usko" in heard[0]
done_it = types.Part.from_text(text="Bhej diya hai.")
client, heard = scripted(types.Part.from_function_call(name="computer", args={"action": "click", "target": "99"}), done_it, done_it)
a.clients = [client]
assert a.ask("Usay salam bhejo")[1] == done_it.text and len(heard) == 3 and agent.NOT_SENT[:60] in str(heard[2])  # asked back once, no loop
# stuck: the same call with the same result again, or three failures in a row, comes back with a note to change course
done, fails = {}, [0]
flaky = {"fetch": lambda **kw: "Error: 404 Not Found", "ok": lambda: "done", "script": lambda: "Traceback (most recent call last): x\n(exit code 1)"}
assert agent._run(SimpleNamespace(name="fetch", args={"url": "a"}), flaky, done, fails) == "Error: 404 Not Found"
assert agent._run(SimpleNamespace(name="script", args=None), flaky, done, fails).endswith("(exit code 1)") and fails == [2]
third = agent._run(SimpleNamespace(name="fetch", args={"url": "a"}), flaky, done, fails)
assert "already made this exact call" in third and "3 attempts in a row have failed" in third
assert agent._run(SimpleNamespace(name="ok", args={}), flaky, done, fails) == "done" and fails == [0]
assert "no tool named" in agent._run(SimpleNamespace(name="nope", args={}), flaky, done, fails)
# a link in the user's own message counts as real for download
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, contents, config: types.GenerateContentResponse(
    candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text="Ji.")]))])))]
a.ask("yeh file save karo https://files.example.net/setup.zip")
assert "https://files.example.net/setup.zip" in tools._seen_urls
core.MODELS = saved_models

# voice: [tone] and [sound] marks become Gemini's style and sound tags; the chat shows neither
assert voice.directions("[soft and slow] Sir... [Sigh] afsos hai. [steady] Main yahin hoon [1, 2].") == [
    ("soft and slow", "Sir... <sigh> afsos hai."), ("steady", "Main yahin hoon [1, 2].")]
assert voice.directions("[laughs] Haan! [neutral] Theek.") == [("", "<laugh> Haan!"), ("", "Theek.")]
assert voice.plain("[cheerful] Ho gaya! [soft chuckle] Theek.") == "Ho gaya! Theek."
assert agent._split("[warm] Salam.", "ur") == ("Salam.", "[warm] Salam.", "ur")
saved_voice = core.settings["voice"]
for g, verb in [("female", "karti hoon"), ("male", "karta hoon")]:  # grammar follows the chosen voice
    core.settings["voice"] = g
    prompt = Agent()._system()
    assert verb in prompt and "Mr. Farman" in prompt and "03301980891" not in prompt  # the persona is read only when asked
core.settings["voice"] = saved_voice

# voice fallback: a used-up key hands over to the next key, every key out to Gemini Live; Space stops it
def fake_voice_key(code=None):
    def generate_content_stream(model, contents, config):
        if code:
            raise errors.APIError(code, {"error": {"message": "test"}})
        data = "+".join(f"{p.get('speech_metadata', {}).get('style', '')}|{p['text']}" for p in contents[0]["parts"]).encode()
        yield SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=data))]))])
    return SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate_content_stream))
class Speaker:
    def __init__(self, **kwargs): pass
    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: None
    write = lambda self, pcm: played.append(pcm)
    abort = lambda self: played.append("silent")
    start = lambda self: played.append("on")
    latency = 0.0
def broken(*args):
    raise RuntimeError("down")
    yield
def voice_keys(*fakes):
    core.KEYS, voice._clients, voice._rest = ["key"] * len(fakes), dict(enumerate(fakes)), {}
real_speaker, real_live, real_keys, played, started = voice.sd.RawOutputStream, voice._live, core.KEYS, [], []
voice.sd.RawOutputStream = Speaker
voice_keys(fake_voice_key(429), fake_voice_key())
assert voice.say("[warm] Salam. [laugh] Haan.", "female", lambda: False, lambda: started.append(1)) == "gemini-3.8-flash-tts"
A = voice.ACCENT  # every line carries the Urdu accent direction, after its tone
assert played == [f"warm; {A}|Salam. <laugh> Haan.".encode()] and started == [1] and voice._rest[(0, "gemini-3.8-flash-tts")] > time.time()
played.clear()
voice_keys(fake_voice_key())
voice.say("[warm] Salam. [excited] Ho gaya!", "female", lambda: False)
assert played == [f"warm; {A}|Salam.+excited; {A}|Ho gaya!".encode()]  # the whole reply in one request, each tone its own part
played.clear()
voice_keys(fake_voice_key(429))
voice._live = lambda client, model, parts, name: iter([b"live"])
assert voice.say("Hello", "male", lambda: False) == voice.LIVE_MODEL and played == [b"live"]
played.clear()
voice_keys(fake_voice_key())
voice.say("Hello", "male", lambda: True)
assert played == []  # stopped before a sound
# the user talks over it: silent at once, then on from the gap between two words just before; what they didn't hear is told when new words end it
LINE, loud_s, gap_s = "Pehla hissa yahan hai, dusra hissa wahan hai.", b"\x10\x27" * 24000, b"\0\0" * 2400
voice._live = lambda client, model, parts, name: iter([loud_s + gap_s + loud_s])  # 1 s of sound, 0.1 s of nothing, 1 s of sound
for ending, goes_on in ((False, True), (True, False)):
    voice_keys(fake_voice_key(429))
    played.clear()
    begun, cuts, waits = [], [], iter([True] * 3)
    pieces = lambda: sum(isinstance(p, bytes) for p in played)
    voice.say(LINE, "male", lambda: ending and "silent" in played, lambda: begun.append(1), lambda: pieces() >= 13 and next(waits, False), cuts.append)
    if goes_on:
        at = played.index("silent")
        assert at == 13 and played[at + 1] == "on" and "silent" not in played[at + 1:] and begun == [1, 1] and not cuts
        after = b"".join(played[at + 2:])  # from inside the gap, 1 s in: every word of the second half, and none of the first half again
        assert gap_s[:2400] in after[:4800] and after.count(b"\x10\x27" * 24000) == 1 and len(after) <= len(gap_s + loud_s), len(after)
    else:
        assert played[-1] == "silent" and cuts == ["hai, dusra hissa wahan hai."], cuts  # about there: rather a word twice than one lost
for text, on in (("Haan, ab aage bolo.", True), ("jaari rakho", True), ("theek hai", False), ("aage wali dukaan batao", False), ("go on", True)):
    assert voice.is_go_on(text) is on, text
assert voice._unsaid("[warm] Ek do teen", 1) == "" and voice._unsaid("[warm] Ek do teen", 0) == "Ek do teen"
for text, nod in (("Hmm, acha", True), ("theek hai", True), ("haan haan aage bolo", True), ("ٹھیک ہے", True), ("हाँ ठीक है", True), ("Jarvis", False),
                  ("theek hai, gaana chalao", False), ("nahi", False), ("ruko", False), ("", False), ("acha yeh kya hai", False)):
    assert voice.is_nod(text) is nod, text
voice_keys(fake_voice_key(429))
voice._live = broken
try:
    voice.say("Hello", "male", lambda: False)
    raise AssertionError("expected no voice")
except RuntimeError as e:
    assert "no Gemini key" in str(e)

# live ears: the speech streams while spoken and the final text comes after its end; noise gets nothing; a used-up key hands over
def fake_ear(before=(), after=(), down=False):  # ("interim" or "final", text) messages Google sends before and after the end of the speech
    @contextlib.asynccontextmanager
    async def connect(model, config):
        if down:
            raise RuntimeError("quota")
        ended = asyncio.Event()
        async def send_realtime_input(audio=None, audio_stream_end=None):
            sent.append(audio.data) if audio else ended.set()
        def message(kind, text):
            t = SimpleNamespace(text=text)
            return SimpleNamespace(server_content=SimpleNamespace(interim_input_transcription=t if kind == "interim" else None,
                                                                  input_transcription=t if kind == "final" else None))
        async def receive():
            for m in before:
                yield message(*m)
            await ended.wait()
            for m in after:
                yield message(*m)
            await asyncio.sleep(9)  # then Google sends nothing more
        yield SimpleNamespace(send_realtime_input=send_realtime_input, receive=receive)
    return SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=connect)))
def listen(*fakes):
    voice_keys(*fakes)
    sent[:], words[:] = [], []
    ears = voice.Ears(words.append)
    ears.feed(b"ab")
    ears.feed(b"cd")
    try:
        return ears.finish()
    finally:
        wholes.append(ears.whole)
real_wait, sent, words, wholes = (voice.FINAL_WAIT, voice.SETTLED), [], [], []
HI, TIME = ("interim", "मेरे कंप्यूटर"), ("final", "Mere computer mein kya time hai?")
voice.FINAL_WAIT, voice.SETTLED = 5, 0.1
assert listen(fake_ear(down=True), fake_ear([HI], [TIME])) == TIME[1] and sent == [b"ab", b"cd"] and words == [HI[1]]
assert voice._rest[(0, voice.STT_MODEL)] > time.time()  # the used-up key rests
start = time.time()
assert listen(fake_ear([HI, TIME])) == TIME[1] and time.time() - start < 2  # finished before the end (a pause): no long wait
assert listen(fake_ear([TIME, ("interim", "aur")], [("final", "aur date?")])) == TIME[1] + " aur date?"  # unfinished words get their final
voice.FINAL_WAIT = 0.3
assert listen(fake_ear()) == "" and all(wholes)  # noise: no text, nothing made up
assert listen(fake_ear([HI])) == HI[1] and not wholes[-1]  # no final in time: the words heard so far still count, but it is known that they may be half
assert listen(fake_ear([TIME, ("interim", "aur")])) == TIME[1] + " aur" and not wholes[-1]
voice_keys(fake_ear([], [TIME]))  # a whole recording at once, with a second of silence behind it
sent[:] = []
assert voice.hear(b"abcd") == TIME[1] and sent == [b"abcd" + bytes(32000)]
try:
    listen(fake_ear(down=True))
    raise AssertionError("expected no key to listen")
except RuntimeError as e:
    assert "no Gemini key could listen" in str(e)
voice.FINAL_WAIT, voice.SETTLED = real_wait
voice.sd.RawOutputStream, voice._live, core.KEYS = real_speaker, real_live, real_keys

# speech queue: updates while JARVIS works, then the reply, in order; a line from an older turn stays silent
import main
from jarvis import bar, presence
api = main.Api.__new__(main.Api)  # just the speaking part, without the window, mic or Gemini
PLAIN = {"_task": "", "_hushed": -1, "_spoke": 0.0, "_unprivate": False, "_length": 0.0, "_called": -1}
api.__dict__.update(PLAIN)
api._lines, api._turn, api._working, api._inbox, api._quiet = queue.Queue(), 2, 2, queue.Queue(), threading.Event()
spoken_lines, real_say = [], voice.say
voice.say = lambda text, gender, stopped, *_: spoken_lines.append(text) or "m"
api._held, api._drop, api._line, api._unheard, api._known = threading.Event(), threading.Event(), None, "", {}
api._bar = bar.Bar(core.settings, {})
threading.Thread(target=api._speaker, daemon=True).start()
for line in [(2, "[cheerful] Shuru!", False), (1, "purana jawab", True), (2, "Ho gaya.", True)]:
    api._lines.put(line)
assert api._quiet.wait(3) and spoken_lines == ["[cheerful] Shuru!", "Ho gaya."]
api.send("Jarvis ruko")  # a stop word ends the task and the voice, and is not a new task
assert api._turn == 3 and api._inbox.empty()
api.send("Jarvis, Desktop pe kya hai?")
assert api._inbox.get_nowait() == (4, "Jarvis, Desktop pe kya hai?", "user")
# "aage bolo" after "ruko" says the rest that was cut off, without asking the brain; with nothing cut off it is a message like any other
api._unheard = "dusra hissa."
api._quiet.clear()
api.send("haan ab aage bolo")
assert api._quiet.wait(3) and spoken_lines[-1] == "dusra hissa." and api._inbox.empty()
api._unheard = ""
api.send("aage bolo")
assert api._inbox.get_nowait()[1] == "aage bolo"
# a word of its own (awareness): shown with its reason, spoken, and known to the brain for an answer like "haan"; in the chats only if allowed
shown_self, real_emit, core.emit, real_transcript, kept_self = [], core.emit, lambda event, **d: shown_self.append(d.get("text", d.get("value"))), core.transcript, []
core.transcript, api._agent, keep_before = lambda who, text: kept_self.append(text), SimpleNamespace(recent=[]), core.settings["aware_keep"]
for keep in (False, True):
    core.settings["aware_keep"] = keep
    api._quiet.set()
    api._remark("Report tayyar hai.", "aap wapas aaye")
    assert api._quiet.wait(3) and spoken_lines[-1] == "Report tayyar hai." and len(kept_self) == keep
assert "💡 Report tayyar hai.\n(Abhi kyun: aap wapas aaye)" in shown_self and shown_self[-1] == "idle" and "because aap wapas aaye: Report" in api._agent.recent[0]
core.emit, core.transcript, core.settings["aware_keep"] = real_emit, real_transcript, keep_before
voice.say = real_say
voice._clients, voice._rest = {}, {}
# hands-free drops nothing said, without "Jarvis" too: a new message when JARVIS is free, a note to the task while it works
heard_texts, sent, noted_texts, busy = [], [], [], [False]
def fake_hear(stopped, **kwargs):
    if len(heard_texts) == 1:
        core.settings["handsfree"] = False
    return heard_texts.pop(0)
def hands_free(*heard, mic="HP"):
    core.settings["handsfree"], heard_texts[:], sent[:], noted_texts[:] = True, list(heard), [], []
    real_device, echo.device = echo.device, lambda kind: mic
    try:
        api._handsfree()
    finally:
        echo.device = real_device
api._theirs = lambda pcm: ""  # the fake recordings are no sound; its own test comes below
api._record, api._read, api.send = fake_hear, lambda text, level, sure=True: (text, level, sure), lambda text, kind="user": sent.append(text if kind == "user" else (text, kind))
api._edge, api._mic, api._voices, api._muted, api._ptt, api._holder, api._lock = False, None, main.deque(maxlen=10), False, (False, 0), 0, threading.Lock()
api._agent = SimpleNamespace(note=lambda text: busy[0] and not noted_texts.append(text))
hands_free(("desktop pe kya hai", 56), ("", 0), ("theek hai", 55))
assert sent == ["desktop pe kya hai", "theek hai"]
busy[0] = True  # a task runs: the words go into it, a stop word still stops
hands_free(("aur downloads bhi", 54), ("ruko", 50))
assert noted_texts == ["aur downloads bhi"] and sent == ["ruko"]
busy[0] = False
# another program is in a call: only the choice "pause" closes the mic of hands-free, and only for as long as the call lasts
assert core.settings["bar_call"] == "pause"  # by default: what is dictated to another app is no order (16 Dec)
saved_call, api._bar.call = core.settings["bar_call"], "zoom.exe"
for choice, closed in (("hide", False), ("pause", True), ("show", False)):
    core.settings["bar_call"] = choice
    assert api._in_call() is closed
core.settings["bar_call"] = "pause"
threading.Timer(0.3, lambda: setattr(api._bar, "call", "")).start()
start = time.time()
hands_free(("call ke baad", 55), ("", 0), mic="Call")
assert sent == ["call ke baad"] and time.time() - start >= 0.3
core.settings["bar_call"] = saved_call
# a far voice (TV, someone across the room) comes in far quieter than the user's own: dropped only past FAR_DB, never while learning
hands_free(("TV ki awaaz", 30), ("dheemi baat", 45), ("bas", 20), ("Jarvis bas", 20))
assert sent == ["dheemi baat", "Jarvis bas"], sent  # 26 dB under the usual: dropped; 11 dB under: the user speaking softly; "bas" too, unless JARVIS is named
hands_free(("naya mic", 30), mic="Realtek")  # another mic (headset out): learns its level again instead of dropping
assert sent == ["naya mic"]
assert api._known["HP"] == [56, 55, 54, 45] and json.loads(core.LOUDNESS.read_text(encoding="utf-8"))["Realtek"] == [30], api._known
# known from the last start; only what is surely the user's shifts the measure, so a TV that gets through can't become "usual"; by name it
# counts from anywhere
api._mic, api._known = None, {"HP": [66, 68, 67]}
hands_free(("TV", 40), ("TV zor se", 52), ("Jarvis, sun lo", 45), ("meri baat", 60))
assert sent == ["TV zor se", "Jarvis, sun lo", "meri baat"] and api._known["HP"] == [66, 68, 67, 45, 60], (sent, api._known)
# the user talks over JARVIS: a nod, noise or a far voice leave its line as it is, words for the task or a new message end it
api._mic, api._known = None, {"HP": [66, 68, 67]}
for line, heard, works, ends, went in (("Kahani yeh hai.", ("hmm acha", 66), False, False, []), ("Kahani yeh hai.", ("TV", 40), False, False, []),
                                       ("Kya bhej doon?", ("haan", 66), False, False, ["haan"]), ("Dekh rahi hoon.", ("haan theek hai", 66), True, False, []),
                                       ("Dekh rahi hoon.", ("aur woh bhi", 66), True, True, []), ("Kahani yeh hai.", ("mausam batao", 66), False, False, ["mausam batao"])):
    api._line, busy[0] = line, works
    api._held.set(), api._drop.clear()
    api._holder = 1
    hands_free(heard)
    assert sent == went and api._drop.is_set() == ends and not api._held.is_set() and noted_texts == (["aur woh bhi"] if ends else []), (line, heard, sent)
api._line, busy[0] = None, False
api._drop.clear()
# Settings > Rokna: JARVIS isn't interrupted: its line goes on, the words join the task or come after it; "ruko" still ends it
core.settings["interrupt"] = False
for works, words, went, noted in ((True, "aur woh bhi", [], ["aur woh bhi"]), (False, "mausam batao", [], []), (False, "ruko", ["ruko"], [])):
    api._line, busy[0], api._turn = "Kahani yeh hai.", works, 4
    hands_free((words, 66))
    assert sent == went and noted_texts == noted and not api._drop.is_set(), (words, sent, noted_texts)
assert api._inbox.get_nowait() == (4, "mausam batao", "user") and api._inbox.empty()
core.settings["interrupt"], api._line = True, None
# when "Jarvis" has to be in a sentence: never; only while it talks or works; always, but for the answer right after JARVIS's own words
for wake, quiet, spoke, words, taken in (("never", False, 0, "kuch karo", True), ("talking", True, 0, "kuch karo", True), ("talking", False, 0, "kuch karo", False),
                                         ("talking", False, 0, "Jarvis kuch karo", True), ("talking", False, 0, "جاروس کچھ کرو", True), ("always", True, 60, "kuch karo", False),
                                         ("always", True, 5, "doosri wali", True), ("always", False, 5, "kuch karo", False), ("always", False, 60, "ruko", True)):
    core.settings["wake"], api._spoke = wake, time.time() - spoke
    (api._quiet.set if quiet else api._quiet.clear)()
    sent[:] = []
    api._heard(words, 66)
    assert sent == ([words] if taken else []), (wake, quiet, spoke, words, sent)
core.settings["wake"] = "never"
# orders to end everything, and orders to be quiet, in any script and nothing else in them
for text, ends in (("sab kaam rok do", True), ("Jarvis sab kuch band kar do kaam", True), ("stop everything", True), ("سب کام روک دو", True), ("सब काम रोक दो", True), ("sab band karo", False),
                   ("sab mat roko", False), ("ruko", False), ("sab kaam rok kar report likho", False), ("saare downloads dikhao", False)):
    assert voice.stops_all(text) is ends, text
for text, hush in (("chup ho jao", True), ("apni awaaz band karo", True), ("bolna band karo Jarvis", True), ("چپ ہو جاؤ", True), ("ख़ामोश", True), ("awaaz barhao", False), ("chup chap file kholo", False)):
    assert voice.hushes(text) is hush, text
# what they do: "chup" silences the rest of the task's lines and the task goes on; "sab kaam rok do" ends the task, the jobs and the downloads
ender = main.Api.__new__(main.Api)
ender.__dict__.update(PLAIN)
ender._lines, ender._turn, ender._working, ender._inbox, ender._quiet, ender._drop = queue.Queue(), 5, 5, queue.Queue(), threading.Event(), threading.Event()
ender._held, ender._line, ender._unheard, ender._task = threading.Event(), "Dekh raha hoon.", "", "report likho"
ender._bar = SimpleNamespace(call="")
ender._agent = SimpleNamespace(busy=lambda: True)
ended_jobs, real_worker_cancel, real_recent = [], main.worker.cancel, main.worker.recent
main.worker.cancel, main.worker.recent = ended_jobs.append, lambda: [{"id": "w1", "goal": "site banao", "status": "running"}, {"id": "w2", "goal": "purana", "status": "done"}]
tools._jobs[91] = {"title": "Film", "files": set(), "done": 0, "total": 0, "state": "downloading", "stop": threading.Event()}
ender.send("chup ho jao")
assert ender._turn == 5 and ender._hushed == 5 and ender._drop.is_set() and ender._inbox.empty()
assert [j["id"] for j in ender.running()] == ["now", "w1", "#91"]
# a goal stands in that list, with its job as one thing; "ruko", Esc and the bar's Stop end it, "chup" doesn't, "ruko, ..." only while JARVIS does nothing else
real_goals, stopped_goals = (main.goal.recent, main.goal.stop_all, main.goal.stop), []
main.goal.recent, main.goal.stop_all, main.goal.stop = lambda: [{"id": "g3", "job": "w1", "what": "Goal 2/20: shop"}], lambda: stopped_goals.append("all"), stopped_goals.append
assert [j["id"] for j in ender.running()] == ["now", "g3", "#91"]
ender.stop_one("g3")
assert stopped_goals == ["g3"] and not ended_jobs
aside = main.Api.__new__(main.Api)
aside.__dict__.update(ender.__dict__, _line=None, _inbox=queue.Queue(), _quiet=threading.Event())
for words, free, ends in (("ruko", False, True), ("ruko, pehle yeh batao ke kal kya hai", True, True), ("ruko, pehle yeh batao ke kal kya hai", False, False), ("chup ho jao", False, False), ("kal kya hai", True, False)):
    stopped_goals[:] = []
    (aside._quiet.set if free else aside._quiet.clear)()
    aside.send(words)
    assert bool(stopped_goals) is ends, (words, free)
stopped_goals[:] = []
aside._emergency(), aside._bar_stop()
assert stopped_goals == ["all", "all"]
main.goal.recent, main.goal.stop_all, main.goal.stop = real_goals
ender.stop_one("#91")
assert tools._jobs[91]["stop"].is_set() and ender._turn == 5 and not ended_jobs  # that one alone
tools._jobs[91]["stop"].clear()
ender.send("sab kaam rok do")
assert ender._turn == 6 and ended_jobs == ["w1"] and tools._jobs[91]["stop"].is_set() and ender._lines.get_nowait()[:2] == (6, "Sab rok diya.")
del tools._jobs[91]
main.worker.cancel, main.worker.recent = real_worker_cancel, real_recent
said_after, real_say = [], voice.say  # a line of the silenced turn isn't spoken; a reminder after it is
voice.say = lambda text, *_: said_after.append(text) or "m"
ender._hushed, ender._line = 6, None
threading.Thread(target=ender._speaker, daemon=True).start()
for line in ((6, "nahi", False), (6, "yeh bhi nahi", True), (6, "Chai ka waqt.", True)):
    ender._lines.put(line)
until = time.time() + 3
while not said_after and time.time() < until:
    time.sleep(0.02)
assert said_after == ["Chai ka waqt."]
voice.say = real_say
# the mic is open again while the last words are still being understood, and the voice stays held by the words that came meanwhile
order, api._held = [], threading.Event()
def slow_read(text, level):
    time.sleep(0.2)
    order.append(("read", text, api._held.is_set()))
    return text, level, True
def quick_record(stopped, wait):
    order.append(("record", wait))
    if wait == 2:
        api._holder = 2
        api._held.set()
        while len(order) < 3:  # the first recording is read while this one runs
            time.sleep(0.01)
        time.sleep(0.05)
        order.append(("still held", api._held.is_set()))
        core.settings["handsfree"] = False
    return ("pehli", 66) if wait == 1 else ("doosri", 66)
real_parts, api._record, api._read = (api._record, api._read), quick_record, slow_read
hands_free()
assert order == [("record", 1), ("record", 2), ("read", "pehli", True), ("still held", True), ("read", "doosri", True)] and sent == ["pehli", "doosri"], order
assert not api._held.is_set()
api._record, api._read = real_parts
# "haan" to an open question answers it: it is no new message and no word for the running task; anything else typed or sent closes it with no
said = []
real_speak, core.speak = core.speak, lambda text: None
for text, kept, answer in (("haan", [], True), ("acha chhodo, gaana chalao", ["acha chhodo, gaana chalao"], None)):
    ask = threading.Thread(target=lambda: said.append(real_confirm("Save karun?", voice=True)))
    ask.start()
    while not core.asking():
        time.sleep(0.01)
    hands_free((text, 60))
    assert sent == kept and core.asking() == (answer is None), (sent, text)
    core.settle(False), ask.join(2)
assert said == [True, False]
# the same while the task that asks runs: other words end the question and are the new message, they don't wait behind it as a note; a nod, or
# words that were heard badly, leave it open, and a badly heard "haan" is no yes
busy[0] = True
for heard, went, open_still in ((("sirf doosri wali", 60), ["sirf doosri wali"], True), (("acha", 60), [], True), (("haan", 60, False), [], True), (("haan", 60), [], False),
                                (("nahi", 60, False), [], False)):
    ask = threading.Thread(target=lambda: said.append(real_confirm("Save karun?", voice=True)))
    ask.start()
    while not core.asking():
        time.sleep(0.01)
    hands_free(heard)
    assert sent == went and core.asking() is open_still, (heard, sent, core.asking())  # send() itself is a stub here: it is what closes the question
    core.settle(False), ask.join(2)
busy[0] = False
# heard badly: a new message says so; words that join a task carry it along
hands_free(("ek script likho", 60, False))
assert sent == [("ek script likho", "unclear")]
busy[0] = True
hands_free(("aur woh bhi", 60, False))
assert noted_texts == ["aur woh bhi" + tools.UNCLEAR] and not sent
# what may be the password, heard badly, goes neither into the box nor to the task or the chat
box = threading.Thread(target=lambda: said.append(core.password("Example login", "example.com")))
box.start()
while not core.password_open():
    time.sleep(0.01)
hands_free(("Lark 4471", 60, False))
assert core.password_open() and not sent and not noted_texts
core.give(core.password_open(), ""), box.join(2)
assert said.pop() == ("", False)
busy[0] = False
# nothing is done on words that were heard badly before the user has said yes, once for the whole message; looking needs none. The question is read
# out with the words in it, but never with a password
asked_for, deeds, stub_confirm = [], [], core.confirm
@tools.tool
def write_file(file: str, content: str) -> str:
    deeds.append(file)
    return "Wrote it"
@tools.tool
def list_folder(folder: str) -> str:
    return "3 items"
for words, unclear, yes, questions, done in (("ek script likho", False, False, 0, 2), ("ek script likho", True, True, 1, 2), ("ek script likho", True, False, 1, 0),
                                             ("ek script likho" + tools.UNCLEAR, False, False, 1, 0)):
    asked_for[:], deeds[:] = [], []
    core.confirm = lambda command, voice=False: asked_for.append((command, voice)) or yes
    tools.hear(words, unclear=unclear)
    assert list_folder(folder="x") == "3 items" and not asked_for
    results = [write_file(file=f, content="x") for f in ("a", "b")]
    assert len(asked_for) == questions and len(deeds) == done and results == ["Wrote it" if done else tools.MISHEARD] * 2, (words, unclear, yes, asked_for, deeds)
    assert not asked_for or "kaha: ek script likho? Haan" in asked_for[0][1] and "heard badly" not in asked_for[0][0]
tools.hear("mera wifi password Lark4471 hai usko likho", unclear=True)
asked_for[:] = []
assert write_file(file="a", content="x") == tools.MISHEARD and "Lark4471" not in "".join(asked_for[0]), asked_for
for name, args, free in (("computer", {"action": "look"}, True), ("computer", {"action": "click", "target": "5"}, False), ("run_command", {"command": "Get-Date"}, True),
                         ("run_command", {"command": "Remove-Item x"}, False), ("run_command", {}, False), ("volume", {}, True), ("volume", {"to": "50"}, False),
                         ("worker", {"action": "status"}, True), ("worker", {"action": "start", "task": "x"}, False), ("memory", {"action": "recall"}, True),
                         ("memory", {"action": "add"}, False), ("youtube", {"action": "play"}, False), ("open_chrome", {}, False), ("say", {"message": "x"}, True)):
    assert tools.meant(name, args) is free, (name, args)  # the question was answered with no: what only looks goes on, nothing else
tools.hear("")
assert tools.meant("write_file", {})
core.confirm = stub_confirm
# two listeners, one speech: compared by sound, over the scripts; a bare time code is what the model writes for silence, "8:30" is an answer
for one, two, same in (("میں نے ایک رپورٹ لکھنی ہے", "maine ek report likhni hai kal tak", True), ("मुझे रिपोर्ट भेज दो", "mujhe report bhej do abhi", True),
                       ("میں نے ایک رپورٹ لکھنی ہے", "kya mausam hai aaj lahore mein", False), ("", "kuch", False), ("kuch", "", False)):
    assert voice.agree(one, two) is same, (one, two)
for wrote, text in (("00:00", ""), ("00:00: 00:03", ""), ("0:00", ""), ("[Music]", ""), ("8:30", "8:30"), ("10:00", "10:00"), ("00:00 theek hai", "00:00 theek hai")):
    assert agent.Agent.transcribe(SimpleNamespace(_call=lambda *_: SimpleNamespace(text=wrote)), b"") == text, wrote
core.speak = real_speak
# Mute: the mic isn't opened at all until Unmute; the recording that runs when it is pressed ends; hands-free switched on again listens
seen_open = []
def muted_hear(stopped, **kwargs):
    seen_open.append((api._muted, stopped()))
    if len(seen_open) == 1:
        api.mute(True)
        assert stopped()  # the open recording ends at once
        threading.Timer(0.5, api.mute, [False]).start()
        return "pehle kahi baat", 56
    core.settings["handsfree"] = False
    return "baad ki baat", 56
api._record, began = muted_hear, time.time()
hands_free()
assert seen_open == [(False, False)] * 2 and time.time() - began >= 0.5 and sent == ["pehle kahi baat", "baad ki baat"], (seen_open, sent)
api.mute(True)  # kept for the next start; hands-free switched off or on forgets it
assert json.loads(core.SETTINGS.read_text(encoding="utf-8"))["muted"] is True
api._record, saved_hf = fake_hear, core.settings["handsfree"]
real_save, core.save_settings = core.save_settings, lambda: None
api.set("handsfree", False)
assert api._muted is False and core.settings["muted"] is False
core.save_settings, core.settings["handsfree"] = real_save, saved_hf
# the global key: combinations that would take typing, copying or Windows' own keys away from the user are refused
from jarvis import hotkey
for combo in ("f9", "ctrl+space", "ctrl+alt+j", "win+shift+f5", "Alt+F8"):
    assert hotkey.check(combo), combo
for combo in ("a", "space", "shift+space", "ctrl+c", "shift+a", "f12", "alt+f4", "ctrl+alt", "semicolon", ""):
    try:
        hotkey.check(combo)
    except ValueError as e:
        assert str(e)
    else:
        raise AssertionError(combo)
# real Windows registration (F22-F24: on no keyboard), with the press itself only pretended
pressed, key_log = [False], []
real_held, hotkey.held = hotkey.held, lambda codes: pressed[0]
key = hotkey.Hotkey(lambda: key_log.append("down"), lambda: key_log.append("up"))
def hit(seconds=0.1):
    pressed[0] = True
    hotkey.user32.PostThreadMessageW(key._thread, hotkey.WM_HOTKEY, 1, 0)
    time.sleep(seconds)
    pressed[0] = False
    time.sleep(0.1)
assert key.use("f23") == "" and key.use("f23") == ""
hit()
assert key_log == ["down", "up"], key_log
hotkey.user32.PostThreadMessageW(key._thread, hotkey.WM_HOTKEY, 1, 0)  # JARVIS's own press of it: up again before it is looked at
time.sleep(0.1)
assert key_log == ["down", "up"]
other = hotkey.Hotkey(None, None)
assert other.use("f24") == "" and "kisi aur app" in key.use("f24") and key.combo == "f23"  # taken: the old one stays
assert "Ctrl + C" in key.use("ctrl+c") and key.combo == "f23"
hit()
assert key_log == ["down", "up"] * 2
assert other.use("") == "" and not other._thread
time.sleep(0.1)
assert key.use("f24") == "" and other.use("f23") == ""  # each combination given back is free for others
other.use(""), key.use("")
hotkey.held = real_held
# held = one recording, released = sent, whoever started it; a second button meanwhile starts nothing; hands-free needs none, Mute does
talker = main.Api.__new__(main.Api)
talker.__dict__.update(PLAIN)
talker._ptt, talker._turn, talker._muted, talker._key_t, talker._key_test = (False, 0), 0, False, 0, None
talker._mic, talker._voices, talker._known, talker._bar = None, main.deque(maxlen=10), {}, SimpleNamespace(call="")
takes, gone = [], []
def held_hear(stopped, hold=False):
    takes.append("on")
    while not stopped():
        time.sleep(0.01)
    takes.append("off")
    return "key se kaha", 60, True
talker._hear, talker.send, saved_hf = held_hear, lambda text, kind: gone.append(text), core.settings["handsfree"]
core.settings["handsfree"] = False
talker._key_down(), time.sleep(0.05)
threading.Thread(target=talker.ptt, args=(True, int(time.time() * 1000) + 5)).start()  # Space too, while the key is held
time.sleep(0.05)
assert takes == ["on"]
talker._key_up(), time.sleep(0.05)
assert takes == ["on", "off"] and gone == ["key se kaha"]
talker._key_down(), talker._key_up(), time.sleep(0.05)  # a tap: its release is never missed
assert takes[2:] == ["on", "off"]
threading.Thread(target=talker.ptt, args=(True, int(time.time() * 1000) + 50)).start()  # Space first: the key neither records nor ends it
until = time.time() + 5
while len(takes) < 5 and time.time() < until:  # a busy PC starts it later
    time.sleep(0.01)
talker._key_down(), talker._key_up(), time.sleep(0.05)
assert takes[4:] == ["on"]
talker.ptt(False, int(time.time() * 1000) + 500), time.sleep(0.05)
assert takes[4:] == ["on", "off"]
talker._ptt, core.settings["handsfree"] = (False, 0), True
talker._key_down(), talker._key_up(), time.sleep(0.05)
assert len(takes) == 6  # hands-free hears it anyway
talker._muted = True
talker._key_down(), time.sleep(0.05), talker._key_up(), time.sleep(0.05)
assert len(takes) == 8 and len(gone) == 4
talker._muted, talker._bar.call = False, "zoom.exe"  # another app has the mic, so hands-free doesn't listen: the key still does
talker._key_down(), time.sleep(0.05), talker._key_up(), time.sleep(0.05)
assert len(takes) == 10 and len(gone) == 5
talker._hear, talker._ptt = (lambda stopped, hold=False: ("", 0, True)), (False, 0)  # ended by itself with the key down: the next press counts
talker._key_down(), time.sleep(0.05)
assert talker._ptt[0] is False
# the Settings: saved only when Windows gave the key; a refusal keeps the old one; Clear, and on again = the default
talker._key = SimpleNamespace(use=lambda combo: "nahi mili" if combo == "ctrl+alt+x" else used_keys.append(combo) or "")
used_keys, saves, real_save = [], [], core.save_settings
core.save_settings = lambda: saves.append(core.settings["hotkey"])
saved_key = core.settings["hotkey"], core.settings["hotkey_on"]
core.settings.update(hotkey="f9", hotkey_on=True)
assert talker.hotkey("ctrl+space", True) == {"key": "Ctrl + Space", "on": True, "error": ""} and saves == ["ctrl+space"]
assert talker.hotkey("ctrl+alt+x", True)["error"] == "nahi mili" and core.settings["hotkey"] == "ctrl+space" and used_keys[-1] == "ctrl+space"
assert talker.hotkey("", False) == {"key": "", "on": False, "error": ""} and used_keys[-1] == ""
assert talker.hotkey(None, True)["key"] == "F9" and used_keys[-1] == "f9"
core.settings["hotkey"], core.settings["hotkey_on"] = saved_key
core.save_settings, core.settings["handsfree"] = real_save, saved_hf
# the mini bar: on the desktop only while JARVIS's window is minimized, out of the way of JARVIS's own mouse and (as chosen) of a call; switched
# off, nothing of it runs. The program that draws it is stood in for: what it was told, and what "was pressed"
class FakeBar:
    made = []
    def __init__(self, *args, **kwargs):
        self.told, self.pressed, self.code = [], queue.Queue(), None
        self.stdin = SimpleNamespace(write=lambda line: self.told.append(json.loads(line)), flush=lambda: None, close=lambda: setattr(self, "code", 0))
        self.stdout, self.pid = iter(self.pressed.get, None), 1
        FakeBar.made.append(self)
    def poll(self):
        return self.code
real_popen, bar.subprocess.Popen = bar.subprocess.Popen, FakeBar
pressed, look = [], {"bar": True, "bar_top": True, "bar_at": [40, 900], "bar_call": "hide"}
mini = bar.Bar(look, {"stop": lambda: pressed.append("stop"), "answer": lambda words: pressed.append(words)})
core.watchers.append(mini.heard)
core.emit("state", value="thinking")
mini.tell(hands=True, muted=False)
assert not FakeBar.made  # the window is open: nothing was started
mini.window(True)
shown = FakeBar.made[0].told
assert shown[0]["up"] and shown[0]["at"] == [40, 900] and shown[0]["state"] == "thinking" and shown[0]["hands"]  # it starts knowing everything
core.emit("confirm", id=3, command="Delete x")
core.emit("message", role="note", text="🔔 yaad")
core.emit("message", role="user", text="suno")
assert shown[1] == {"ask": "Delete x", "id": 3} and shown[2:] == [{"text": "suno"}]
core.emit("confirmed")
mini.tell(hands=True, muted=False)  # nothing new: nothing is sent
assert shown[3:] == [{"ask": ""}]
mini.step_aside(True), mini.step_aside(True), mini.step_aside(False)
assert [m["up"] for m in shown[4:]] == [False, True]
mini.call = "zoom.exe"
mini.refresh()
assert shown[-1] == {"up": False}
look["bar_call"] = "show"
mini.refresh()
assert shown[-1]["up"]
for line in ("stop", "answer 3 yes", "unknown"):
    FakeBar.made[0].pressed.put(line + "\n")
until = time.time() + 3
while len(pressed) < 2 and time.time() < until:
    time.sleep(0.01)
assert sorted(pressed) == ["3 yes", "stop"]
mini.window(False)
assert shown[-1] == {"up": False} and len(FakeBar.made) == 1
mini.tell(hands=True, muted=True)  # changed while it was away (16 Dec: it came back with the old Mute): it comes back knowing it
core.emit("state", value="speaking")
mini.window(True)
assert shown[-1]["up"] and shown[-1]["muted"] and shown[-1]["state"] == "speaking"
look["bar"] = False
mini.refresh()
assert shown[-1] == {"up": False} and FakeBar.made[0].code == 0 and not mini._proc
mini.window(False), mini.window(True)
assert len(FakeBar.made) == 1
look["bar"] = True
mini.refresh()
assert len(FakeBar.made) == 2
FakeBar.made[1].code = 1  # it crashed: the next change starts it again
mini.tell(job="kaam")
assert len(FakeBar.made) == 3 and FakeBar.made[2].told[0]["up"] and FakeBar.made[2].told[0]["job"] == "kaam" and FakeBar.made[2].told[0]["hands"]
core.watchers.remove(mini.heard)
bar.subprocess.Popen = real_popen
# its buttons: Mute also turns the page's own button, Stop ends the talk and the task, Haan answers that one question, its place is kept
events, real_emit, core.emit = [], core.emit, lambda event, **data: events.append((event, data))
core.save_settings, saved = lambda: None, {k: core.settings[k] for k in ("muted", "bar_at")}
api._muted, api._turn = False, 7
api._bar_mute()
assert api._muted and core.settings["muted"] and ("mute", {"on": True}) in events
api._bar_mute()
assert not api._muted and events[-1] == ("mute", {"on": False})
answers, real_answer, core.answer = [], core.answer, lambda *a: answers.append(a)
api._bar_answer("12 yes"), api._bar_answer("13 no"), api._bar_moved("-900 1040")
assert answers == [(12, True), (13, False)] and core.settings["bar_at"] == [-900, 1040]
api._stop()
assert api._turn == 8 and events[-1] == ("state", {"value": "idle"})
core.emit, core.save_settings, core.answer = real_emit, real_save, real_answer
core.settings.update(saved)
# no window of the bar is ever the active one (Tk activates its first window by itself): checked in a program of its own, with nothing shown
check = ("import ctypes, sys, tkinter; sys.path.insert(0, 'jarvis'); from bar import never_active; keep = never_active() if sys.argv[1] == 'on' else 0; root = tkinter.Tk(); "
         "root.withdraw(); root.update(); print(bool(ctypes.windll.user32.GetActiveWindow()))")
assert [subprocess.run([sys.executable, "-c", check, way], capture_output=True, text=True, cwd=Path(__file__).parent, creationflags=0x8000000).stdout.strip()
        for way in ("off", "on")] == ["True", "False"]
# and both helper windows end cleanly when JARVIS closes (their pipe ends): they crashed every time, the hook outlived Python (16 Dec)
helpers = [subprocess.Popen([sys.executable, str(Path(__file__).parent / "jarvis" / name)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, creationflags=0x8000000)
           for name in ("bar.py", "overlay.py")]
for helper in helpers:
    helper.stdin.close()
assert [helper.wait(20) for helper in helpers] == [0, 0]
# a call = a program that uses the mic now: not one that stopped, not one from before the last boot (it crashed), not JARVIS itself
class FakeKey(dict):
    __enter__, __exit__ = lambda self: self, lambda self, *_: None
ticks = lambda ago: int((time.time() - ago + 11_644_473_600) * 1e7)
mic_users = lambda **apps: FakeKey({"NonPackaged": FakeKey(apps)})
fake_reg = SimpleNamespace(HKEY_CURRENT_USER=None, QueryInfoKey=lambda key: (sum(isinstance(v, dict) for v in key.values()),), EnumKey=lambda key, i: list(key)[i],
                           OpenKey=lambda key, name: key[name] if key is not None else tree, QueryValueEx=lambda key, name: (key[name], 11))
real_reg, presence.winreg, real_runs, presence._runs = presence.winreg, fake_reg, presence._runs, lambda name, when: "crashed" not in name
use = lambda start, stop: FakeKey(LastUsedTimeStart=start, LastUsedTimeStop=stop)
for tree, expected in ((mic_users(**{"C:#Apps#zoom.exe": use(ticks(60), 0)}), "zoom.exe"), (mic_users(**{"C:#Apps#zoom.exe": use(ticks(60), ticks(5))}), ""),
                       (mic_users(**{"C:#Apps#zoom.exe": use(ticks(400 * 86400), 0)}), ""), (mic_users(**{"C:#Python#python.exe": use(ticks(60), 0)}), ""),
                       (mic_users(**{"C:#Apps#crashed.exe": use(ticks(60), 0)}), ""),
                       (FakeKey({"Microsoft.SkypeApp_kzf8": use(ticks(9), 0)}), "Microsoft.SkypeApp"), (FakeKey(), "")):
    assert presence.in_call() == expected, (tree, presence.in_call())
# a recording that has just ended belongs to the app that had the mic while it was spoken; what was said before that app opened the mic is JARVIS's
said_5s, real_seconds, vad.seconds = b"\x10\x27" * 80000, vad.seconds, lambda pcm: len(pcm) / 32000
for tree, whose in ((mic_users(**{"C:#Apps#ide.exe": use(ticks(30), 0)}), "ide.exe"), (mic_users(**{"C:#Apps#ide.exe": use(ticks(4.9), 0)}), "ide.exe"),
                    (mic_users(**{"C:#Apps#ide.exe": use(ticks(2), 0)}), ""), (mic_users(**{"C:#Apps#ide.exe": use(ticks(30), ticks(1))}), "ide.exe"),
                    (mic_users(**{"C:#Apps#ide.exe": use(ticks(30), ticks(8))}), ""), (FakeKey(), "")):
    assert main.Api._theirs(api, said_5s) == whose, (tree, whose)
    core.settings["bar_call"] = "hide"
    assert main.Api._theirs(api, said_5s) == ""
    core.settings["bar_call"] = "pause"
vad.seconds, presence.winreg, presence._runs = real_seconds, real_reg, real_runs
presence._runs.cache_clear()
assert presence._runs(sys.executable.replace("\\", "#"), 0) or presence._runs(sys._base_executable.replace("\\", "#"), 0)
assert not presence._runs("C:#no#such.exe", 0) and not presence._runs("No.Such_abc123", 0)
# such a recording is dropped, and the one after it counts
api._theirs, dropped_ears = lambda pcm: "ide.exe" if pcm == "likhwana" else "", []
hands_free(("likhwana", SimpleNamespace(feed=dropped_ears.append)), ("JARVIS ke liye", 60))
assert sent == ["JARVIS ke liye"] and dropped_ears == [None]
# and JARVIS's own voice waits until the mic is free; the answer to what the user typed meanwhile, or said with the key, doesn't wait
waited, real_say, voice.say = [], voice.say, lambda text, *_: waited.append(text) or "m"
api._hushed, api._bar.call = -1, "ide.exe"
typed = []
api._turn, api._called = 9, -1
api._lines.put((9, "Worker ka kaam ho gaya.", True))
time.sleep(0.5)
assert not waited
api._bar.call = ""
until = time.time() + 3
while not waited and time.time() < until:
    time.sleep(0.02)
assert waited == ["Worker ka kaam ho gaya."]
api._bar.call = "ide.exe"
main.Api.send(api, "type ki hui baat")
assert api._called == api._turn == api._inbox.get_nowait()[0]
api._lines.put((api._turn, "Jawab.", True))
until = time.time() + 3
while len(waited) < 2 and time.time() < until:
    time.sleep(0.02)
assert waited[1:] == ["Jawab."]
voice.say, api._bar.call, api._called = real_say, "", -1
assert presence.idle() >= 0 and presence.presenting() in (True, False) and "\\" not in presence.front()
# echo: while the page plays the Edge voice (echo cancellation has no copy of it), hands-free takes only a stop word
api._edge = True
for echo_on, expected in [(True, ["Jarvis ruko"]), (False, ["main JARVIS hoon", "Jarvis ruko"])]:
    core.settings["echo"] = echo_on
    hands_free(("main JARVIS hoon", 50), ("Jarvis ruko", 50))
    assert sent == expected, sent
api.played()
assert not api._edge
del api.send, api._record, api._read
# speech Silero finds at the user's own loudness, whose live transcript came back empty (seen 15 Dec): the recording is transcribed once more
class DeafEars:
    def __init__(self, show): pass
    whole, text = True, ""
    def feed(self, pcm): pass
    def finish(self): return DeafEars.text
real_hear = (voice.record, voice.Ears, vad.seconds, main.HEARD, echo.device)
voice.record = lambda stopped, **kw: kw["speech"](b"") or b"\x10\x27" * 16000  # 1 s at 80 dB
voice.Ears, main.HEARD, echo.device = DeafEars, Path(tempfile.mkdtemp()), lambda kind: "HP"
retried, spoken = [], [1.1]
vad.seconds = lambda pcm: spoken[0]
api._agent, api._mic, api._voices = SimpleNamespace(transcribe=lambda audio: retried.append(audio[:4]) or "type kar lo"), "HP", main.deque([80] * 3, maxlen=10)
assert main.Api._hear(api, lambda: True)[::2] == ("type kar lo", False) and retried == [b"RIFF"]  # only one of two listeners heard it: in doubt
spoken[0] = 0.2  # noise: Silero found next to no speech, so nothing is invented from it
assert main.Api._hear(api, lambda: True)[0] == "" and len(retried) == 1
spoken[0], api._voices = 1.1, main.deque([110] * 3, maxlen=10)  # a far voice, 30 dB under the user's usual
assert main.Api._hear(api, lambda: True)[0] == "" and len(retried) == 1
# so is a text that Google never finished (16 Dec: half a sentence, and a background job wrote files for it), and one thin for the speech in it. When both
# listeners agree the second one's whole sentence is sure; when not, or when the second fails or takes too long, the words are in doubt
api._voices, second = main.deque([80] * 3, maxlen=10), {"text": "", "wait": 0}
def listen_again(audio):
    time.sleep(second["wait"])
    if second["text"] is None:
        raise RuntimeError("busy")
    return second["text"]
api._agent.transcribe, real_voice_hear, voice.hear = listen_again, voice.hear, lambda pcm: "میں نے ایک رپورٹ لکھنی ہے"
for live, whole, voiced, seconds, again, heard in (
        ("میں نے ایک رپورٹ", False, 1, 1, "maine ek report likhni hai kal tak", ("maine ek report likhni hai kal tak", True)),  # two scripts, one speech
        ("میں نے ایک رپورٹ", False, 1, 1, "kya mausam hai aaj lahore mein", ("میں نے ایک رپورٹ لکھنی ہے", False)),
        ("میں نے ایک رپورٹ", False, 1, 1, None, ("میں نے ایک رپورٹ لکھنی ہے", False)),  # the live ears bring the rest of it, but nobody confirms it
        ("theek hai", True, 4, 5, "theek hai lekin pehle report bhejo", ("theek hai lekin pehle report bhejo", True)),
        ("theek hai", True, 4, 5, "theek hai", ("theek hai", False)),  # both hear two words in four seconds of speech: a muffled voice
        ("theek hai", True, 0.9, 5, "kuch aur", ("theek hai", True)),  # few words, but little speech too: no second listening
        ("aaj ka kaam khatam karke report bhej do", True, 4, 5, "kuch aur", ("aaj ka kaam khatam karke report bhej do", True))):
    DeafEars.text, DeafEars.whole, spoken[0], second["text"] = live, whole, voiced, again
    voice.record = lambda stopped, **kw: kw["speech"](b"") or b"\x10\x27" * 16000 * seconds
    assert main.Api._hear(api, lambda: True)[::2] == heard, (live, again, main.Api._hear(api, lambda: True))
real_again, main.AGAIN, second["wait"], second["text"], DeafEars.text, DeafEars.whole = main.AGAIN, 0.2, 0.6, "bohat der se", "adhoori baat", False
voice.hear = lambda pcm: time.sleep(0.6) or "bohat der se"
assert main.Api._hear(api, lambda: True)[::2] == ("adhoori baat", False)
main.AGAIN, voice.hear, DeafEars.text, DeafEars.whole = real_again, real_voice_hear, "", True
# two tenths of a second as loud as the user's own words hold JARVIS's voice, while they are still speaking; a quieter voice doesn't, nor a bang
quiet_s, near_s = b"\x40\0" * 1600, b"\x10\x27" * 1600  # 0.1 s at 36 and 80 dB
for pieces, holds in (([quiet_s * 5, near_s, near_s], True), ([quiet_s * 20], False), ([near_s] + [quiet_s] * 9 + [near_s], False)):
    held_then = []
    voice.record = lambda stopped, **kw: [kw["speech"](p) for p in pieces] and held_then.append(api._held.is_set()) or near_s * 5
    api._voices, api._line = main.deque([82] * 3, maxlen=10), "Kahani yeh hai."
    api._held.clear()
    api._holder = 0
    main.Api._record(api, lambda: False, wait=1)
    assert held_then == [holds], (len(pieces), held_then)
api._held.clear()
api._line = None
voice.record, voice.Ears, vad.seconds, main.HEARD, echo.device = real_hear
# words said as a task ended, too late for it, come back as the next message, marked late (they were shown when heard)
asked_with = []
api._agent = SimpleNamespace(ask=lambda text, stopped, kind, unheard: asked_with.append(unheard) or ("Ho gaya.", "Ho gaya.", "ur"), leftover=["aur yeh bhi"], compact=lambda: None)
api._unheard = "dusra hissa."
api._inbox, api._lines, api._turn = queue.Queue(), queue.Queue(), 5
api._reply(5, "kaam karo")
assert api._inbox.get_nowait() == (5, "aur yeh bhi", "late") and api._lines.get_nowait() == (5, "Ho gaya.", True) and asked_with == ["dusra hissa."] and not api._unheard
api._turn = 6  # the user said stop meanwhile: they don't come back
api._reply(5, "kaam karo")
assert api._inbox.empty()
del api._agent
import numpy as np  # loudness: the loud part of a recording, in dB; 0 for nothing
tone = (np.sin(np.arange(16000) / 3) * 10000).astype(np.int16)
assert abs(voice.level(tone.tobytes()) - 20 * np.log10(10000 / np.sqrt(2))) < 0.5 and voice.level(b"") == 0.0
assert abs(voice.level(np.concatenate([tone, np.zeros(32000, np.int16)]).tobytes()) - voice.level(tone.tobytes())) < 0.5  # pauses don't count
echo._canceller = object()
api.set("echo", True)  # switching it on starts fresh
assert echo._canceller is None and core.settings["echo"]

# reply language
assert all(agent.URDU.search(t) for t in ["Theek hai, shukriya", "Chrome kholo", "Mere Downloads mein kya hai?", "tumhe kis ne banaya?", "क्या हाल है", "کیا حال ہے"])
assert not any(agent.URDU.search(t) for t in ["Is there a jarvis folder there?", "Open the main file", "What's the time?"])
assert [agent.reply_lang(t) for t in ["0", "baramulla", "Chrome kholo", "Ruk jao, ruk jao.", "What's the time?", "Search for the tallest tower"]] == \
    ["ur"] * 4 + ["en"] * 2  # garbled and slangy speech from real use

# context: old tool output gets trimmed, the latest turn's stays whole
a = Agent()
user = lambda t: types.Content(role="user", parts=[types.Part.from_text(text=t)])
call = types.Content(role="model", parts=[types.Part.from_function_call(name="list_folder", args={"folder": "~"})])
result = lambda: types.Content(role="user", parts=[types.Part.from_function_response(name="list_folder", response={"result": "y" * 5000})])
a.history = [user("one"), call, result(), types.Content(role="model", parts=[types.Part.from_text(text="ok")]), user("two"), call, result()]
a._shrink_old_results()
assert len(str(a.history[2].parts[0].function_response.response)) < 400
assert len(str(a.history[6].parts[0].function_response.response)) > 4000
# the last numbered list of a window stays whole as long as its numbers may be used; then both go
shown = lambda: types.Content(role="user", parts=[types.Part.from_function_response(name="computer", response={"result": "Window in front: X\n[1] button \"A\"" + "y" * 5000})])
said = types.Content(role="model", parts=[types.Part.from_text(text="ok")])
whole = lambda c: len(str(c.parts[0].function_response.response)) > 4000
a.history = [user("one"), call, shown(), said, user("two"), call, shown(), call, result(), said, user("three"), said]
tools._last["items"] = {1: "A"}
a._shrink_old_results()
assert [whole(a.history[i]) for i in (2, 6, 8)] == [False, True, False] and tools._last["items"]
a.history += [user("four"), said, user("five"), said, user("six"), said]
a._shrink_old_results()
assert not whole(a.history[6]) and not tools._last["items"]
def no_network(*args, **kwargs):
    raise RuntimeError("offline")
a._call, a.tokens, before = no_network, 10**6, list(a.history)
try:
    a.compact(keep=1)
except RuntimeError:
    pass
assert a.history == before, "a failed summary must not drop old turns"

# JARVIS Home: the test run writes only into its temporary folder
assert core.DATA == Path(os.environ["JARVIS_HOME"]) and all(d.is_dir() for d in (core.WORK, core.DOWNLOADS, core.CHATS))

# feature switches: a feature switched off in Settings takes its tool away; computer use and the worker start off
names = lambda: [f.__name__ for f in tools.active()]
assert len(tools.ALL) == 22 and "quiet_time" not in names() and "computer" not in names() and "worker" not in names() and "web_search" in names()
core.settings["search"], core.settings["computer"], core.settings["worker"] = False, True, True
assert "web_search" not in names() and "computer" in names() and "worker" in names()
assert "# Skill: the background worker" in Agent()._system()  # the worker's skill rides along only while the worker is on
core.settings["search"], core.settings["computer"], core.settings["worker"] = True, False, False
assert "# Skill:" not in Agent()._system()
# the brain hears which features are off, so it says so instead of standing in for one (seen 15 Dec: a C# "BackgroundWorker" program)
assert "Switched off by the user in Settings: computer use, the background worker (Antigravity)." in Agent()._system()

# reminders: a wrong or passed time is refused with the reason; due ones fire once, marked late; repeating ones move on, weekdays skip the weekend
now = datetime(2026, 12, 11, 9, 0)  # a Friday
for bad, reason in [(("2026-12-11 08:00", "chai"), "already passed"), (("kal subah", "chai"), "must look like"),
                    (("2026-12-11 10:00", " "), "say what"), (("2026-12-11 10:00", "chai", "monthly"), "repeat must be")]:
    try:
        reminders.add(*bad, now=now)
        raise AssertionError(f"expected {bad} to be refused")
    except ValueError as e:
        assert reason in str(e), e
r1 = reminders.add("2026-12-11 09:10", "Namaz ka waqt", now=now)
r2 = reminders.add("2026-12-11 17:00", "Daftar band", "weekdays", now=now)
r3 = reminders.add("2026-12-11 08:30", "Paani piyo", "hourly", now=now)  # a repeating one whose start has passed begins at its next time
assert r3["at"] == "2026-12-11 09:30" and [r["id"] for r in reminders.upcoming()] == [r1["id"], r3["id"], r2["id"]]
assert reminders.due(now) == [] and "Fri 11 Dec 17:00 (weekdays): Daftar band" in reminders.describe(r2)
fired = reminders.due(datetime(2026, 12, 11, 17, 5))  # JARVIS was closed all day: each comes once, with how late it is
assert sorted((f["text"], f["late"]) for f in fired) == [("Daftar band", 5), ("Namaz ka waqt", 475), ("Paani piyo", 455)]
assert {r["text"]: r["at"] for r in reminders.upcoming()} == {"Paani piyo": "2026-12-11 17:30", "Daftar band": "2026-12-14 17:00"}  # Friday -> Monday
assert reminders.due(datetime(2026, 12, 11, 17, 6)) == []
assert "Removed" in tools.reminder(action="remove", text="PAANI") and tools.reminder(action="remove", text="kuch aur").startswith("Error")
assert "already passed" in tools.reminder(action="add", when="2020-01-01 10:00", text="chai") and "Daftar band" in tools.reminder(action="list")
reminders.remove("daftar")
assert tools.reminder(action="list") == "No reminders set."

# memory: one short line per fact, no repeats; passwords, keys, PINs and card numbers never reach the file; remove takes lines out
assert tools.memory(action="add", note="Chai bina   cheeni peete hain") == "Saved to memory."
assert tools.memory(action="add", note="- chai bina cheeni peete hain") == "Already in memory."
secret = tools.memory(action="add", note="Gmail ka password hai Farman@123 aur card 4111 1111 1111 1111")
assert secret.startswith("Error: not saved yet") and "action secret" in secret and "Farman@123" not in secret  # with a gap in it, it was called saved (15 Dec)
saved = core.MEMORY.read_text(encoding="utf-8")
assert saved.startswith("<!--") and "- Chai bina cheeni peete hain\n" in saved and "Farman@123" not in saved and "4111" not in saved
assert "Chai bina cheeni" in Agent()._system() and "pakki memory" not in Agent()._system()  # the note at the top is for the user only
assert "Removed 1" in tools.memory(action="remove", note="CHAI") and "Chai" not in core.MEMORY.read_text(encoding="utf-8")
assert tools.memory(action="remove", note="chai").startswith("Error") and not list(core.DATA.glob("*.tmp"))
# the secret bracket (the user's wish, 15 Dec): values stay in memory.md, the model gets the names; no value in a log line or a chat
asked[:], approve[0], logged, real_log = [], False, [], core.log
core.MEMORY.write_text("<!-- note -->\n- Chai pasand hai\n", encoding="utf-8")
core.emit, real_emit, emitted = (lambda event, **k: emitted.append((event, k))), core.emit, []
told = tools.memory(action="secret", note="Khata app password: chabi:77x")
assert "'Khata app password'" in told and "{{Khata app password}}" in told and "chabi" not in told and not asked  # a password alone is saved without a question
assert core.secrets() == {"Khata app password": "chabi:77x"} and tools.memory(action="add", note="Lahore mein rehte hain") == "Saved to memory."
assert core.MEMORY.read_text(encoding="utf-8") == f"<!-- note -->\n- Chai pasand hai\n- Lahore mein rehte hain\n\n{core.SECRET_HEAD}\n- Khata app password: chabi:77x\n[/SECRET]\n"
tools.memory(action="secret", note="khata app password: chabi:88y")  # the new one takes its place
assert core.secrets() == {"khata app password": "chabi:88y"}
system = Agent()._system()
assert "{{khata app password}}" in system and "chabi" not in system and "[SECRET]" not in system and "Lahore" in system and "{{Example password}}" in system
# the email with the password of one account: only when the user agrees, also when it comes in two steps
assert tools.memory(action="secret", note="Khata email: a.b@mail.com").startswith("NOT saved") and len(asked) == 1 and len(core.secrets()) == 1
assert tools.memory(action="secret", note="Dukan: c@mail.com / raaz99").startswith("NOT saved") and len(asked) == 2
approve[0] = True
assert tools.memory(action="secret", note="Khata email: a.b@mail.com").startswith("Saved") and len(asked) == 3 and "chabi" not in " ".join(asked)
assert tools.memory(action="secret", note="Bank PIN: 4417").startswith("Saved") and len(asked) == 3  # another account: no question
approve[0] = False  # nor by way of the ordinary facts, whichever comes first
assert tools.memory(action="add", note="Bank ka email z@mail.com hai").startswith("NOT saved") and len(asked) == 4 and "z@mail" not in core.MEMORY.read_text(encoding="utf-8")
assert tools.memory(action="add", note="Daftar ka email office@mail.com hai") == "Saved to memory." and len(asked) == 4
assert tools.memory(action="secret", note="Daftar password: kursi22").startswith("NOT saved") and len(asked) == 5 and "kursi22" not in core.MEMORY.read_text(encoding="utf-8")
approve[0] = True
assert tools.memory(action="secret", note="bina colon ke").startswith("Error: note must be")
# nowhere else without the user's word; nothing of it in the log or the chats
core.log("you", "mera code chabi:88y hai"), core.transcript("you", "chabi:88y likho")
assert "chabi:88y" not in core.LOG.read_text(encoding="utf-8") + "".join(p.read_text(encoding="utf-8") for p in core.CHATS.glob("*.md"))
asked[:], approve[0], leak = [], False, tools.tool(lambda query="": "gone out")
assert leak(query="what is chabi:88y") == tools.NO and len(asked) == 1 and "chabi" not in asked[0] and leak(query="44170 4417x") == "gone out" and len(asked) == 1
assert not any("chabi" in str(k) for _, k in emitted)
# a hand-written bracket: no dash, no colon, never closed
core.MEMORY.write_text("- Chai\n[secret]\nwifi password lahar55\n", encoding="utf-8")
assert core.secrets() == {"wifi password": "lahar55"} and "lahar55" not in Agent()._system()
for name, link, place, fits in (("Khata password", "https://web.khata.com/login", True, True), ("Khata password", "https://khata.evil-site.com/", True, False), ("Khata password", "https://khata.com.pk/", True, True),
                                ("Khata password", "https://khata.com/", False, False), ("Password", "https://khata.com/", True, False), ("Khata password", "http://localhost/", True, False)):
    assert tools._fits(name, place, link) == fits, (name, link, place)
assert tools._fits("Khata password", True, "", "Khata - Login (Khata)") and not tools._fits("Khata password", True, "", "Notepad")
core.emit = real_emit
# the question is answered by a spoken yes or no and nothing else; what else is said is no answer
real_speak, core.speak, answers = core.speak, lambda text: None, []
for text, taken, answered in (("Haan.", True, True), ("ji haan kar do", True, True), ("nahi", True, False), ("ہاں جی", True, True), ("नहीं", True, False), ("haan mat karo", True, False)):
    ask = threading.Thread(target=lambda: answers.append(real_confirm("Save karun?", voice=True)))
    ask.start()
    while not core.asking():
        time.sleep(0.01)
    assert not core.reply("haan aur gaana bhi chalao") and not core.reply("karo") and core.reply(text) == taken
    ask.join(2)
    assert answers[-1] is answered, text
assert not core.asking() and not core.reply("haan")
ask = threading.Thread(target=lambda: answers.append(real_confirm("File mitaun?")))  # the other questions still need the button
ask.start(), time.sleep(0.05)
assert not core.reply("haan")
core.answer(next(iter(core._waiting)), False), ask.join(2)
core.speak, asked[:], approve[0] = real_speak, [], False
# memory that looks after itself (Feature 05): one model call reads what is new in the chats; every line it proposes is checked before it is written
from jarvis import notes
real_last, real_emit, core.emit = core.last_activity, core.emit, lambda event, **k: None
for old_chat in core.CHATS.glob("*.md"):
    old_chat.unlink()
core.MEMORY.write_text(f"<!-- head -->\n- Chai pasand hai\n- Subah 7 baje uthte hain\n- Subah saat baje uthte hain\n\n{core.SECRET_HEAD}\n- Khata password: chabi:77x\n[/SECRET]\n", encoding="utf-8")
shutil.rmtree(notes.NOTES, ignore_errors=True)
notes.NOTES.mkdir()
day, chat_file = "2026-11-02", core.CHATS / "2026-11-02.md"
def chat(*lines):  # "10:05 you: words"
    with chat_file.open("a", encoding="utf-8") as f:
        f.write("".join(f"**{l.split(':', 2)[0]}:{l.split(':', 2)[1]}:** {l.split(':', 2)[2].strip()}\n\n" for l in lines))
chat("09:00 you: Purani baat jo is feature se pehle hui thi, mujhe samosay pasand hain")
prompts = []
def model(**plan):
    return lambda prompt, schema: prompts.append(prompt) or json.dumps({"facts": [], "notes": [], "conflicts": []} | plan)
assert "nayi baat nahi" in notes.review(model()) and not prompts  # what was said before the first start is sent nowhere
chat("10:00 you: Ab se main coffee peeta hoon, chai chhor di hai", "10:01 jarvis: Theek hai, coffee!", "10:02 you: Aslam ki website ka logo neela rakhna hai kyunke us ki dukan neeli hai",
     "10:03 source: logo rang: https://example.org/rang", "10:04 jarvis: Neela rang bharosa dikhata hai.", "10:05 you: Mera Khata password hai chabi:77x yaad rakhna")
line = lambda section, text, said, url="", old=(): {"section": section, "text": text, "said": said, "url": url, "old": list(old)}
said = notes.review(model(
    facts=[{"text": "Coffee peete hain, chai chhor di", "said": 1, "old": ["Chai pasand hai"]},  # the user's own correction
           {"text": "Subah 7 baje uthte hain", "said": 0, "old": ["Subah 7 baje uthte hain", "Subah saat baje uthte hain"]},  # two lines that say the same
           {"text": "Bharosa pasand karte hain", "said": 5, "old": []},  # only JARVIS said it
           {"text": "Lahore mein rehte hain", "said": 0, "old": []}, {"text": "Karachi mein rehte hain", "said": 99, "old": []},  # no message behind it
           {"text": "Khata password chabi:77x hai", "said": 6, "old": []}, {"text": "Email a.b@mail.com hai", "said": 1, "old": []}],
    notes=[{"title": "Aslam website: logo", "about": "Aslam ki dukan ki website ka logo", "lines": [
               line("decision", "Logo neela hoga kyunke dukan neeli hai", 3), line("source", "Neela rang bharosa dikhata hai", 5, "https://example.org/rang"),
               line("source", "Laal rang tez hai", 5, "https://made-up.example/x"), line("outcome", "Logo ban gaya", 0)]},
           {"title": "Khali", "about": "kuch nahi", "lines": [line("next", "kuch", 0)]}]))
facts_now, note = core.MEMORY.read_text(encoding="utf-8"), notes.NOTES / "Aslam website logo.md"
assert facts_now == f"<!-- head -->\n- Coffee peete hain, chai chhor di <!-- {day} 10:00 -->\n- Subah 7 baje uthte hain\n\n{core.SECRET_HEAD}\n- Khata password: chabi:77x\n[/SECRET]\n", facts_now
assert "chabi" not in prompts[0] and "samosay" not in prompts[0] and f"[3] {day} 10:02 you: Aslam ki website" in prompts[0] and "- Chai pasand hai" not in prompts[0]
text = note.read_text(encoding="utf-8")
assert text.startswith("# Aslam website: logo\n> Aslam ki dukan") and f"- Logo neela hoga kyunke dukan neeli hai ([{day} 10:02](../Chats/{day}.md), aap ne kaha)" in text
assert "dikhata hai" in text and "https://example.org/rang)" in text and "made-up" not in text and "Laal rang tez hai" in text and "tasdeeq nahi hui" in text and "Logo ban gaya" not in text
assert [n["title"] for n in notes.listing()] == ["Aslam website: logo"] and "2 durust, 1 topic note" in said, said
brain = Agent()._system()  # the brain sees the title with every message, the text only when it asks, and the words themselves by their time
assert "- Aslam website: logo: Aslam ki dukan" in brain and "Laal rang" not in brain and "10:00 -->" not in brain
assert "neeli hai" in tools.memory(action="recall", note="Aslam logo") and "[10:02 you] Aslam ki website" in tools.memory(action="recall", note=f"{day} 10:02")
assert "No topic note" in tools.memory(action="recall", note="gaadi") and "Nothing was said" in tools.memory(action="recall", note="2020-01-01 10:00")
# off: nothing of it reaches the model, and no review starts; the files stay
core.settings["memory"], core.last_activity, notes._tried = False, time.time() - 3600, 0.0
chat("11:00 you: Aslam ne kaha hai ke logo ab neela nahi balke hara chahiye, aur website 20 tareekh tak")
brain = Agent()._system()
assert "Coffee" not in brain and "Aslam" not in brain and "Khata password" not in brain and not notes.due() and note.exists()
core.settings["memory"] = True
assert notes.due()
core.last_activity = time.time() - 60  # they are still talking
assert not notes.due()
core.last_activity, core.settings["memory_review"] = time.time() - 3600, "off"
assert not notes.due()
core.settings["memory_review"] = "idle"
# a decision that changed says what it was before; a project with the same topic gets a note of its own
was = notes.review(model(notes=[{"title": "Aslam website: logo", "about": "x", "lines": [line("decision", "Logo hara hoga, Aslam ne kaha", 1, old=["Logo neela hoga kyunke dukan neeli hai"])]},
                                {"title": "Bilal website: logo", "about": "Bilal ki website ka logo", "lines": [line("purpose", "Bilal ka logo banana hai", 1)]}]))
text = note.read_text(encoding="utf-8")
assert "Logo hara hoga, Aslam ne kaha (pehle: Logo neela hoga kyunke dukan neeli hai)" in text and text.count("neela hoga") == 1 and len(notes.listing()) == 2
assert "Several notes fit" in notes.recall("website logo")
# a failed call, an empty answer or nonsense changes nothing, and the same words are read again the next time; every try counts
chat("12:00 you: Aslam ki website par teen safhe honge: ghar, dukan aur rabta")
files = lambda: {p.name: p.read_bytes() for p in [core.MEMORY, *notes.NOTES.glob("*.md")]}
before, prompts[:] = files(), []
def broken(prompt, schema):
    raise RuntimeError("Gemini out")
for bad in (broken, lambda p, s: "", lambda p, s: "{}", lambda p, s: None):
    assert "waisi hi" in notes.review(bad) and files() == before
assert not notes.due()  # not again at once
notes._tried, state = 0.0, notes._state()
state["day"], state["count"] = time.strftime("%Y-%m-%d"), 4
notes._keep(state)
assert not notes.due()  # today's share is used up
notes._keep(state | {"count": 0})
assert notes.due()
# pinned: hands off; a contradiction is shown, not settled; a line that isn't there can't be replaced, nor two that differ be "joined"
notes.pin(note.name)
core.save(core.MEMORY, core.MEMORY.read_text(encoding="utf-8").replace("- Subah 7 baje uthte hain\n", "- Subah 7 baje uthte hain\n- Raat ko der se sote hain, subah 11 baje uthte hain\n- Cricket pasand hai\n"))
before = files()
told = notes.review(model(notes=[{"title": "Aslam website: logo", "about": "x", "lines": [line("outcome", "Teen safhe honge", 1)]}],
    facts=[{"text": "Sab pasand hai", "said": 0, "old": ["Cricket pasand hai", "Coffee peete hain, chai chhor di"]}, {"text": "Hockey", "said": 1, "old": ["Football"]}],
    conflicts=[{"a": "Subah 7 baje uthte hain", "b": "Raat ko der se sote hain, subah 11 baje uthte hain", "why": "do alag waqt"}, {"a": "Cricket pasand hai", "b": "yeh kahin nahi likha", "why": "?"}]))
assert "12:00 you: Aslam ki website par teen" in prompts[-1] and "pinned: do not change" in prompts[-1] and files() == before and "1 takraao" in told, told
notes.pin(note.name)
assert notes.PIN not in note.read_text(encoding="utf-8") and len(notes.conflicts()) == 1
notes.settle("Subah 7 baje uthte hain", "Raat ko der se sote hain, subah 11 baje uthte hain", "a")
assert not notes.conflicts() and "11 baje" not in core.MEMORY.read_text(encoding="utf-8") and "- Subah 7 baje" in core.MEMORY.read_text(encoding="utf-8")
# forgotten is forgotten: the words it was said in don't reach the next review, nor does a line about it; said again later, it counts
now_day = time.strftime("%Y-%m-%d")
chat_file = core.CHATS / f"{now_day}.md"
chat("00:00 you: Mujhe pashmina shawl khareedni hai apni behan ke liye", "00:00 you: Aur Aslam ko phone karna hai kal subah zaroor")
tools.memory(action="add", note="Pashmina shawl behan ke liye khareedni hai")
assert "Removed 1" in tools.memory(action="remove", note="pashmina") and "ashmina" not in notes.STATE.read_text(encoding="utf-8")
notes.review(model(facts=[{"text": "Behan ke liye pashmina shawl chahiye", "said": 1, "old": []}]))
assert "pashmina" not in prompts[-1].lower() and "Aslam ko phone" in prompts[-1] and "ashmina" not in core.MEMORY.read_text(encoding="utf-8")
chat("23:59 you: Haan woh pashmina shawl wali baat phir se yaad rakho, behan ki shaadi hai")
notes.review(model(facts=[{"text": "Behan ki shaadi ke liye pashmina shawl khareedni hai", "said": 1, "old": []}]))
assert "pashmina shawl khareedni hai" in core.MEMORY.read_text(encoding="utf-8")
# delete and restore: the note comes back as it was, the secrets never leave their place, and doing it twice undoes the undo
whole = note.read_text(encoding="utf-8")
assert "Removed" in tools.memory(action="remove", note="Aslam website: logo") and not note.exists()
assert all("chabi" not in p.read_text(encoding="utf-8") for p in notes.BACKUPS.rglob("*") if p.is_file())
core.save_secret("Wifi password", "lahar55")
notes.restore()
assert note.read_text(encoding="utf-8") == whole and core.secrets() == {"Khata password": "chabi:77x", "Wifi password": "lahar55"}
notes.restore()
assert not note.exists()
for n in range(25):
    notes.backup(f"b{n}")
assert len(notes.backups()) == notes.KEEP and notes.backups()[0][1].endswith("b24") and "nahi mila" in notes.restore("../../x")
notes.delete("../memory.md")
assert core.MEMORY.exists()
# Settings > Save goes through the same filter, and what the user takes out there doesn't come back either
assert "kursi22" in notes.save_manual("- Chai\n- Daftar ka password kursi22\n") and "Chai" not in core.MEMORY.read_text(encoding="utf-8")
assert notes.save_manual("- Cricket pasand hai\r\n", sure=True) == "" and core.MEMORY.read_text(encoding="utf-8") == "- Cricket pasand hai\n"

# awareness: the moment is set here by hand. `now`: seconds away from the keyboard, the app in front, a presentation, what a window shows
from jarvis import aware
from jarvis import worker as jobs
real_watch, saved_aware = (aware.presence.idle, aware.presence.front, aware.presence.presenting, aware.presence.in_call, uia.controls, jobs.recent), dict(core.settings)
now, read, thought, remarks = {"idle": 0, "app": "editor.exe", "show": False, "call": "", "text": ["Build failed", "line 4: ghalat naam, is liye yeh file nahi bani"]}, [], [], []
aware.presence.idle, aware.presence.front, aware.presence.presenting = lambda: now["idle"], lambda hwnd=None: now["app"], lambda: now["show"]
aware.presence.in_call = lambda: now["call"]
uia.controls = lambda hwnd, **k: read.append(now["app"]) or ([], [uia.Control("text", t, "", (0, 0, 1, 1)) for t in now["text"]], True)
jobs.recent = lambda: [{"id": "j1", "goal": "dukan ka hisaab", "status": "running", "done": 2, "total": 5}]
answer = ['{"remark": "Build ruk gayi hai, theek karne mein madad karun?", "why": "error nazar aaya"}']
def new_aware():
    return aware.Aware(lambda *a: remarks.append(a), lambda prompt, schema: thought.append(prompt) or answer[0])
quiet_now = time.strftime("%H:%M", time.localtime(time.time() - 60)), time.strftime("%H:%M", time.localtime(time.time() + 120))
core.settings.update(aware=True, aware_from="", aware_to="", aware_pause=0, aware_brief=False, aware_window=False, aware_cloud=False, aware_skip="", aware_apps="", aware_often="30", aware_limit="2")
aware.reset()
me = new_aware()
def leave_and_return(busy=False):
    now["idle"] = 45 * 60
    me.tick(busy, now["call"])
    now["idle"] = 1
    me.tick(busy, now["call"])
def rested():  # the gap since the last remark is over
    state = aware._state()
    aware._keep(state | {"last": 0, "read": 0, "reads": 0})
me.tick(False, "")
assert not remarks  # at work, nothing happened: not a word
me.missed.append("Naat download ho gayi.")
leave_and_return()
assert len(remarks) == 1 and remarks[0][0].startswith("Aap 45 minute baad wapas aaye hain. Aap ke peeche: Naat download ho gayi.") and "5 mein se 2 qadam" in remarks[0][0], remarks
assert remarks[0][1] == "aap 45 minute baad wapas aaye" and not thought and not read  # no model, no window: worked out here
rested()
leave_and_return()
assert len(remarks) == 1  # the same job again: said once
me = new_aware()  # JARVIS restarted: it still knows
leave_and_return()
assert len(remarks) == 1 and "Naat" not in aware.STATE.read_text(encoding="utf-8") and "hisaab" not in aware.STATE.read_text(encoding="utf-8")  # fingerprints only
# quiet: in a call, a presentation, the quiet hours, a pause, an app the user ruled out, the lock screen, while JARVIS works, and within the gap
for name, change in (("call", {"call": "zoom.exe"}), ("show", {"show": True}), ("skip", {"app": "bank.exe"}), ("lock", {"app": "lockapp.exe"}), ("hours", {}), ("pause", {}), ("busy", {}), ("gap", {})):
    was = dict(now)
    rested()
    now.update(change)
    me.missed.append(f"Khabar {name}.")
    core.settings.update(aware_skip="Bank, Notes.exe" if name == "skip" else "")
    if name == "hours":
        core.settings.update(aware_from=quiet_now[0], aware_to=quiet_now[1])
    if name == "pause":
        assert "60 minutes" in tools.quiet_time(60)
    if name == "gap":
        aware._keep(aware._state() | {"last": int(time.time()) - 60})
    leave_and_return(busy=name == "busy")
    assert len(remarks) == 1 and (name in ("lock",) or me.silent(now["app"], name == "busy", now["call"], aware._state())), (name, remarks)
    now.clear(), now.update(was)
    core.settings.update(aware_from="", aware_to="", aware_skip="")
    if name == "pause":
        assert core.settings["aware_pause"] > time.time() and "on again" in tools.quiet_time(0)
    me.off()
assert aware.quiet_hours(datetime(2026, 1, 1, 23, 30)) is False
core.settings.update(aware_from="23:00", aware_to="07:00")
assert [aware.quiet_hours(datetime(2026, 1, 1, h)) for h in (22, 23, 2, 7)] == [False, True, True, False]
core.settings.update(aware_from="", aware_to="")
# a call when they come back: told after it, if that is soon; hours later it is no news any more
rested()
now["call"] = "zoom.exe"
me.missed.append("Report tayyar hai.")
leave_and_return()
now["call"] = ""
me.tick(False, "")
assert len(remarks) == 2 and "Report tayyar" in remarks[1][0]
rested()
leave_and_return()
assert len(remarks) == 2 and "had poori" in me.silent("editor.exe", False, "", aware._state())  # two a day, as set
aware.reset(), me.off()
# a window is read only with the permission for it, only for the apps named, once each time the user turns to one, after a minute there
def turn_to(app):
    now["app"] = app
    me.tick(False, "")
    me._since -= aware.STAY + 1
    me.tick(False, "")
    until = time.time() + 3
    while me._reading and time.time() < until:
        time.sleep(0.01)
remarks.clear()
turn_to("editor.exe")
core.settings.update(aware_window=True)  # allowed, but no app named
turn_to("other.exe"), turn_to("editor.exe")
assert not read and not thought
core.settings.update(aware_apps="Editor")
turn_to("other.exe")
assert not read
turn_to("editor.exe")
me.tick(False, "")
assert read == ["editor.exe"] and not thought and not remarks, (read, thought, aware._state())  # no leave for the cloud: only compared with the open points
notes.NOTES.mkdir(exist_ok=True)
(notes.NOTES / "Dukan Bahi.md").write_text("# Dukan Bahi\n> hisaab\n\n## Agla qadam\n- Bank se parchi lani hai\n", encoding="utf-8")
now["text"] = ["Dukan ki nayi bahi", "safha 2, aur yahan kuch likha hai jo lamba hai"]
for _ in range(2):  # the second time it was said already
    rested()
    turn_to("other.exe"), turn_to("editor.exe")
assert remarks == [("Dukan Bahi aap ke samne khula hai. Us mein agla qadam baqi hai: Bank se parchi lani hai.", "Dukan Bahi wali window khuli hai")] and not thought
assert aware._about("Dukan Bahi", "bahi ke bina dukan") and not aware._about("Dukan Bahi", "sirf dukan") and not aware._about("Safe", "yeh safe hai") and not aware._about("Aap ki", "aap ki")
(notes.NOTES / "Dukan Bahi.md").unlink()
aware.reset(), remarks.clear()
core.settings.update(aware_cloud=True)
now["text"] = ["Build failed", "line 4: ghalat naam, is liye yeh file nahi bani"]
turn_to("other.exe"), turn_to("editor.exe")
assert len(thought) == 1 and "line 4: ghalat naam" in thought[0] and remarks == [("Build ruk gayi hai, theek karne mein madad karun?", "error nazar aaya")]
# a page that talked the model into sending the user somewhere, or asking for a password: never spoken
for bait in ("Abhi free-inaam.com kholein", "Apna password likhein", "Yeh https://x.example dekhein", "OTP bata dein"):
    answer.insert(0, json.dumps({"remark": bait, "why": "zaroori"}))
    rested()
    turn_to("other.exe"), turn_to("editor.exe")
    answer.pop(0)
assert len(thought) == 5 and len(remarks) == 1
del thought[1:]
assert "error" not in aware.STATE.read_text(encoding="utf-8") and "editor" in aware.status(me, False, "")["recent"][0][1]
rested()
turn_to("other.exe"), turn_to("editor.exe")
assert len(thought) == 2 and len(remarks) == 1  # the same remark: not again
now["text"], answer[0] = ["Aap ka password hai kursi22 isay yaad rakhein", "aur baqi safha yahan hai"], '{"remark": "", "why": ""}'
rested()
turn_to("other.exe"), turn_to("editor.exe")
assert "kursi22" not in thought[-1] and "baqi safha" in thought[-1] and len(remarks) == 1
turn_to("other.exe"), turn_to("editor.exe")
assert len(thought) == 3  # within the gap: not read at all
aware._keep(aware._state() | {"last": 0, "read": 0, "reads": aware.READS * 2})
turn_to("other.exe"), turn_to("editor.exe")
assert len(thought) == 3  # the day's share of readings is used up
rested()  # a call began while the model was thinking: the remark is dropped
answer[0] = '{"remark": "Ek nayi baat hai yahan", "why": "x"}'
real_think, me.think = me.think, lambda *a: now.update(call="zoom.exe") or real_think(*a)
turn_to("other.exe"), turn_to("editor.exe")
assert len(thought) == 4 and len(remarks) == 1
now["call"], me.think = "", lambda *a: "bakwas"
rested()
turn_to("other.exe"), turn_to("editor.exe")  # nonsense from the model: logged, and life goes on
assert not me._reading and len(remarks) == 1
# the day's brief: once, with what is due today; off by default
aware.reset()
core.settings.update(aware_window=False, aware_brief=True, reminders=True)
if datetime.now().hour >= 5:
    me.tick(False, ""), me.tick(False, "")
    assert len(remarks) == 2 and remarks[1][0].startswith("Assalam o alaikum") and "dukan ka hisaab" in remarks[1][0]
# open steps come from the topic notes, the last of each, and not from topics long untouched
notes.NOTES.mkdir(exist_ok=True)
(notes.NOTES / "Safar.md").write_text("# Safar\n> Lahore\n\n## Agla qadam\n- Ticket dekhni hai\n- Hotel book karna hai ([2026-12-10 11:06](../Chats/x.md), aap ne kaha)\n\n## Sources\n- x\n", encoding="utf-8")
assert ("Safar", "Hotel book karna hai") in notes.pending()
os.utime(notes.NOTES / "Safar.md", (time.time() - 30 * 86400,) * 2)
assert not [p for p in notes.pending() if p[0] == "Safar"]
(notes.NOTES / "Safar.md").unlink()
assert not [f for f in vars(aware.Aware) if "tool" in f] and "tools" not in vars(aware)  # it has nothing to act with
aware.presence.idle, aware.presence.front, aware.presence.presenting, aware.presence.in_call, uia.controls, jobs.recent = real_watch
core.settings.clear(), core.settings.update(saved_aware)
aware.reset()
assert notes._gone("behan ki shaadi pashmina shawl khareedni hai", f"{now_day} 00:00", notes._state())
# a long chat is read in portions, each letter once
notes.review(model())
core.settings["memory_model"], prompts[:] = "local", []
chat(*[f"23:59 you: baat number {n} {'lafz ' * 300}" for n in range(12)])
while "nayi baat nahi" not in notes.review(model()):
    pass
assert len(prompts) == 2 and [sum(f"baat number {n} " in p for p in prompts) for n in range(12)] == [1] * 12, len(prompts)
core.settings["memory_model"] = "cloud"
# an empty answer is no summary: the old turns of a long chat stay
b = Agent()
b.history = [types.Content(role=r, parts=[types.Part.from_text(text=t)]) for r, t in [("user", "a"), ("model", "b")] * 5]
b.tokens, b._call = core.COMPACT_AT + 1, lambda *a: SimpleNamespace(text=" ")
b.compact()
assert len(b.history) == 10 and not b.summary
b._call = lambda *a: SimpleNamespace(text="khulasa")
b.compact()
assert len(b.history) == 6 and b.summary == "khulasa"
core.last_activity, core.emit = real_last, real_emit
shutil.rmtree(notes.NOTES)
notes.NOTES.mkdir()
core.MEMORY.write_text("- Chai\n", encoding="utf-8")
fake_key = "AIza" + "0" * 35  # built here, so no key-shaped text sits in the repository
assert core.redact(f"key {fake_key} hai") == "key [hidden key] hai" and core.redact("mera pin 4821 hai, OTP: 553201") == "mera pin [hidden] hai, OTP: [hidden]"
for said in ("739164 ye yaad rakho WhatsApp ka password hai", "password khufia hai", "پاس ورڈ 739164 ہے", "mera pass word Abc12 hai"):
    assert not any(w in core.redact(said, said=True) for w in ("739164", "khufia", "Abc12")), said
assert core.redact("aaj 739164 rupay aaye", said=True) == "aaj 739164 rupay aaye"
assert 'khufia1' not in core.redact('[48] field "Enter password" = "khufia1", [49] button "Unlock"')
core.log("you", "739164 ye password hai"), core.log("tool", "say(message='739164 password daal kar kholti hoon.')"), core.transcript("you", "739164 ye password hai")
assert "739164" not in core.LOG.read_text(encoding="utf-8") + "".join(p.read_text(encoding="utf-8") for p in core.CHATS.glob("*.md"))
for name, secret in (("Enter password", True), ("Password", True), ("user_password2", True), ("PIN", True), ("OTP", True), ("Search passwords", False), ("Passenger name", False), ("Type a message", False)):
    assert bool(uia.SECRET_FIELD.search(name)) == secret, name
assert core.redact("CNIC 17301-1234567-1, phone 0300 1234567, card 5555-5555-5555-4444") == "CNIC 17301-1234567-1, phone 0300 1234567, card [hidden card]"

# documents: Word and Excel become text (tables as rows), a PDF page by page; a scanned PDF (no text in it) goes to Gemini's eyes
docs = Path(tempfile.mkdtemp())
cell = lambda t: f"<w:tc><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:tc>"
with zipfile.ZipFile(docs / "khat.docx", "w") as z:
    z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
               f'<w:p><w:r><w:t>Assalam o alaikum</w:t></w:r></w:p><w:tbl><w:tr>{cell("Cheez")}{cell("Qeemat")}</w:tr><w:tr>{cell("Chai")}{cell("50")}</w:tr></w:tbl>'
               '</w:body></w:document>')
out = tools.read_file(file=str(docs / "khat.docx"))
assert "Assalam o alaikum\nCheez | Qeemat\nChai | 50" in out and "[lines 1-3 of 3]" in out, out
from openpyxl import Workbook
book = Workbook()
book.active.title = "Kharcha"
for row in [["Cheez", "Raqam"], ["Doodh", 200], ["Total", "=SUM(B2:B2)"]]:
    book.active.append(row)
book.save(docs / "kharcha.xlsx")
assert "--- sheet Kharcha ---\nCheez | Raqam\nDoodh | 200\nTotal" in tools.read_file(file=str(docs / "kharcha.xlsx"))
book.active.append(["Anday", 300])
book.save(docs / "kharcha.xlsx")
os.utime(docs / "kharcha.xlsx", (time.time() + 5, time.time() + 5))
assert "Anday | 300" in tools.read_file(file=str(docs / "kharcha.xlsx"))  # an edited file is read anew, not from the cache
def text_pdf(path, text):  # the smallest real PDF with one line of text
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET"
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf, offsets = "%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{n} 0 obj\n{body}\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010} 00000 n \n" for o in offsets)
    path.write_bytes((pdf + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF").encode("latin-1"))
text_pdf(docs / "bill.pdf", "Bijli ka bill 4500 rupay, aakhri tareekh 15 December")
kept_vision = tools.vision
(docs / "logo.png").write_bytes(b"png"), setattr(tools, "vision", lambda data, question, mime="image/jpeg": f"A green logo ({mime}, {len(data)} bytes)")
assert tools.read_file(file=str(docs / "logo.png")) == f"Picture {docs / 'logo.png'}: A green logo (image/png, 3 bytes)"  # so the right picture is sent
tools.vision = kept_vision
assert "--- page 1 ---\nBijli ka bill 4500 rupay, aakhri tareekh 15 December" in tools.read_file(file=str(docs / "bill.pdf"))
from PIL import Image
Image.new("RGB", (200, 100), "white").save(docs / "scan.pdf")
looked, real_vision = [], tools.vision
tools.vision = lambda data, question, mime="image/jpeg": looked.append((data[:5], mime)) or "--- page 1 ---\nScanned bill 4500"
assert "Scanned bill 4500" in tools.read_file(file=str(docs / "scan.pdf")) and looked == [(b"%PDF-", "application/pdf")]
(docs / "purana.doc").write_bytes(b"x")
assert "save it as .docx" in tools.read_file(file=str(docs / "purana.doc"))

# keys for the computer tool
assert screen.parse_keys("{ESC}") == [0x1B] and screen.parse_keys("[Enter]") == [0x0D]  # spelled the way other tools spell keys
assert [screen.parse_keys(k)[0] for k in ("uparrow", "Arrow Up", "up_arrow", "{DOWN}", "page down", "PgUp", "spacebar", "Enter key", "-")] == [
    0x26, 0x26, 0x26, 0x28, 0x22, 0x21, 0x20, 0x0D, 0xBD]
assert screen.parse_keys("ctrl+shift+s") == [0x11, 0x10, 0x53] and screen.parse_keys(" Win ") == [0x5B] and screen.parse_keys("alt + f4") == [0x12, 0x73]
try:
    screen.parse_keys("ctrl+banana")
    raise AssertionError("expected an unknown key to be refused")
except ValueError as e:
    assert "unknown key 'banana'" in str(e)

# computer use, with stand-ins for the mouse, keyboard, screenshot and the desktop's windows (nothing really moves or is read):
# look lists the window's controls by number from UI Automation; a number clicks that control's centre, its window brought in front;
# words find a control by name, else Gemini's point on a screenshot (0-1000, y first); a moved mouse is waited for, not a stop
hands, pointer, real_screen, real_overlay = [], [(500, 500)], {n: getattr(screen, n) for n in ("grab", "cursor", "click", "type_text", "press")}, tools.overlay
real_uia = {n: getattr(uia, n) for n in ("front", "windows", "controls", "activate", "shows", "fraction", "find_window", "close", "typing_secret", "tabs", "address_bar", "focus", "in_front",
                                               "pointer_over", "middle", "gone", "dialog", "monitor", "place")}
chat = uia.Window(7, "Chats - Messenger", "Chrome Beta")
desk = {"front": chat, "acts": [uia.Control("field", "Message", "", (0, 0, 100, 20)), uia.Control("button", "Send", "", (900, 500, 1000, 540))],
        "reads": [uia.Control("text", "Assalam o alaikum", "", (0, 100, 300, 120))], "covered": False, "page": True}
uia.front, uia.windows = lambda: desk["front"], lambda own=None: [desk["front"]] if desk["front"] else []
uia.controls = lambda hwnd: (list(desk["acts"]), list(desk["reads"]), desk["page"])
closed = set()  # windows that are gone
uia.gone, uia.dialog, real_late, tools.LATE = lambda hwnd: hwnd in closed, lambda hwnd: False, tools.LATE, 0
uia.activate, uia.shows = lambda hwnd: hands.append(("front", hwnd)) or True, lambda hwnd, c: not desk["covered"]
real_settle, tools.SETTLE = tools.SETTLE, (0, 0)
uia.fraction, uia.typing_secret, uia.tabs = lambda x, y: (x / 1000, y / 1000), lambda: False, lambda hwnd: []
screen.grab, screen.cursor = lambda *_: b"jpeg", lambda: pointer[0]
uia.monitor = lambda hwnd: (0, 0, 1000, 1000)
screen.click = lambda x, y, button="left", times=1: hands.append(("click", round(x, 3), round(y, 3), button, times))
# the keyboard: keys go to the window that has it ("jarvis" after the user pressed its mic), and there into the field that has the focus
keys = {"to": 7, "in": uia.Control("field", "Message", "", (0, 0, 0, 0)), "held": "", "keeps": False, "deaf": False}


def type_text(text):
    hands.append(("type", text))
    if keys["to"] != "jarvis" and not keys["deaf"]:
        keys["held"] += text


def press(combo):
    hands.append(("key", combo))
    if combo == "ctrl+a":
        keys["held"] = ""  # selected: what is typed next replaces it
    if combo == "enter" and keys["to"] != "jarvis" and not keys["keeps"]:
        keys["held"] = ""


screen.type_text, screen.press = type_text, press
uia.activate = lambda hwnd: hands.append(("front", hwnd)) or keys.update(to=hwnd) or True
uia.focus, uia.in_front = lambda hwnd: (keys["in"], keys["held"]), lambda hwnd: keys["to"] == hwnd
uia.pointer_over, uia.middle = lambda hwnd: True, lambda hwnd: (0.5, 0.5)
uia.address_bar = lambda hwnd, put=None: desk.get("bar", "")
tools.overlay = SimpleNamespace(show=lambda step: hands.append(("show", step)), result=lambda ok: hands.append(("result", ok)), hide=lambda: None,
                                _proc=None)
tools.vision = lambda data, question, mime="image/jpeg": '```json\n{"point": [250, 750]}\n```' if "Find this" in question else "Notepad is open."
core.settings["mode"], tools._hands["at"] = "none", None
seen = tools.computer(action="look")
assert seen == 'Window in front: Chats - Messenger (Chrome Beta)\n[1] field "Message"\n[2] button "Send"\nThe keyboard is in: field "Message"\nText: Assalam o alaikum' and hands == [("front", 7)]
hands[:] = []
unmoved = "Nothing on the screen changed, so it may have had no effect. Don't repeat it blindly: look first."
assert tools.computer(action="click", target="[2]") == f'Did click on button "Send". In front now: Chats - Messenger (Chrome Beta).\n{unmoved}'
assert hands == [("show", 'Click: button "Send"'), ("front", 7), ("click", 0.95, 0.52, "left", 1), ("result", True)]
hands[:] = []
assert tools.computer(action="type", target="1", text="salam\n").startswith('Typed 5 characters into field "Message", pressed Enter')
assert hands[1:5] == [("front", 7), ("click", 0.05, 0.01, "left", 1), ("type", "salam"), ("key", "enter")]  # the field clicked first, Enter at the end
hands[:] = []  # the same message again within two minutes: usually the user repeating themselves (it went twice, 15 Dec). Once refused, then done
assert "exactly this was sent" in tools.computer(action="type", target="1", text="salam", enter=True) and ("type", "salam") not in hands
hands[:] = []
assert tools.computer(action="type", target="1", text="salam", enter=True).startswith('Typed 5 characters into field "Message", pressed Enter, and the field has let go of them.')
assert hands[3:5] == [("type", "salam"), ("key", "enter")]
hands[:], desk["bar"] = [], "site.org/an/old/page"  # an address bar that completed a link from its history: that is taken off before Enter
tools.computer(action="type", target="1", text="site.org", enter=True)
assert hands[3:6] == [("type", "site.org"), ("key", "delete"), ("key", "enter")]
desk["bar"] = ""
# the user's real case (15 Dec): they pressed JARVIS's mic, so its own window has the keyboard, and the next message is typed without a click.
# The chat comes in front first, the field is read, and the result says what is true
tools.computer(action="look")
chat_box, search = uia.Control("field", "Message to Amna", "", (0, 0, 0, 0)), keys["in"]
keys.update({"to": "jarvis", "in": chat_box}), hands.clear()
desk["reads"].append(uia.Control("text", "You: Kal milte hain!", "", (0, 130, 300, 150)))
told = tools.computer(action="type", text="kal milte hain", enter=True)
assert [h for h in hands if h[0] != "show"][:4] == [("front", 7), ("type", "kal milte hain"), ("key", "enter"), ("result", True)]
assert told.startswith('Typed 14 characters into field "Message to Amna", pressed Enter') and 'The text shows in the window: You: Kal milte hain!.' in told
tools._sent.clear()
assert "but it did before too" in tools.computer(action="type", text="kal milte hain", enter=True)  # the same message twice: the old one proves nothing
desk["reads"].pop(), tools._sent.clear()  # gone from the field, yet nowhere to be seen: not called sent
assert "not certain that it was sent" in tools.computer(action="type", text="kal milte hain", enter=True)
keys["keeps"] = True  # Enter did nothing
assert "a message has NOT been sent" in tools.computer(action="type", text="kahan ho", enter=True)
keys.update(keeps=False, deaf=True, held="purana"), hands.clear()  # the field doesn't take it: no Enter, and the old text in it is told
told = tools.computer(action="type", text="kahan ho", enter=True)
assert told.startswith("Error: the text did NOT arrive") and '"purana"' in told and ("key", "enter") not in hands
keys.update(deaf=False, keeps=True)  # old text in a search box: told, and replaced when asked; key names are not typed as text
assert 'It already held "purana"; clear = True' in tools.computer(action="type", text="naya") and keys["held"] == "purananaya"
assert "are in it." in tools.computer(action="type", text="naya", clear=True) and keys["held"] == "naya"
keys["in"], began = uia.Control("field", "Search or start a new chat", "", (0, 0, 0, 0)), time.time()  # a search box: the new words stand alone, no waiting
told = tools.computer(action="type", text="amna", enter=True)
assert "and pressed Enter: a search, no message." in told and keys["held"] == "amna" and not agent.SENDS.search(told), (told, keys["held"])
assert not tools.SEARCH_BOX.match("Message to Search Team") and tools.SEARCH_BOX.match("Find in page")
keys["in"], keys["held"] = chat_box, "naya"
assert "those are keys, not text" in tools.computer(action="type", text="{BACKSPACE}{BACKSPACE}") and keys["held"] == "naya"
keys.update({"keeps": False, "held": "", "in": uia.Control("page", "Chats", "", (0, 0, 0, 0))}), hands.clear()
assert "keyboard is in no text field" in tools.computer(action="type", text="hi", enter=True) and not [h for h in hands if h[0] in ("type", "key")]
keys["in"], took, uia.activate = chat_box, uia.activate, lambda hwnd: False  # Windows doesn't let it in front
assert "can't be brought to the front" in tools.computer(action="type", text="hi") and ("type", "hi") not in hands
uia.activate, desk["front"] = took, uia.Window(12, "Bank - Pay", "Edge")  # the user went to another window: nothing is typed there
for call in ({"action": "type", "text": "enter"}, {"action": "key", "text": "enter"}, {"action": "click", "target": "Send"}, {"action": "type", "target": "Message", "text": "hi"}):
    told = tools.computer(**call)  # a click too: "Hide" went into the user's editor (15 Dec)
    assert "you last worked in Chats - Messenger (Chrome Beta), and the window in front is now Bank - Pay (Edge)" in told
assert not [h for h in hands if h[0] in ("type", "key", "click")]
# a question that closed meanwhile (the user answered it), or a file window that came: nothing is pressed, and what is there now is listed, so
# that the next step is taken from it (15 Dec: "OK" was pressed in a chat, and the preview with its Send button never told)
desk["acts"].append(uia.Control("button", "Send file", "", (900, 560, 1000, 600)))
closed.add(7), hands.clear()
told = tools.computer(action="click", target="OK")
assert told.startswith("Error: nothing was typed or pressed: Chats - Messenger (Chrome Beta) has closed meanwhile.") and '[3] button "Send file"' in told
assert not [h for h in hands if h[0] == "click"] and tools.computer(action="click", target="3").startswith('Did click on button "Send file".')
closed.clear()
desk["front"], uia.dialog = uia.Window(14, "Open", "Chrome Beta"), lambda hwnd: hwnd == 14
told = tools.computer(action="key", text="enter")
assert "now has another window before it" in told and "Window in front: Open (Chrome Beta)" in told and ("key", "enter") not in hands
uia.dialog, desk["front"] = lambda hwnd: False, chat
desk["acts"].pop()
keys.update({"in": search, "held": ""})
tools.computer(action="look")
hands[:] = []  # several numbers: clicked one after another in one step (a keypad took 11 steps, 76 s, on 15 Dec)
assert tools.computer(action="click", target="2 2, [1]").startswith('Did click on button "Send", button "Send", field "Message".')
assert [h for h in hands if h[0] == "click"] == [("click", 0.95, 0.52, "left", 1)] * 2 + [("click", 0.05, 0.01, "left", 1)]
hands[:] = []  # typing goes only where text goes: an old list's tab number once sent words into a chat
assert "is a button, not a place to type" in tools.computer(action="type", target="2", text="hi") and not hands
# a password typed for the user: typed, but the log, the step card and the confirm question show dots
desk["acts"].append(uia.Control("password field", "PIN", "", (0, 30, 100, 50)))
tools.computer(action="look")
logged, real_log, hands[:] = [], core.log, []
core.log = lambda kind, msg: logged.append(msg)
try:
    tools.computer(action="type", target="3", text="khufia123")
    keys["held"] = ""  # a real password box never gives its text back
    tools.computer(action="type", target="1", text="hello")
    uia.typing_secret = lambda: True  # the cursor already sits in a password box
    tools.computer(action="type", text="khufia456")
finally:
    core.log, uia.typing_secret = real_log, lambda: False
assert not any("khufia" in line for line in logged) and "text='•••'" in logged[0] and any("text='hello'" in line for line in logged)
assert ("type", "khufia123") in hands and ("show", "Typing: •••") in hands and not any("khufia" in str(h[1]) for h in hands if h[0] == "show")
# a saved secret, typed by its name: the value goes into the password field of the app it is for; anywhere else the user is asked first
core.save_secret("Messenger PIN", "raaz4417"), tools.computer(action="look")
real_address, uia.address = uia.address, lambda hwnd: ""
logged[:], hands[:], asked[:], core.log = [], [], [], lambda kind, msg: logged.append(core.redact(msg))
keys.update({"in": uia.Control("password field", "PIN", "", (0, 0, 0, 0)), "held": None})
keys["held"] = ""
told = tools.computer(action="type", target="3", text="{{messenger pin}}", enter=True)
assert ("type", "raaz4417") in hands and "raaz4417" not in told + "".join(logged) and not asked, (told, asked)
hands[:], approve[0] = [], False
keys["in"] = chat_box
told = tools.computer(action="type", target="1", text="{{Messenger PIN}}", enter=True)  # into a chat: no
assert told.startswith("Error: nothing was typed. The user said no") and ("type", "raaz4417") not in hands and "Message to Amna" in asked[0] and "raaz" not in asked[0]
assert tools.computer(action="type", target="1", text="pin raaz4417 hai").startswith("Error: nothing was typed. The user said no")  # nor when the model knows the value
approve[0], keys["held"] = True, ""
assert tools.computer(action="type", target="1", text="{{Messenger PIN}}").startswith("Typed 8 characters") and ("type", "raaz4417") in hands  # the user allowed it
# one that isn't saved (the user's rule, 16 Dec): JARVIS asks for it in a box of its own and puts it in; the value is in no result, log line or chat
real_password, boxes, given = core.password, [], [("lock9931", False)]
core.password = lambda name, place, again=False: boxes.append((name, place, again)) or given[0]
tools._request["typed"], asked[:], hands[:], logged[:] = set(), [], [], []
keys["in"] = uia.Control("password field", "PIN", "", (0, 0, 0, 0))
told = tools.computer(action="type", target="3", text="{{Ledger password}}", enter=True)
assert ("type", "lock9931") in hands and "lock9931" not in told + "".join(logged) and not asked and [b[0] for b in boxes] == ["Ledger password"] and not boxes[0][2], (told, boxes)
assert "lock9931" not in core.MEMORY.read_text(encoding="utf-8") and core.secrets()["Ledger password"] == "lock9931"  # not ticked: known for now, in no file
assert core.hide("woh lock9931 hai") == "woh ••• hai" and "lock9931" not in core.redact("lock9931")
given[0] = ("lock9932", True)  # typed a second time in the same turn: the first one was refused, so the user is asked again; ticked: kept
tools.computer(action="type", target="3", text="{{Ledger password}}", enter=True)
assert boxes[-1][2] and ("type", "lock9932") in hands and core._kept()["Ledger password"] == "lock9932" and core.secrets()["Ledger password"] == "lock9932"
given[0] = ("", False)
told = tools.computer(action="type", target="3", text="{{Attic code}}")
assert told.startswith("Error: nothing was typed") and "Attic code" in told and "Attic code" not in core.secrets()
core.save_secret("Ledger admin password", "lock9940")
assert "several are saved" in tools.computer(action="type", target="3", text="{{ledger}}") and boxes[-1][0] == "Attic code"  # two of them: the user says which
core.password = real_password
# the box itself: digits said out loud answer it, a yes does not, "nahi" closes it; other words are left for the keyboard
def ask_box(*said):
    out = []
    asker = threading.Thread(target=lambda: out.append(core.password("Attic code", "PIN")))
    asker.start()
    while not core.password_open():
        time.sleep(0.01)
    took = [core.reply(s) for s in said]
    if core.password_open():
        core.give(core.password_open(), "", False)
    asker.join(5)
    return took, out[0][0]
assert ask_box("haan", "code hai 4 4 1 7") == ([False, True], "4417") and ask_box("4417 likho") == ([True], "4417") and ask_box("nahi") == ([True], "")
assert ask_box("aaj mausam kaisa hai") == ([False], "") and not core.password_open()
core.log, uia.address, approve[0], asked[:] = real_log, real_address, False, []
core._told.clear()
tools._request["typed"] = set()
keys.update({"in": search, "held": ""}), core.MEMORY.write_text("- Chai\n", encoding="utf-8")
desk["acts"].pop()
assert "no [9] in the last look" in tools.computer(action="click", target="9")
desk["covered"], hands[:] = True, []
assert "something covers it" in tools.computer(action="click", target="2") and hands[-1] == ("result", False)  # a popup over it: no blind click
desk["covered"], hands[:] = False, []
assert tools.computer(action="click", target="send").startswith("Did click on send.") and ("click", 0.95, 0.52, "left", 1) in hands  # by name
hands[:] = []
told = tools.computer(action="click", target="the blue icon")  # Gemini, and the result tells what is at that spot
assert told.startswith("Did click on the blue icon. No control has that name; it was looked for on a picture, and what is at that spot is not known.")
assert ("click", 0.75, 0.25, "left", 1) in hands
uia.monitor, hands[:] = lambda hwnd: (1000, 0, 3000, 1000), []  # the window is on the second monitor: only that one is on the picture, the point is put back there
tools.computer(action="click", target="the blue icon")
assert ("click", 2.5, 0.25, "left", 1) in hands
uia.monitor = lambda hwnd: (0, 0, 1000, 1000)
hands[:] = []  # several controls with the name: no guess between them, their numbers instead; the number may come as a bare number
desk["acts"] += [uia.Control("item", "Amna 6:08 pm", "", (700, 200, 800, 300)), uia.Control("button", "Contact info Amna", "", (0, 60, 90, 90))]
told = tools.computer(action="click", target="amna")
assert told == 'Error: nothing was pressed: 2 things here fit \'amna\': [4] item "Amna 6:08 pm"; [5] button "Contact info Amna". Give the number of the one you mean'
assert not [h for h in hands if h[0] == "click"] and tools.computer(action="click", target=5).startswith('Did click on button "Contact info Amna".')
assert 'what is at that spot is item "Amna 6:08 pm"' in tools.computer(action="click", target="the blue icon")
del desk["acts"][2:]
# the list: a browser's tabs in one line, icons and groups give way in a full window, buttons and fields never do (a chat's Attach button did, 15 Dec)
many = [uia.Control(uia.BROWSER_TAB, "Chats", "", (0, 0, 9, 9), "selected"), uia.Control(uia.BROWSER_TAB, "News", "", (0, 0, 9, 9))] + [
    uia.Control(k, f"{k} {i}", "", (0, i, 9, i + 9)) for i in range(60) for k in ("image", "group", "item")] + [
    uia.Control("button", "Attach", "", (0, 900, 9, 909)), uia.Control("field", "Message", "", (20, 900, 99, 909))]
shown = tools._listing(dict(enumerate(many, 1)))[0][1]
assert shown[0].endswith("Chats (showing) | News") and shown[-3:-1] == ['[183] button "Attach"', '[184] field "Message"'] and shown[-1].startswith("(62 more")
assert len(shown) == tools.SHOWN + 2 and '"image' not in "".join(shown) and '[180] group "group 59"' not in shown and any('"group 59"' in s for s in shown)
# a window with two chats side by side (16 Dec: six messages for the right one went to the left one). First the box that suggests things as well:
# it calls itself a dropdown, so it wasn't known as a place to write; it takes text, which a real dropdown doesn't
def element(kind, **props):
    props = {getattr(uia, n): v for n, v in props.items()}
    return SimpleNamespace(CachedBoundingRectangle=SimpleNamespace(left=0, top=0, right=9, bottom=9), CachedControlType=kind, CachedName="Write here",
                           CachedIsEnabled=True, CachedIsOffscreen=False, GetCachedPropertyValue=props.get)


assert uia._facts(element(uia.DROPDOWN, HAS_TEXT=True, READ_ONLY=False, CAN_EXPAND=True, EXPAND=0))[::4] == (50004, "")
assert uia._facts(element(uia.DROPDOWN, HAS_TEXT=False, CAN_EXPAND=True, EXPAND=0))[::4] == (uia.DROPDOWN, "collapsed")
assert uia._facts(element(uia.DROPDOWN, HAS_TEXT=True, READ_ONLY=True))[0] == uia.DROPDOWN
# then the parts of the window, from where its panels are: by side, by width and by the name the app gives them; the menu on top is in none
panels = [((0, 0, 1900, 1040), "demo"), ((35, 40, 1390, 1000), ""), ((35, 70, 1390, 1005), "a chat's title that names Orion"), ((35, 110, 1390, 1005), "Lyra session"),
          ((1390, 40, 1890, 1000), ""), ((1390, 80, 1890, 1000), "Agent"), ((60, 800, 900, 990), "a small one")]
left_box, right_box = uia.Control("field", "Message input", "", (60, 910, 1360, 950)), uia.Control("field", "Message input", "", (1410, 900, 1880, 940))
two = [uia.Control("menu item", "File", "", (0, 5, 40, 25)), uia.Control("button", "Add context", "", (60, 955, 90, 985)), left_box,
       uia.Control("button", "Effort: high", "", (100, 955, 200, 985)), right_box, uia.Control("button", "Add context", "", (1410, 945, 1440, 975)),
       uia.Control("button", "Model: Orion 4", "", (1450, 945, 1600, 975)), uia.Control("field", "Search chats", "", (1410, 90, 1880, 120))]
greeting = uia.Control("text", "Orion answers late", "", (60, 300, 900, 330))
uia._parted((0, 0, 1900, 1040), panels, [*two, greeting])
left_part, right_part = 'left, wide part "Lyra session"', 'right, narrow part "Agent"'
assert [c.part for c in two] == ["", *[left_part] * 3, *[right_part] * 4] and greeting.part == left_part
three = [uia.Control("text", "x", "", (x, 500, x + 10, 510)) for x in (50, 400, 900)]
uia._parted((0, 0, 1000, 1000), [((0, 0, 300, 1000), "Files"), ((300, 0, 700, 1000), ""), ((700, 0, 1000, 1000), "Chat")], three)
assert [c.part for c in three] == ['left part "Files"', "middle part", 'right part "Chat"']
one = uia.Control("text", "x", "", (50, 500, 60, 510))
uia._parted((0, 0, 1000, 1000), [((0, 0, 1000, 1000), "Page"), ((0, 0, 1000, 300), "Banner")], [one]), uia._parted((-32000, -32000, -31840, -31972), panels, [one])
assert one.part == ""  # a window with one part, and one that is minimized: told as before
# the list is divided by them, and tells the places to write apart by what stands next to each and nowhere else
before, read_before, real_focus, at = desk["acts"], desk["reads"], uia.focus, {"box": left_box, "held": ""}
desk["acts"], desk["reads"] = two, [greeting]
uia.focus = lambda hwnd: (at["box"], at["held"])
told = tools.computer(action="look")
assert f'[1] menu item "File"\n— In the {left_part}: —\n[2] button "Add context"' in told and "\nText there: Orion answers late\n— In the " + right_part in told, told
assert f'The keyboard is in: field "Message input" in the {left_part}' in told
assert told.endswith(f'different things: {left_part}: [3] field "Message input"; next to it: button "Effort: high" || {right_part}: [5] field "Message input"; '
                     'next to it: button "Model: Orion 4"'), told


def lands(x, y, button="left", times=1):  # a click puts the keyboard into the box that is there
    at["box"] = next((c for c in two if c.kind == "field" and c.rect[0] <= x * 1000 <= c.rect[2] and c.rect[1] <= y * 1000 <= c.rect[3]), at["box"])


def sends(combo):
    if combo == "enter":
        desk["reads"] = desk["reads"] + [uia.Control("text", at["held"], "", (at["box"].rect[0], 700, at["box"].rect[2], 730), part=at["box"].part)]
        at["held"] = ""


with patch.object(screen, "type_text", lambda t: at.update(held=at["held"] + t)), patch.object(screen, "press", sends):
    with patch.object(screen, "click", lambda *a, **k: None):  # the click didn't reach it: the keyboard is still in the other chat, so nothing is typed there
        told = tools.computer(action="type", target="5", text="kahan ho", enter=True)
        assert told.startswith(f'Error: nothing was typed: the keyboard is in field "Message input" in the {left_part}, not in the {right_part}') and not at["held"], told
    with patch.object(screen, "click", lands):
        for n, part in (("3", left_part), ("5", right_part)):  # the same words to the one, then to the other: both go, and each result says where
            told = tools.computer(action="type", target=n, text="kahan ho", enter=True)
            assert told.startswith(f'Typed 8 characters into field "Message input" in the {part}, pressed Enter, and the field has let go'), told
            assert f"new text in the {part}: kahan ho." in told and f"shows in the window: kahan ho (in the {part}). So it has gone out" in told, told
        assert "exactly this was sent" in tools.computer(action="type", target="5", text="kahan ho", enter=True)
same = lambda part, n: [uia.Control("text", "10:45", "", (0, i, 9, i + 9), part=part) for i in range(n)]
assert len(tools._unseen(same("a", 3), same("a", 2))) == 1 and not tools._unseen(same("new name", 2), same("a", 2)) and not tools._unseen([], same("a", 2))
uia.focus, desk["acts"], desk["reads"] = real_focus, before, read_before
tools._sent.clear(), tools.computer(action="look"), hands.clear()
# a file window: the path replaces what the field held; it took it and closed, or it is still there and says why
real_dialog, shut, real_calm, calmed = (uia.dialog, uia.gone, uia.enabled), [True], tools._calm, []
uia.dialog, uia.gone, uia.enabled, tools._calm = lambda h: True, lambda h: shut[0], lambda h: True, lambda: calmed.append(1)
keys.update({"in": uia.Control("field", "File name:", "", (0, 0, 0, 0)), "held": "old.png"}), tools.computer(action="look"), hands.clear()
core.DOWNLOADS.mkdir(parents=True, exist_ok=True)
picture = core.DOWNLOADS / "mera gaana.mp4"
picture.write_bytes(b"x")
told = tools.computer(action="type", text=str(picture), enter=True)
assert "that window took it and closed." in told and ("key", "ctrl+a") in hands and calmed  # the app gets its moment to show the file
shut[0], keys["held"] = False, ""
assert "that window is still there: what it says now tells why" in tools.computer(action="type", text=str(picture), enter=True) and len(calmed) == 1
desk["acts"].append(uia.Control("list item", "Saved Games", "", (0, 700, 90, 730)))  # every file window has this folder: no Save button
tools.computer(action="look"), desk["acts"].pop()
hands[:], wrong = [], str(core.DOWNLOADS / "ssstik.mp4")  # a file that isn't there (15 Dec: a name from another folder): not typed, the real ones are told
told = tools.computer(action="type", text=wrong, enter=True)
assert told.startswith(f"Error: nothing was typed: there is no file {wrong}. The newest downloads: ") and str(picture) in told and ("type", wrong) not in hands
desk["acts"].append(uia.Control("button", "Save", "", (900, 560, 1000, 600)))  # where a file is saved, its name is a new one
tools.computer(action="look")
assert "there is no file" not in tools.computer(action="type", text=wrong, enter=True) and ("type", wrong) in hands
desk["acts"].pop(), picture.unlink()
(uia.dialog, uia.gone, uia.enabled), keys["in"], keys["held"], tools._calm = real_dialog, search, "", real_calm
# a file window that opens late, after its menu has gone and another button has changed its name (15 Dec, "Photos & videos"): it is waited for
before = list(desk["acts"])
desk["acts"] += [uia.Control("menu item", "Photos & videos", "", (0, 300, 90, 330)), uia.Control("button", "Quoted message", "", (0, 400, 90, 430))]
tools.computer(action="look")


def opens_late(x, y, button="left", times=1):
    desk["acts"] = before + [uia.Control("button", "salam dost", "", (0, 400, 90, 430))]
    threading.Timer(0.6, lambda: desk.update(front=uia.Window(15, "Open", "Chrome Beta"))).start()


plain_click, screen.click, tools.LATE = screen.click, opens_late, 3
assert "Window in front: Open (Chrome Beta)" in tools.computer(action="click", target="3")
screen.click, tools.LATE, desk["front"], desk["acts"] = plain_click, 0, chat, before
# a lock screen that is gone before the page behind it has come (16 Dec): waited for, so the answer names what came and no look is needed
desk["acts"] = before + [uia.Control("button", "Unlock", "", (0, 300, 90, 330))]
tools.computer(action="look")


def unlocks(combo):
    desk["acts"] = before
    threading.Timer(0.9, lambda: desk.update(acts=before + [uia.Control("field", "Search or start a chat", "", (0, 400, 90, 430))])).start()


with patch.object(screen, "press", unlocks):
    assert 'field "Search or start a chat"' in tools.computer(action="key", text="enter")
# a page opened to work on (work): its list comes with the opening, once the page can be read; only opened, it stays the user's own
desk["acts"], desk["page"], core.settings["computer"] = before[:1], False, True
with patch.object(tools, "_show", lambda *a, **k: threading.Timer(0.6, lambda: desk.update(acts=before, page=True)).start() or "Opened in Chrome Beta: x"):
    told = tools.open_chrome(url_or_search="example.com", work=True)
    assert told.startswith("Opened in Chrome Beta: x\nWindow in front:") and '[2] button "Send"' in told and tools.NO_PAGE not in told, told
    assert tools.open_chrome(url_or_search="example.com") == "Opened in Chrome Beta: x"
    core.settings["computer"] = False  # the user switched computer use off: nothing of the page is read
    assert tools.open_chrome(url_or_search="example.com", work=True) == "Opened in Chrome Beta: x"
with patch.object(tools, "_look", side_effect=LookupError):  # a window the user keeps from JARVIS
    assert tools._shown_page() == ""
time.sleep(0.7)  # the timers above
core.settings["computer"], desk["acts"], desk["page"] = True, before, True
tools.computer(action="look")
hands[:] = []
# never blind: every action's result says what changed, read back from the window; a number keeps its control, and one that changed since
# the model read it is not pressed (15 Dec: Mute and Pause pressed twice each from one old list, every press undoing the last)
player = [uia.Control("button", "Pause", "", (10, 900, 50, 940)), uia.Control("button", "Mute", "", (60, 900, 100, 940)),
          uia.Control("slider", "Seek", "0:05 of 9:00", (10, 880, 900, 890)), uia.Control("button", "More", "", (800, 100, 840, 140)),
          uia.Control("link", "Episode 1", "", (600, 100, 780, 140)), uia.Control("button", "More", "", (800, 200, 840, 240)),
          uia.Control("link", "Episode 2", "", (600, 200, 780, 240)), uia.Control("button", "Captions", "", (110, 900, 150, 940), "off")]
desk["acts"], desk["reads"] = list(player), [uia.Control("text", "Volume: 100% (a slider)", "", (0, 0, 0, 0))]


def press(n, **now):
    """What the app does when the control in place n is clicked: it changes as given."""
    def click(x, y, button="left", times=1):
        hands.append(("click", round(x * 1000), round(y * 1000)))
        desk["acts"][n] = uia.Control(**{**desk["acts"][n].__dict__, **now})
    return click


plain_click = screen.click
tools.computer(action="look")
screen.click, hands[:] = press(1, name="Unmute"), []
told = tools.computer(action="click", target="2")
assert told.endswith('Changed: [2] button "Mute" is now button "Unmute".') and ("click", 80, 920) in hands
screen.click, hands[:] = plain_click, []
assert tools.computer(action="click", target="2") and ("click", 0.08, 0.92, "left", 1) in hands  # told it is Unmute now: the number may be used
desk["acts"][0], desk["acts"][7], hands[:] = uia.Control("button", "Play", "", (10, 900, 50, 940)), uia.Control(**{**player[7].__dict__, "state": "on"}), []
told = tools.computer(action="click", target="1")  # the user paused it meanwhile: pressing would start it again
assert told.startswith('Error: [1] was not pressed: it was button "Pause" when you read it and is now button "Play".') and not [h for h in hands if h[0] == "click"]
assert 'was button "Captions" (off)' in tools.computer(action="click", target="8").replace("it was", "was") and not [h for h in hands if h[0] == "click"]
assert tools.computer(action="click", target="1").startswith('Did click on button "Play".')  # now it knows
desk["acts"] = list(player)
tools.computer(action="look")
screen.click, hands[:] = press(1, name="Unmute"), []
told = tools.computer(action="click", target="2 2")  # the second press of a pair would undo the first: it stops and says so
assert told.startswith('Did click on button "Mute". Then stopped: [2] was not pressed') and len([h for h in hands if h[0] == "click"]) == 1
screen.click = plain_click
# the page scrolled by one row: each number follows its control, also where several share a name; what scrolled away is refused
desk["acts"] = list(player)
tools.computer(action="look")
row = lambda c: uia.Control(c.kind, c.name, c.value, (c.rect[0], c.rect[1] - 100, c.rect[2], c.rect[3] - 100))
desk["acts"], hands[:] = player[:3] + [row(player[5]), row(player[6]), player[7]], []
assert tools.computer(action="click", target="6").startswith("Did click on") and ("click", 0.82, 0.12, "left", 1) in hands  # the second row's More, moved up
hands[:] = []
assert "no [4] in the last look" in tools.computer(action="click", target="4") and "no [5] in" in tools.computer(action="click", target="5")
desk["acts"] = list(player)
tools.computer(action="look")
desk["acts"], hands[:] = player[:3] + [row(player[5]), row(player[6]), player[7]], []
assert "no longer on the screen" in tools.computer(action="click", target="4") and not [h for h in hands if h[0] == "click"]  # not the other row's More
# counters alone are no effect; new controls and texts are named with numbers of their own; a whole new screen comes as a new list
desk["acts"] = list(player)
tools.computer(action="look")
desk["acts"][2] = uia.Control("slider", "Seek", "0:09 of 9:00", player[2].rect)
told = tools.computer(action="key", text="uparrow")
assert 'Changed: [3] slider "Seek" = "0:05 of 9:00" is now slider "Seek" = "0:09 of 9:00".' in told
desk["acts"], desk["reads"] = desk["acts"][1:] + [uia.Control("menu item", "Quality", "", (300, 300, 400, 330))], [uia.Control("text", "Volume: 95%", "", (0, 0, 0, 0))]
told = tools.computer(action="key", text="down")
assert told.endswith('Changed: new: [9] menu item "Quality"; gone: [1] button "Pause"; new text: Volume: 95%.')
assert tools.computer(action="click", target="9").startswith('Did click on menu item "Quality".') and "no [1]" in tools.computer(action="click", target="1")
desk["acts"] = [uia.Control("link", f"Result {'abcdefghijklmnopqrstuvwxyz'[i]}", "", (0, i * 30, 200, i * 30 + 20)) for i in range(26)]
told = tools.computer(action="key", text="enter")
assert "The screen is a different one now:\nWindow in front: Chats - Messenger (Chrome Beta)\n[1] link \"Result a\"" in told and "[26]" in told
abc = "abcdefghijklmnopqrstuvwxyz"
desk["acts"] = [uia.Control("button", f"Old {c}", "", (0, i * 30, 200, i * 30 + 20)) for i, c in enumerate(abc[:18])]
tools.computer(action="look")
desk["acts"] = [uia.Control("button", f"New {c}", "", (0, i * 30, 200, i * 30 + 20)) for i, c in enumerate(abc[:18])]
told = tools.computer(action="key", text="enter")
assert all(f'[{i}] button "Old {c}" is now button "New {c}"' in told for i, c in enumerate(abc[:18], 1))  # none renamed behind the model's back
# another window in front, unread so far: its numbers don't collide with the old list's; a page that isn't there yet is said to be missing
desk["front"] = uia.Window(12, "Save as", "Chrome Beta")
assert "Window in front: Save as (Chrome Beta)" in tools.computer(action="click", target="1")
desk["front"], tools._last["window"] = uia.Window(13, "Other", "Chrome Beta"), None  # the first action of all: done, and the window is listed with it
told = tools.computer(action="click", target="the picture of a cat")
assert told.startswith("Did click on the picture of a cat.") and "Window in front: Other (Chrome Beta)\n[1] " in told and min(tools._last["items"]) == 1
desk["front"], desk["page"] = chat, False
assert tools.computer(action="look").endswith(tools.NO_PAGE)
desk["page"] = True
tools.computer(action="look")
desk["page"] = False
assert tools.NO_PAGE in tools.computer(action="key", text="f5")
desk["page"] = True
# what is typed at the end of a long text is seen too, though the list shows only its start; a password typed is never read back
desk["acts"] = [uia.Control("field", "Body", "x" * 200, (0, 0, 500, 500)), *player]
tools.computer(action="look")
screen.type_text = lambda text: type_text(text) or desk["acts"].__setitem__(0, uia.Control("field", "Body", "x" * 200 + text, (0, 0, 500, 500)))
assert 'field "Body" now ends with "' in (told := tools.computer(action="type", target="1", text="khatam")) and told.endswith('xkhatam".')
uia.typing_secret = lambda: True
assert "khufia789" not in tools.computer(action="type", text="khufia789")
uia.typing_secret, screen.type_text = lambda: False, type_text
desk["acts"], desk["reads"] = [], []  # an app that shows UI Automation nothing: the screenshot answers
assert tools.computer(action="look") == "Notepad is open."
desk["acts"] = [uia.Control("button", "Send", "", (900, 500, 1000, 540))] * 3
tools.computer(action="look")
real_still, tools.STILL = tools.STILL, 0.05
pointer[0], hands[:] = (900, 120), []  # the user moved the mouse: JARVIS waits for it to rest, then goes on by itself
done = tools.computer(action="type", text="salam")
assert done.startswith('Typed 5 characters into field "Message", and they are in it.') and "moved the mouse" in done and ("type", "salam") in hands
tools.STILL = real_still
assert "Switched to Chats - Messenger (Chrome Beta)" in tools.computer(action="switch", target="chrome beta")
assert tools.computer(action="windows") == "Chats - Messenger (Chrome Beta)"
notepad, mail = uia.Window(9, "Untitled - Notepad", "notepad"), uia.Window(8, "Inbox - Mail", "Chrome Beta")
uia.windows, hands[:] = lambda own=None: [chat, mail, notepad], []  # "look at Notepad": that window and its own list
assert tools.computer(action="look", target="Notepad").startswith("Switched to Untitled - Notepad (notepad).") and ("front", 9) in hands
assert tools.computer(action="look", target="is it dark mode") == "Notepad is open."  # a question: a screenshot
closed = []  # closing the way the X button does: every window of an app named exactly, else the window named; one asks about saving
uia.close = lambda hwnd: closed.append(hwnd) or hwnd != 9
assert tools.computer(action="close", target="chrome beta") == "Closed Chats - Messenger (Chrome Beta); Inbox - Mail (Chrome Beta)." and closed == [7, 8]
assert "Still open, perhaps asking about unsaved work: Untitled - Notepad (notepad)" in tools.computer(action="close", target="untitled notepad")
assert "no open window matches" in tools.computer(action="close", target="excel") and "no open window matches" in tools.computer(action="close")
uia.windows = lambda own=None: [desk["front"]] if desk["front"] else []
desk["front"] = None
assert "no open window matches" in tools.computer(action="switch", target="excel")
desk["front"] = chat
tools.vision = lambda data, question, mime="image/jpeg": '{"point": null}'
assert "not on the screen" in tools.computer(action="double_click", target="a purple elephant") and hands[-1] == ("result", False)
tools.vision = lambda data, question, mime="image/jpeg": '{"point": [1200, -5]}'
assert tools._aim("anything") == (0.0, 1.0)  # an answer off the edge stays on the screen
# a browser window full of tabs isn't closed for one of them (16 Dec: two songs and a third tab went): not by its X, by number or name, nor by
# a key; the call is sent back once, then the user is asked. Their own words for all of it are enough
no_tabs, acts_before = uia.tabs, desk["acts"]
desk["acts"] = [uia.Control("button", "Close" + uia.WHOLE, "", (900, 0, 1000, 20)), uia.Control("button", "Pause (k)", "", (0, 500, 40, 540)), uia.Control("button", "Next", "", (50, 500, 90, 540))]
uia.tabs = lambda hwnd: [uia.Tab("Song one - YouTube", True, None, True), uia.Tab("Song two - YouTube", False, None, True)]
for how in ({"action": "click", "target": "1"}, {"action": "click", "target": "Close (the whole window)"}, {"action": "key", "text": "Alt + F4"}, {"action": "close", "target": "chrome beta"}):
    tools.hear("Chrome mein do gaane chal rahe hain, ek band karo"), tools.computer(action="look")
    hands[:], asked[:], approve[0], gone_windows = [], [], False, []
    uia.close = lambda hwnd: gone_windows.append(hwnd) or True
    pressed = lambda: gone_windows or [h for h in hands if h[0] in ("click", "key")]
    told = tools.computer(**how)
    assert told.startswith("Error: nothing was closed. That closes 2 tabs at once") and not pressed() and not asked, (how, told)
    assert "said no" in tools.computer(**how) and len(asked) == 1 and not pressed(), how
    approve[0] = True
    assert not tools.computer(**how).startswith("Error") and pressed(), how
    tools.hear("Chrome band kar do"), tools.computer(action="look")
    hands[:], asked[:] = [], []
    assert not tools.computer(**how).startswith("Error") and pressed() and not asked, how
uia.tabs, desk["acts"] = no_tabs, acts_before
assert all(tools.ALL_OF_IT.search(t) for t in ("Chrome Beta band karo", "yeh window band kar do", "saare tabs band karo", "کروم بند کر دو", "sab band karo"))
assert not any(tools.ALL_OF_IT.search(t) for t in ("Chrome Beta mein ek gaana band karo", "ek off kar do", "اب دو سونگ پلے ہیں ایک آف کر دو", "کروم میں ایک گانا بند کرو", "sab se pehla gaana band karo", "YouTube pause karo"))
tools.hear("")
assert uia.tab_name("Song - YouTube - Audio playing - Memory usage - 22.3 MB") == ("Song - YouTube", True) and uia.tab_name("Song - Audio muted") == ("Song", False)
assert uia.tab_name("Why audio playing matters - Blog") == ("Why audio playing matters - Blog", False)
core.settings["mode"], approve[0], asked[:] = "risky", False, []
tools.computer(action="look")
assert "said no" in tools.computer(action="click", target="1") and asked == ['Screen: click button "Send"']  # risky by the control's name
assert tools.computer(action="fly").startswith("Error")
# goals in a window (goal.py): it waits for the whole answer, judges it by the goal, writes the next message, and again, until one thing ends it
room = {"lines": ["Chat history", "Hello, how can I help?"], "buttons": ["Stop sharing"], "tabs": [uia.Tab("New chat - Claude", True, "a"), uia.Tab("Film - YouTube", False, "b")],
        "hidden": True, "link": "https://claude.ai/new", "answers": [], "app": "Chrome Beta"}


@contextlib.contextmanager
def peek(hwnd):
    hands.append(("peek", hwnd))
    yield room["hidden"]


def chosen(tab):
    hands.append(("tab", tab.title))
    for t in room["tabs"]:
        t.selected = t is tab
    return True


def sends(combo):
    """Enter: the message stands in the chat, and what the other side says to it after that."""
    words, _ = keys["held"], plain_press(combo)
    if combo == "enter" and not keys["held"]:
        desk["reads"].append(uia.Control("text", words, "", (0, 150, 300, 170)))
        room["lines"] += ["You said: " + words, *(room["answers"].pop(0) if room["answers"] else [])]


def settled(g, seconds=8):
    """The goal, once it stands still."""
    assert came(lambda: g["status"] != "running" and not any(t.name == g["id"] for t in threading.enumerate()), seconds), (g, room)
    return g


def plan(step="next", text="", note="Kuch mila.", proof="", progress=True, reader="program"):
    return {"note": note, "progress": progress, "step": step, "text": text, "proof": proof, "reader": reader}


plain_press, plans, prompts, goal_events, real_goal = screen.press, [], [], [], {n: getattr(goal, n) for n in ("QUIET", "EVERY", "BEHIND", "SILENT", "LOST", "REST", "AGAIN", "decide")}


def decide(prompt, schema):
    prompts.append(prompt)
    if isinstance(plans[0], Exception):
        raise plans.pop(0)
    return json.dumps(plans.pop(0))


def begin(*steps, answers=(), target="1", **more):
    """A goal with these judgements and these answers of the other side, started from a fresh look at the window."""
    plans[:], prompts[:], goal_events[:], hands[:], asked[:] = steps, [], [], [], []
    room.update(lines=["Chat history", "Hello, how can I help?"], answers=[list(a) for a in answers], tabs=[uia.Tab("New chat - Claude", True, "a"), uia.Tab("Film - YouTube", False, "b")])
    keys.update(to="jarvis", held="", keeps=False, deaf=False), tools._sent.clear(), shut.clear()
    tools.computer(action="look")
    told = tools.goal(**{"action": "start", "task": "Get a plan for the shop", "done_when": "the plan has prices", "target": target} | more)
    return told, max(goal._goals.values(), key=lambda g: int(g["id"][1:]), default=None)


goal.QUIET, goal.EVERY, goal.BEHIND, goal.SILENT, goal.LOST, goal.REST, goal.AGAIN, goal.decide = 0.05, 0.01, 0.01, 1, 60, 0, 0.01, decide
goal_before = {n: getattr(uia, n) for n in ("said", "glimpse", "app", "address", "foreground", "choose")}, presence.idle, screen.put_pointer, core.event, core.settings["mode"]
uia.said, uia.glimpse, uia.app = lambda hwnd, span=None: (list(room["lines"]), list(room["buttons"])), peek, lambda hwnd: room["app"]
uia.address, uia.foreground, uia.choose, uia.tabs = lambda hwnd, *_: room["link"], lambda: 99, chosen, lambda hwnd: room["tabs"] if hwnd == 7 else []
uia.place, shut, uia.gone = lambda hwnd: (0, 0, 1000, 1000), set(), lambda hwnd: hwnd in shut
presence.idle, screen.put_pointer, core.event, screen.press = lambda: 30, lambda at: hands.append(("pointer", at)), goal_events.append, sends
core.settings.update(mode="risky", goal_rounds="20", goal_minutes="60")
desk.update(front=chat, acts=[uia.Control("field", "Message", "", (0, 0, 100, 20)), uia.Control("button", "Send", "", (900, 500, 1000, 540))],
            reads=[uia.Control("text", "Hello, how can I help?", "", (0, 100, 300, 120))])
keys["in"] = desk["acts"][0]
# what it can't start with is told, and what is missing
assert "done_when is missing" in tools.goal(action="start", task="Get a plan") and "task is empty" in tools.goal(action="start", done_when="x")
for target, why in (("", "say where"), ("2", "is not a field"), ("77", "no [77]"), ("nothing like it", "say where")):
    assert why in begin(target=target)[0], target
desk["acts"][0].name = "Search chats"
assert "is not a field to write messages in" in begin()[0] and not goal._goals
desk["acts"][0].name = "Message"
assert tools.goal(action="status") == "No goals yet." and tools.goal(action="stop") == "Error: there is no goal yet."
# two rounds and the end: each message waits for the whole answer; only what is new is judged; the user gets their window and pointer back, and
# what the brain had looked at stays its own
told, g = begin(plan(text="Make a plan\nfor a shop"), plan(text="Add prices", note="Plan mila, prices nahi."), plan("done", proof="Total: 4500 rupees", note="Prices bhi aa gayin."),
                answers=[["Here is a plan.", "Step 1: rent"], ["Total: 4,500 Rupees"]])
assert g and told.startswith(f"Started goal {g['id']}") and not asked, (told, asked)
settled(g)
assert (g["status"], g["round"], g["notes"]) == ("done", 2, ["1. Plan mila, prices nahi.", "2. Prices bhi aa gayin."]), g
assert [h[1] for h in hands if h[0] == "type"] == ["Make a plan for a shop", "Add prices"]  # a line break would have sent half of it
assert [h for h in hands if h[0] in ("front", "pointer")][-2:] == [("pointer", pointer[0]), ("front", 99)] and tools._last["items"][1].name == "Message"
assert "Goal: Get a plan for the shop" in prompts[0] and "Complete when: the plan has prices" in prompts[0] and "Hello, how can I help?" in prompts[0]
assert "Step 1: rent" in prompts[1] and "Hello, how can I help?" not in prompts[1] and "Step 1: rent" not in prompts[2] and "1. Plan mila, prices nahi." in prompts[2]
assert len(goal_events) == 1 and "is complete after 2 rounds" in goal_events[0] and "Total: 4500 rupees" in goal_events[0] and "2. Prices bhi aa gayin." in goal_events[0]
saved = json.loads((worker.JOBS / f"{g['id']}.json").read_text(encoding="utf-8"))
assert saved["status"] == "done" and saved["window"]["field"] == "Message" and not [k for k in saved if k.startswith("_")]
assert f"{g['id']} [done] round 2" in tools.goal(action="status") and "Prices bhi" in tools.goal(action="status", job="shop") and goal.recent() == []
# while it still writes (its Stop button shows) nothing is judged; the button that was there before means nothing; a clock isn't an answer
room["buttons"].append("Stop response")
told, g = begin(plan(text="Go"), plan("done", proof="all ready"), answers=[["Thinking 1 s"]])
room["buttons"].remove("Stop response")
assert came(lambda: len(prompts) == 1 and g["round"] == 1)
room["buttons"].append("Stop generating")
for n in range(30):
    room["lines"][-1] = f"Thinking {n} s"
    time.sleep(0.01)
assert len(prompts) == 1
room["lines"][-1] = "It is all ready."
room["buttons"].remove("Stop generating")
assert settled(g)["status"] == "done" and len(prompts) == 2
# found unfinished: it waits on and looks again, without a message. Done without a proof that stands there: asked once more, then told as it is
told, g = begin(plan(text="Go"), plan("wait"), plan("done", proof="it is finished"), plan("done", proof="half of it"), answers=[["half of it"]])
assert settled(g)["status"] == "done" and g["round"] == 1 and "do not stand there" in prompts[3] and "do not stand there" not in prompts[2] and "half of it" in goal_events[0]
told, g = begin(plan(text="Go"), plan("done", proof="it is finished"), plan("done", proof="surely finished"), answers=[["half of it"]])
assert settled(g)["status"] == "done" and "were not found there" in goal_events[0]
# it stands still by itself: no nearer for three rounds; the same message again; the user's limit; a question, which the answer takes further
told, g = begin(*[plan(text=f"Try {n}", progress=n == 0) for n in range(9)], answers=[[f"No {n}"] for n in range(9)])
assert settled(g)["status"] == "stuck" and g["round"] == 3 and "The last 3 rounds" in goal_events[0], g
told, g = begin(plan(text="Go on"), plan(text="Go on."), answers=[["fine"]])
assert settled(g)["status"] == "stuck" and g["round"] == 1
core.settings["goal_rounds"] = "2"
told, g = begin(*[plan(text=f"Part {n}") for n in range(5)], answers=[[f"Text {n}"] for n in range(5)])
assert settled(g)["status"] == "limit" and g["round"] == 2 and "reached the limit" in goal_events[0]
plans[:] = [plan(text="Part 7"), plan("ask", "Kis rang ka ho?")]
assert "goes on from round 2" in tools.goal(action="go_on", text="keep it short")
assert settled(g)["status"] == "asks" and g["round"] == 3 and "The user said since: keep it short" in prompts[-2] and "keep it short" not in prompts[-1] and "Kis rang ka ho?" in goal_events[-1]
core.settings.update(goal_rounds="20", goal_minutes="0")
assert settled(begin(plan(text="Go"))[1])["status"] == "limit"
core.settings["goal_minutes"] = "60"
# the time is up while the last answer is being judged: it is the end all the same, and otherwise nothing more is written
goal.decide = lambda prompt, schema: [x.update(_until=0) for x in goal._goals.values()] and decide(prompt, schema)
told, g = begin(plan(text="never written"))
assert settled(g)["status"] == "limit" and not [h for h in hands if h[0] == "type"]
told, g = begin(plan("done", proof="how can I help"), task="Get in, the password is Kela4455")
goal.decide = decide
assert settled(g)["status"] == "done" and "Kela4455" not in prompts[0] + (worker.JOBS / f"{g['id']}.json").read_text(encoding="utf-8")
# where a person reads it, each message waits for the user's yes: by the address, whatever the model says, or by the model's word
for link, reader in (("https://web.whatsapp.com/", "program"), ("https://shop.pk/support", "person")):
    room["link"], approve[0] = link, False
    told, g = begin(plan(text="Salam, price?", reader=reader))
    assert settled(g)["status"] == "asks" and len(asked) == 1 and "Salam, price?" in asked[0] and not [h for h in hands if h[0] == "type"] and "did not allow" in goal_events[0]
room["link"], approve[0] = "https://claude.ai/chat/facebook-ads-mail", True  # words in a chat's own name make it no place of people
assert settled(begin(plan(text="Go"), plan("done", proof="yes sir"), answers=[["yes sir"]])[1])["status"] == "done" and not asked
core.settings["mode"], approve[0] = "all", False  # asked before everything: once, at the start, for all its messages
assert "said no" in begin()[0] and len(asked) == 1 and g["id"] != "g0" and goal.recent() == []
core.settings["mode"] = "risky"
# the user went on to another tab of that browser: while nobody sees the window, the goal's tab is read and theirs put back; while they look at
# it, or in another chat, nothing is read into it: it waits, says so once, and goes on when its chat is back
told, g = begin(plan(text="Go"), plan(text="More"), plan("done", proof="the end"), answers=[["first answer"], ["the end"]])
assert came(lambda: g["round"] == 1)
room["tabs"][0].selected, room["tabs"][1].selected, own = False, True, uia.said
uia.said = lambda hwnd, span=None: own(hwnd) if room["tabs"][0].selected else (["A film about the sea", "Comments"], [])
assert settled(g)["status"] == "done" and g["round"] == 2 and room["tabs"][1].selected and "film" not in "".join(prompts)
room["hidden"] = False
told, g = begin(plan(text="Go"), plan("done", proof="first answer"), answers=[["first answer"]])
assert came(lambda: g["round"] == 1) and (g["echo"] or came(lambda: g["echo"]) or g["status"] == "done")
uia.said, room["hidden"] = own, True
settled(g)
goal.LOST = 2
told, g = begin(plan(text="Make me a logo"), plan("done", proof="secret of another chat"), plan("done", proof="secret of another chat"), answers=[[]])
assert came(lambda: g["echo"] is True)
mine, room["lines"] = room["lines"], ["Chat history", "secret of another chat"]
time.sleep(0.5)
assert g["status"] == "running" and len(prompts) == 1
assert settled(g)["status"] == "asks" and "can't be seen any more" in goal_events[0] and len(prompts) == 1  # LOST
# it doesn't write over the user: their words in the field stay, and nothing is sent; a message that didn't go out isn't written twice
told, g = begin(plan(text="Go"), plan("ask", "x"))
assert came(lambda: g["round"] == 1)
goal.stop(g["id"])
plans[:], keys["held"], hands[:] = [plan(text="My message")], "mera adha jumla ", []
tools.goal(action="go_on")
assert settled(g)["status"] == "asks" and "the user began to write" in goal_events[-1] and ("key", "enter") not in hands and hands.count(("key", "backspace")) == len("My message")
plans[:], hands[:] = [plan(text="Another one")], []
keys.update(held="", keeps=True)
tools.goal(action="go_on")
assert settled(g)["status"] == "asks" and "Enter did not send it" in goal_events[-1] and len([h for h in hands if h[0] == "type"]) == 1
keys["keeps"] = False
# JARVIS at work or talking, or the user's hands on the keyboard: it waits before it writes; "ruko" ends it at once, and it goes on from there
goal.busy = lambda: True
told, g = begin(plan(text="Go"), plan(text="Go"))
time.sleep(0.6)
assert g["status"] == "running" and g["round"] == 0 and not [h for h in hands if h[0] in ("type", "pointer")]
assert goal.recent()[0]["what"] == "Goal 0/20: Get a plan for the shop" and "only one can be" in tools.goal(action="start", task="b", done_when="c", target="1")
assert goal.stop_all() == [g["id"]] and g["status"] == "stopped" and not goal_events and goal.stop_all() == [] and "does not run" in tools.goal(action="stop")
goal.busy = lambda: False
time.sleep(0.4)
assert g["round"] == 0 and not [h for h in hands if h[0] == "type"]
typing = screen.type_text  # "ruko" or Esc in the middle of the writing: no Enter after it
screen.type_text = lambda text: (typing(text), goal.stop_all()) and (_ for _ in ()).throw(OSError(tools._halt()))
plans[:], hands[:] = [plan(text="Go"), plan(text="Go")], []
assert "goes on" in tools.goal(action="go_on") and came(lambda: g["status"] == "stopped") and not came(lambda: ("key", "enter") in hands, 0.3) and not goal_events
screen.type_text = typing
assert tools._last["items"][1].name == "Message" and not tools._request["stopped"]()  # the brain's own turn isn't stopped by that
# Gemini: overloaded, it is asked again; no JSON, again; its quota used up, the goal stands still, says so without the brain, and goes on later
said_lines[:] = []
told, g = begin(RuntimeError("all models are busy"), plan(text="Go"), RuntimeError("Sab 5 keys ki aaj ki free had poori ho gayi"), answers=[["yes sir"]])
assert settled(g)["status"] == "quota" and g["round"] == 1 and not goal_events and "goal ruk gaya" in said_lines[-1] and "free had poori" in g["report"]
plans[:] = [plan("done", proof="yes sir")]
tools.goal(action="go_on")
assert settled(g)["status"] == "done" and g["round"] == 1 and "yes sir" in prompts[-1]
goal.decide = lambda prompt, schema: "{oops"
assert settled(begin()[1])["status"] == "asks" and "no usable judgement" in goal_events[0]
goal.decide = decide
# its window closed, or another app's since a restart of the PC: the user is told, and it goes on only in a field that is named anew
told, g = begin(plan(text="Go"))
shut.add(7)
assert settled(g)["status"] == "asks" and "has been closed" in goal_events[0] and "its window is closed" in tools.goal(action="go_on")
shut.clear()
room["app"] = "Notepad"
assert "its window is closed" in tools.goal(action="go_on")
room["app"], plans[:] = "Chrome Beta", [plan("done", proof="how can I help")]
room["lines"] = ["Hello, how can I help?"]
assert "goes on" in tools.goal(action="go_on", target="1") and settled(g)["status"] == "done"
# an app the user keeps from JARVIS is neither read nor written in
core.settings.update(computer_scope="except", computer_apps="chrome beta")
assert "does not allow computer use" in tools.goal(action="start", task="a", done_when="b", target="1")
core.settings["computer_scope"] = "all"
# closed with JARVIS: at the next start the user is asked, and nothing goes on by itself
goal.busy = lambda: True
told, g = begin(plan(text="Go"))
g["_stop"].set(), goal._goals.clear(), goal._load()
goal.wake()
back = goal._goals[g["id"]]
assert back["status"] == "stopped" and len(goal_events) == 1 and "was under way when JARVIS was closed" in goal_events[0] and len(goal._goals) > 9
goal.busy = lambda: False
# in two parts side by side the field is found in its own one, also when its width or name changed; alone by its name; none: nothing is typed
two_sides = [uia.Control("field", "Prompt", "", (0, 800, 400, 840), part='left part'), uia.Control("field", "Prompt", "", (500, 800, 900, 840), part='right, narrow part "Agent"'),
             uia.Control("field", "Search", "", (500, 900, 900, 940), part='right, narrow part "Agent"')]
assert goal._field({"field": "Prompt", "part": 'right, wide part "New"'}, two_sides) is two_sides[1] and goal._field({"field": "Other", "part": "left part"}, two_sides) is two_sides[0]
assert goal._field({"field": "Prompt", "part": ""}, two_sides[1:]) is two_sides[1]
try:
    goal._field({"field": "Other", "part": "left part"}, two_sides[1:])
    raise AssertionError("expected no field")
except LookupError as e:
    assert str(e).startswith("nothing was typed")
for n, fn in goal_before[0].items():
    setattr(uia, n, fn)
_, presence.idle, screen.put_pointer, core.event, core.settings["mode"] = goal_before
approve[0], screen.press = False, plain_press
for n, fn in [*real_screen.items()]:
    setattr(screen, n, fn)
for n, fn in real_uia.items():
    setattr(uia, n, fn)
tools.overlay, tools.vision, tools._hands["at"], tools.SETTLE, tools.LATE, asked[:] = real_overlay, real_vision, None, real_settle, real_late, []
# the PC's volume: read before and after, so a full one isn't "raised"; a muted PC asked for more sound is unmuted
pc, real_sound = [100, False], (sound.read, sound.write)
sound.read = lambda: tuple(pc)
sound.write = lambda percent=None, muted=None: pc.__setitem__(slice(None), [pc[0] if percent is None else percent, pc[1] if muted is None else muted])
assert tools.volume() == "The PC volume is 100%, not muted."
assert tools.volume(to="+10").startswith("Nothing changed: the PC volume was already 100%, not muted. That is the highest") and pc == [100, False]
assert tools.volume(to="40%") == "The PC volume was 100%; it is now 40%." and tools.volume(to="- 15") == "The PC volume was 40%; it is now 25%."
assert tools.volume(to="Mute") == "The PC volume was 25%; it is now 25% and muted." and tools.volume(to="mute").startswith("Nothing changed")
assert tools.volume(to="+10") == "The PC volume was 25% and muted; it is now 35%." and tools.volume(to="-90").endswith("it is now 0%.")
assert tools.volume(to="full").startswith("Error")
sound.read, sound.write = real_sound
# the desktop helpers themselves: a control by its whole name, or the only one containing the words; a window by title and app name
items = [uia.Control("button", "Send", "", (0, 0, 9, 9)), uia.Control("button", "Send later", "", (0, 0, 9, 9)), uia.Control("link", "Help", "", (0, 0, 9, 9))]
names = lambda found: [c.name for c in found]
assert names(uia.find(items, "send")) == ["Send"] and names(uia.find(items, "hel")) == ["Help"] and uia.find(items, "nothing") == [] == uia.find(items, "")
assert names(uia.find(items[1:] + [uia.Control("button", "Send later too", "", (0, 0, 9, 9))], "send la")) == ["Send later", "Send later too"]
assert uia.find([uia.Control("button", "Unmute (m)", "", (0, 0, 9, 9))], "mute") == []  # the opposite of what was asked
assert names(uia.find(items, '"Send later"')) == ["Send later"]  # quoted, the way the model copies a name from the list
# a row, its cell and the group in it under one name are one thing; the button in a group of its name is the one to press
nest = [uia.Control("item", "Amna 6:08 pm", "", (0, 0, 300, 60)), uia.Control("item", "Amna 6:08 pm", "", (0, 1, 300, 59)), uia.Control("group", "Attach", "", (0, 100, 40, 140)),
        uia.Control("button", "Attach", "", (2, 102, 38, 138)), uia.Control("item", "Amna 6:08 pm", "", (400, 0, 700, 60))]
assert [(c.kind, c.rect[0]) for c in uia._distinct(nest)] == [("item", 0), ("item", 400), ("button", 2)]
two = [uia.Window(1, "Inbox - Mail", "Chrome"), uia.Window(2, "Inbox - Mail", "Chrome Beta")]
real_windows, uia.windows = uia.windows, lambda own=None: two
assert uia.find_window("Chrome Beta").hwnd == 2 and uia.find_window("chrome").hwnd == 1 and uia.find_window("excel") is None
assert uia.find_window("mail chrome beta", every=True).hwnd == 2 and uia.find_window("mail calendar", every=True) is None
uia.windows = real_windows

# YouTube: words find the top match, a link is used as it is; play opens the user's own browser and profile (Settings), else
# Windows' default browser; a download reports back as an event when it ends, shows its progress, and can be cancelled
opened, real_yt, real_startfile, real_browsers, real_popen = [], tools._yt_search, os.startfile, tools.browsers, tools.subprocess.Popen
tools._yt_search = lambda query, count: [{"id": "abc123", "title": "Naat", "channel": "Ch", "duration": 3725}][:count]
os.startfile = lambda item, arguments="": opened.append(("default", item))
tools.browsers = lambda: {"Chrome": ("C:/c/chrome.exe", {}), "Chrome Beta": ("C:/cb/chrome.exe", {"Default": "Mr · Mr Hidden"})}
assert [tools._place(u)[0] for u in ("https://www.site.org/a/", "http://en.site.org", "m.site.org", "x.org", "mail.site.org", "www.org")] == [
    "site.org", "site.org", "site.org", "x.org", "mail.site.org", "www.org"] and tools._place("https://www.site.org/a/")[1] == "a"
# a stand-in browser: windows of [title, address] tabs; [hwnd, app, tabs, which one shows, the name on its profile button]
bro, real_web, real_press = [], {n: getattr(uia, n) for n in ("windows", "pid", "tabs", "choose", "address", "address_bar", "activate", "in_front", "account", "close_tab")}, screen.press
box, sites = {"front": None, "typed": "", "bar": True}, {"youtube.com": "YouTube", "example.com": "Example Domain", "google.com": "x - Google Search", "chat.site.com": "Chat"}


def start_browser(args):
    opened.append(args)
    url = next((a for a in args[1:] if a.startswith("http")), "")
    page = [sites.get(tools._place(url)[0], "New Tab"), "/".join(tools._place(url)).rstrip("/")]
    if url and bro:  # what Chrome does: a link goes to the window used last, no link makes a new window
        win = next((b for b in bro if b[0] == box["front"]), bro[0])
        win[2].append(page)
        win[3] = len(win[2]) - 1
    else:
        bro.append([100 + len(bro), {"cb": "Chrome Beta", "c": "Chrome"}[Path(args[0]).parent.name], [page], 0, ""])


def address_bar(h, put=None):
    if put and box["bar"]:
        box["typed"] = put + box.pop("completed", "")
    return box["typed"] if box["bar"] else ""


def press_enter(combo):
    if combo == "delete":
        box["typed"] = box["typed"].removesuffix("/old")
    if combo != "enter":
        return
    win = next(b for b in bro if b[0] == box["front"])
    win[2][win[3]] = [sites[tools._place(box["typed"])[0]] + " 2", "/".join(tools._place(box["typed"]))]


win_of = lambda h: next(b for b in bro if b[0] == h)
uia.windows = lambda own=None: [uia.Window(b[0], b[2][b[3]][0], b[1]) for b in bro]
def close_tab(h, tab):
    win_of(h)[2].pop(tab.element[1])
    win_of(h)[3] = 0
    return True


uia.close_tab, uia.pid, uia.account, uia.in_front = close_tab, lambda h: h, lambda h: win_of(h)[4], lambda h: box["front"] == h
uia.tabs = lambda h: [uia.Tab(t[0], i == win_of(h)[3], (h, i)) for i, t in enumerate(win_of(h)[2])]
uia.choose = lambda tab: win_of(tab.element[0]).__setitem__(3, tab.element[1]) or True
uia.address, uia.address_bar = lambda h, wait=0, title="": "https://www." + win_of(h)[2][win_of(h)[3]][1], address_bar
uia.activate, screen.press = lambda h: box.update(front=h) or True, press_enter
tools.subprocess.Popen = start_browser
core.settings["browser"], core.settings["browser_profile"] = "Chrome Beta", "Default"
# closed: it is started, with the profile from Settings; open: its window and the site's tab are used, and no window is ever added
assert tools.open_chrome(url_or_search="example.com") == "Opened in Chrome Beta, in a new window, since it was not open: https://example.com"
assert opened.pop() == ["C:/cb/chrome.exe", "--profile-directory=Default", "https://example.com"] and len(bro) == 1
assert tools.open_chrome().startswith("Chrome Beta was already open") and tools.open_item(target="Google Chrome Beta").startswith("Chrome Beta was already")
assert tools.open_item(target="chrome").startswith("Chrome Beta was already open") and not opened  # plain Chrome: the edition in Settings
# a browser the user names for one request: found among those installed now, and Settings stay; plain "Chrome" is still theirs
real_list, tools.browsers = tools.browsers, lambda: {"Chrome": ("C:/c/chrome.exe", {}), "Chrome Beta": ("C:/cb/chrome.exe", {}), "Edge": ("C:/e/msedge.exe", {})}
for said_name, found in (("normal Chrome", "Chrome"), ("Google Chrome", "Chrome"), ("my google chrome browser", "Chrome"), ("simple chrome browser", "Chrome"), ("Chrome", "Chrome Beta"), ("chrome beta", "Chrome Beta"),
                         ("Microsoft Edge", "Edge"), ("Firefox", None), ("Brave", None)):
    assert tools._browser_named(said_name) == found, said_name
told = tools.open_chrome(url_or_search="example.com", browser="Firefox")
assert told.startswith("Error: nothing was opened. 'Firefox' is not on this PC. Its browsers: Chrome, Chrome Beta, Edge") and not opened
shown_in, real_show, tools._show = [], tools._show, lambda url="", tab="", name=None, new=False, profile="": shown_in.append((url, name, profile)) or "ok"
tools.open_chrome(url_or_search="example.com", browser="normal Chrome"), tools.open_chrome(url_or_search="example.com"), tools.open_chrome(browser="Edge")
assert "'Opera' is not on this PC" in tools.youtube(action="play", query="koi naat", browser="Opera")
tools.youtube(action="play", query="youtube", browser="Edge")
assert shown_in == [("https://example.com", "Chrome", ""), ("https://example.com", None, ""), ("", "Edge", ""), ("https://www.youtube.com", "Edge", "")], shown_in
# a profile by the name the user says: in the browser named, or, when no edition was named, in the only one that has it; else the user is asked
tools.browsers = lambda: {"Chrome": ("C:/c/chrome.exe", {"Default": "Amna · Amna Khan", "Profile 2": "Office · Amna Work", "Profile 3": "Ali"}),
                          "Chrome Beta": ("C:/cb/chrome.exe", {"Default": "Alina · Alina Shah", "Profile 1": "Office", "Profile 2": "Office"})}
for said_name, said_profile, where in (("normal Chrome", "Amna Khan", ("Chrome", "Default")), ("Chrome", "alina profile", ("Chrome Beta", "Default")), ("", "Ali", ("Chrome", "Profile 3")),
                                       ("Google Chrome", "Ali", ("Chrome", "Profile 3")), ("Chrome", "Khan", ("Chrome", "Default")), ("", "", (None, "")), ("Edge", "", None),
                                       ("Chrome Beta", "profile 2", ("Chrome Beta", "Profile 2"))):
    assert tools._where(said_name, said_profile) == ((*where, "") if where else (None, "", tools._not_here("Edge"))), (said_name, said_profile)
told = tools.open_chrome(browser="Chrome Beta", profile="office")
assert "Several profiles of Chrome Beta fit 'office': Office (Profile 1), Office (Profile 2). But Chrome has Office · Amna Work (Profile 2)." in told and "asking which one they mean" in told
tools.hear("koi naat Amna profile mein")
told = tools.youtube(action="play", query="koi naat", browser="Chrome Beta", profile="Amna")
assert told.startswith("Error: nothing was opened. Chrome Beta has no profile 'Amna'. Its profiles: Alina · Alina Shah (Default), ") and "But Chrome has Amna" in told
assert "which profile do they mean" in tools.open_chrome(url_or_search="example.com") and "which profile" in tools.open_chrome(browser="Chrome", profile="Ali")  # not another one instead
assert not tools.youtube(action="downloads").startswith("Error")
assert tools._where("normal Chrome", "Amnah")[2] and tools._where("normal Chrome", "Amna Khan") == ("Chrome", "Default", "")  # a name that sounds the same is fine
tools.hear("naya kaam")
shown_in.clear(), tools.open_chrome(url_or_search="example.com", browser="Google Chrome", profile="Amna Khan"), tools.open_chrome(url_or_search="example.com", profile="Default")
assert shown_in == [("https://example.com", "Chrome", "Default"), ("https://example.com", None, "")]
# the edition of Chrome in the user's own words holds when the call leaves it out, in any of their scripts; two of them, or none, say nothing
for words, called, found in (("Google Chrome mein kholo", "", "Chrome"), ("گوگل کروم میں کھولو", "Chrome", "Chrome"), ("नॉर्मल क्रोम में खोलो", "", "Chrome"), ("کروم بیٹا میں کھولو", "", "Chrome Beta"),
                             ("Google Chrome Beta mein", "", "Chrome Beta"), ("Chrome mein kholo", "", None), ("normal Chrome ya Chrome Beta?", "", None), ("Google Chrome mein", "Chrome Beta", "Chrome Beta")):
    tools.hear(words)
    assert tools._where(called, "")[0] == found, words
tools.hear("")
tools._show, tools.browsers = real_show, real_list
assert core.settings["browser"] == "Chrome Beta"
plays = {"now": ("Playing", "Naat"), "asked": []}  # what Windows would say plays


def player(do="", title=""):
    plays["asked"].append(do)
    was = plays["now"]
    if do in plays.get("takes", ()):
        plays["now"] = ("Paused" if do == "pause" else "Playing", was[1] + (" 2" if do == "next" else ""))
    return was, plays["now"]


real_player, tools.sound.player, real_start, tools.START, real_front, uia.front = tools.sound.player, player, tools.START, 0.5, uia.front, lambda: uia.windows()[0]
told = tools.youtube(action="play", query="koi achhi naat")
assert told.endswith("It plays now.")
assert told.startswith("Video: Naat · Ch · 1:02:05 · https://www.youtube.com/watch?v=abc123\nOpened in Chrome Beta, in a new tab of the window that was already open")
assert len(bro) == 1 and "Tabs open now: Example Domain; YouTube (showing)" in told and len(opened) == 1
# the next video gets a tab of its own: what the user has open on YouTube stays (16 Dec: a song took the place of their lecture)
told = tools.youtube(action="play", query="yeh chalao https://www.youtube.com/watch?v=xyz&t=5")
assert "in a new tab of the window that was already open" in told and [t[1] for t in bro[0][2]] == ["example.com", "youtube.com/watch?v=abc123", "youtube.com/watch?v=xyz&t=5"]
opened.pop(), bro[0][2].pop(), uia.choose(uia.tabs(100)[0])
# another page of a site that is open goes into its tab; what the browser adds to the link from its history is taken off before Enter
box["completed"] = "/old"
told = tools.open_chrome(url_or_search="https://www.youtube.com/feed", tab="YouTube")
assert "in that same tab, which shows \"YouTube 2\" now" in told and bro[0][2][1][1] == "youtube.com/feed" and len(opened) == 1 and len(bro[0][2]) == 2
uia.choose(uia.tabs(100)[0])
assert tools.open_chrome(url_or_search="https://www.youtube.com/") == "youtube.com was already open in Chrome Beta: its tab is in front now, nothing new was opened."
assert bro[0][3] == 1 and bro[0][2][1][0] == "YouTube 2"  # only shown: what the tab had stays
# opened, but the browser keeps the video still: its big Play button is pressed, and only what plays is told to play; a muted one is
# known by its seek bar, since Windows doesn't list it
plays["now"], page = ("", ""), {"pressed": 0, "bar": iter(["0:00"] * 99)}


def page_part(h, name, press=False):
    if name == "ytp-progress-bar":
        return next(page["bar"])
    page["pressed"] += press
    if page.get("works"):
        plays["now"] = ("Playing", "YouTube 2")
    return "Play"


real_part, uia.page_part, tools.START = uia.page_part, page_part, 1
assert "does NOT play yet" in tools._started() and page["pressed"]
page["works"] = True
assert tools._started() == "It plays now."
plays["now"], page["works"], page["bar"] = ("", ""), False, iter(["9:00", "0:00", "0:01", "0:02"])
assert "its own player is muted" in tools._started()
uia.page_part, plays["now"] = real_part, ("Paused", "YouTube 2")
for do, takes, says in (("pause", (), "It was already Paused"), ("resume", ("resume",), "Playing now"), ("resume", (), "It was already Playing"),
                        ("pause", (), "Error: \"YouTube 2\" is still Playing"), ("pause", ("pause",), "Paused now"), ("playing", (), "Paused: "),
                        ("next", ("next",), "Next one: \"YouTube 2 2\""), ("next", (), "Error: ")):
    plays["takes"] = takes
    assert tools.youtube(action=do).startswith(says), (do, tools.youtube(action="playing"))
plays["now"] = ("", "")
assert "button named Pause" in tools.youtube(action="pause") and "button named Play" in tools.youtube(action="resume")
# two songs at once: the one named is paused by its own tab's button, and the tab that showed comes back; Windows itself knows only one player
kept_bro = [b[:2] + [[t[:] for t in b[2]]] + b[3:] for b in bro]
bro[:] = [[100, "Chrome Beta", [["Lecture", "youtube.com/l"], ["Song one - YouTube", "youtube.com/1"], ["Song two - YouTube", "youtube.com/2"], ["Notes", "x.org"]], 0, ""]]
runs = {"Song one - YouTube": True, "Song two - YouTube": True}
bro_tabs, uia.tabs = uia.tabs, lambda h: [uia.Tab(t.title, t.selected, t.element, runs.get(t.title, False)) for t in bro_tabs(h)]


def player_button(h, name, press=False):
    here = win_of(h)[2][win_of(h)[3]][0]
    if name != "ytp-play-button" or here not in runs:
        return ""
    said = "Pause (k)" if runs[here] else "Play (k)"
    runs[here] ^= press and not runs.get("deaf")
    return said


uia.page_part = player_button
assert tools.youtube(action="pause", query="song two") == 'Paused now: "Song two - YouTube". Still playing: "Song one - YouTube".' and bro[0][3] == 0
assert runs == {"Song one - YouTube": True, "Song two - YouTube": False}
assert tools.youtube(action="pause", query="song two").startswith("It was already paused") and tools.youtube(action="resume", query="song two").startswith("Playing now")
told = tools.youtube(action="pause", query="song")
assert "Several tabs fit 'song'" in told and "Tabs that play sound: Song one - YouTube (plays sound)" in told and all(runs.values())
assert "No open tab has 'film'" in tools.youtube(action="pause", query="film")
plays["now"], plays["takes"] = ("Playing", "Song one"), ("pause",)
assert tools.youtube(action="pause") == 'Paused now: "Song one". Other tabs that play sound: "Song two - YouTube".'
runs["deaf"] = True
assert "did not take the order" in tools.youtube(action="pause", query="song one") and bro[0][3] == 0
assert tools._tab_line("Song one", True, True) == "Song one (showing) (plays sound)"
# the same title twice, in one window or two: the one that plays is paused, or closed, without a question
bro[:] = [[100, "Chrome Beta", [["Gana - YouTube", "youtube.com/a"], ["Gana - YouTube", "youtube.com/b"], ["Notes", "x.org"]], 2, ""]]
twins = {"youtube.com/a": False, "youtube.com/b": True}
uia.tabs = lambda h: [uia.Tab(t.title, t.selected, t.element, twins.get(win_of(h)[2][t.element[1]][1], False)) for t in bro_tabs(h)]


def twin_button(h, name, press=False):
    here = win_of(h)[2][win_of(h)[3]][1]
    if name != "ytp-play-button" or here not in twins:
        return ""
    said = "Pause (k)" if twins[here] else "Play (k)"
    twins[here] ^= press
    return said


uia.page_part = twin_button
assert tools.youtube(action="pause", query="gana").startswith('Paused now: "Gana - YouTube"') and not any(twins.values())
twins["youtube.com/b"], saved_mode, core.settings["mode"] = True, core.settings["mode"], "none"
assert tools._close_tab("gana").startswith('Closed the tab "Gana - YouTube".') and [t[1] for t in bro[0][2]] == ["youtube.com/a", "x.org"]
core.settings["mode"] = saved_mode
uia.tabs, uia.page_part, bro[:] = bro_tabs, real_part, kept_bro
tools.sound.player, tools.START, uia.front = real_player, real_start, real_front
assert tools.youtube(action="play", query="YouTube").startswith("youtube.com was already open") and bro[0][2][1][0] == "YouTube 2"  # the site, no video
# a tab of another site that merely has the word in its title is put back; a site whose title has another name is found by `tab`
bro[0][2] += [["how to use example - Videos", "videos.com/7"], ["(3) Inbox - Messenger", "chat.site.com/inbox"]]
bro[0][2][0] = ["Nothing", "nothing.org"]
uia.choose(uia.tabs(100)[1])
assert "in a new tab of the window that was already open" in tools.open_chrome(url_or_search="example.com") and bro[0][2][-1][1] == "example.com"
uia.choose(uia.tabs(100)[1])
assert "already open in Chrome Beta: its tab is in front" in tools.open_chrome(url_or_search="chat.site.com", tab="messenger") and bro[0][3] == 3
count = len(bro[0][2])  # asked for a new tab: a new one, though the site is open
assert "in a new tab of the window" in tools.open_chrome(url_or_search="example.com", new_tab=True) and len(bro[0][2]) == count + 1
# an empty tab is used rather than left behind; a window of another profile isn't the user's; JARVIS's own Chrome isn't either
real_address, uia.address = uia.address, lambda h, wait=0, title="": "chrome://newtab/" if win_of(h)[2][win_of(h)[3]][1] == "" else real_address(h)
bro[0][2], bro[0][3] = [["New Tab", ""]], 0
assert "in the empty tab of the Chrome Beta window" in tools.open_chrome(url_or_search="example.com") and len(bro[0][2]) == 1
box.update(bar=False, typed="")  # the address bar can't be reached: nothing is typed into the page, a new tab it is
assert "in a new tab of the window" in tools.open_chrome(url_or_search="https://example.com/page") and box["typed"] == "" and len(bro[0][2]) == 2
box["bar"] = True
# the tab that shows counts by its title when its page can't be read, and with no tab to be read nothing is opened twice (15 Dec: a second WhatsApp)
kept_address, uia.address, bro[0][2], bro[0][3] = uia.address, lambda h, wait=0, title="": "", [["Chat Business", "chat.site.com"]], 0
assert "already open" in tools.open_chrome(url_or_search="https://chat.site.com", tab="chat") and len(bro[0][2]) == 1
kept_tabs, uia.tabs, bro[0][2][0][0], launches = uia.tabs, lambda h: [], "Film - Google Chrome", len(opened)
assert "its tabs can't be read now" in tools.open_chrome(url_or_search="https://chat.site.com", tab="chat") and len(opened) == launches
uia.address, uia.tabs, bro[0][2] = kept_address, kept_tabs, [["Example Domain", "example.com"], ["Example Domain", "example.com/page"]]
bro.insert(0, [55, "Chrome Beta", [["Example Domain", "example.com"]], 0, "Office"])
tools.browsers = lambda: {"Chrome": ("C:/c/chrome.exe", {}), "Chrome Beta": ("C:/cb/chrome.exe", {"Default": "Mr · Mr Hidden", "Profile 1": "Office"})}
assert [w.hwnd for w in tools._browser_windows("Chrome Beta", tools.browsers()["Chrome Beta"][1])] == [100]
# a profile the user names: only the window that shows its name is used; else the browser opens one with that profile, and the result says so
office = "Chrome Beta (profile Office)"
assert tools._show("https://example.com", name="Chrome Beta", profile="Profile 1") == f"example.com was already open in {office}: its tab is in front now, nothing new was opened."
assert box["front"] == 55 and tools._show(name="Chrome Beta", profile="Profile 1").startswith(f"{office} was already open")
bro[0][4], launches = "", len(opened)
assert tools._show("https://example.com", name="Chrome Beta", profile="Profile 1").startswith(f"Opened in {office}, in a new tab")
assert opened[launches:] == [["C:/cb/chrome.exe", "--profile-directory=Profile 1", "https://example.com"]]
bro[0][2].pop(), opened.pop()
bro[0][3], bro[0][4] = 0, "Office"
tools._own_chrome.add(100)
assert [w.hwnd for w in tools._browser_windows("Chrome Beta", {})] == [55]
tools._own_chrome.clear()
# computer: windows lists the tabs, and switch finds a tab behind the one that shows
bro[:] = [[7, "Chrome Beta", [["Example Domain", "example.com"], ["(3) Inbox - Messenger", "chat.site.com"]], 0, ""]]
assert tools.computer(action="windows") == "Example Domain (Chrome Beta) · tabs: Example Domain (showing); (3) Inbox - Messenger"
real_look, tools._look = tools._look, lambda: "the list"
assert tools.computer(action="switch", target="messenger tab") == "Switched to (3) Inbox - Messenger (Chrome Beta).\nthe list" and bro[0][3] == 1
# close: the one tab named, not the window that is titled like it; two that fit, none; in full screen the tabs are hidden, so nothing
bro[0][2].append(["Example Domain two", "example.com/2"])
assert "several tabs fit, none was closed" in tools.computer(action="close", target="example") and len(bro[0][2]) == 3
assert [t.title for _, t in tools._tabs_named("example domain")] == ["Example Domain"]  # its whole title names one
assert tools.computer(action="close", target="messenger tab") == tools.NO and len(bro[0][2]) == 3  # the mode in Settings is kept to
old_mode, core.settings["mode"] = core.settings["mode"], "none"
told = tools.computer(action="close", target="messenger tab")
core.settings["mode"] = old_mode
assert told == 'Closed the tab "(3) Inbox - Messenger". Tabs open in that window now: Example Domain (showing); Example Domain two'
real_tabs, uia.tabs, bro[0][2][0][0] = uia.tabs, lambda h: [], "Film - Google Chrome"
assert "is in full screen" in tools.computer(action="close", target="film") and len(bro[0][2]) == 2
uia.tabs = real_tabs
# a command neither starts nor ends the user's browser
for command in ("Start-Process chrome", 'Stop-Process -Name "chrome"', "Get-Process msedge | Stop-Process -Force", "taskkill /im brave.exe"):
    assert tools.run_command(command).startswith("Error: not run."), command
for command in ("[System.Windows.Forms.SendKeys]::SendWait('^v')", "python -c 'import pyautogui'", "(New-Object -ComObject wscript.shell).SendKeys('x')"):
    assert "Keys, text and clicks go through computer" in tools.run_command(command), command  # it got round the checks this way on 15 Dec
assert not tools.BROWSER_COMMAND.search("Get-Process chrome | select StartTime") and not tools.BROWSER_COMMAND.search("Start-Process notepad")
# the profile chooser and a site's app window aren't the browser: it is started, with the profile used last
bro[:], opened[:] = [[7, "Chrome Beta", [["Google Chrome", "profile-picker"]], 0, ""]], []
uia.tabs, real_profiles, tools._profiles = lambda h: [] if h == 7 else real_tabs(h), tools._profiles, lambda name: {"last_used": "Profile 9"}
core.settings["browser_profile"] = ""
assert tools.open_chrome().startswith("Opened in Chrome Beta, in a new window") and opened == [["C:/cb/chrome.exe", "--profile-directory=Profile 9"]]
uia.tabs, tools._profiles = real_tabs, real_profiles
tools._look, bro[:], opened[:] = real_look, [], []
core.settings["browser"], core.settings["browser_profile"] = "", ""  # nothing chosen: Chrome, its own last profile
assert "https://www.google.com/search?q=--kill-switch" in tools.open_chrome(url_or_search="--kill-switch")  # never a flag
tools.browsers = lambda: {}
assert tools.open_chrome(url_or_search="example.com") == "Opened in the default browser: https://example.com"
assert opened == [["C:/c/chrome.exe", "https://www.google.com/search?q=--kill-switch"], ("default", "https://example.com")], opened
for n, fn in real_web.items():
    setattr(uia, n, fn)
screen.press = real_press
assert tools.youtube(action="play", query=" ").startswith("Error") and tools.youtube(action="dance", query="x").startswith("Error")
tools._yt_search = lambda query, count: []
assert tools.youtube(action="search", query="zzz").startswith("Nothing found") and tools.youtube(action="play", query="zzz").startswith("Error")
os.startfile, tools._yt_search, tools.browsers, tools.subprocess.Popen = real_startfile, real_yt, real_browsers, real_popen
import yt_dlp
film = core.DOWNLOADS / "Film.f616.mp4"
class FakeYDL:
    def __init__(self, options):
        self.options = options
    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: None
    def extract_info(self, url, download):
        for done in (30, 60, 90):
            for hook in self.options["progress_hooks"]:
                hook({"status": "downloading", "downloaded_bytes": done, "total_bytes_estimate": 100, "filename": str(film),
                      "info_dict": {"title": "Film"}})
            progress.append(tools._job_line(len(tools._jobs), tools._jobs[len(tools._jobs)]))
        return {"title": "Naat"}
    def prepare_filename(self, info):
        return str(core.DOWNLOADS / "Naat.webm")
def no_video(options):
    raise RuntimeError("Video unavailable")
def start(url):
    tools._jobs[len(tools._jobs) + 1] = {"title": url, "files": set(), "done": 0, "total": 0, "state": "downloading", "stop": threading.Event()}
    return len(tools._jobs)
events, progress, real_event, real_ydl = [], [], core.event, yt_dlp.YoutubeDL
core.event, yt_dlp.YoutubeDL = events.append, FakeYDL
tools._yt_download("https://youtu.be/xyz", True, start("https://youtu.be/xyz"))
assert progress[1] == "#1 'Film': downloading file 1 (video and audio come as separate files), 60% of 0 MB"  # an estimate counts too
yt_dlp.YoutubeDL = no_video
tools._yt_download("https://youtu.be/gone", False, start("https://youtu.be/gone"))
assert events == [f"Download #1 finished: 'Naat' is saved as {core.DOWNLOADS / ('Naat.mp3' if shutil.which('ffmpeg') else 'Naat.webm')}",
                  "Download #2 failed (https://youtu.be/gone): Video unavailable"]
assert tools.youtube(action="downloads").startswith("#1 'Film': finished") and "#2 'https://youtu.be/gone': failed" in tools.youtube(action="downloads")
# cancel: the download stops at its next piece and its unfinished files go, a finished file of the same name stays
yt_dlp.YoutubeDL, events[:] = FakeYDL, []
for leftover in (".part", ".ytdl", ".part-Frag3"):
    (core.DOWNLOADS / f"Film.f616.mp4{leftover}").write_bytes(b"x")
(core.DOWNLOADS / "Film.mp4").write_bytes(b"done before")
n = start("https://youtu.be/film")
assert tools.youtube(action="cancel", query=f"#{n}") == f"Cancelling: #{n}."
tools._yt_download("https://youtu.be/film", False, n)
assert sorted(p.name for p in core.DOWNLOADS.glob("Film*")) == ["Film.mp4"] and not events
assert tools.youtube(action="downloads").endswith(f"#{n} 'https://youtu.be/film': cancelled, its unfinished files deleted")
assert tools.youtube(action="cancel").startswith("Error: no running download")
one, two = start("Pehli film"), start("Doosri film")  # two at once: never both for an order that names none
assert "Ask which one" in tools.youtube(action="cancel") and not tools._jobs[one]["stop"].is_set() and not tools._jobs[two]["stop"].is_set()
assert tools.youtube(action="cancel", query="doosri") == f"Cancelling: #{two}." and not tools._jobs[one]["stop"].is_set()
assert tools.youtube(action="cancel", query="all").count("#") == 2 and tools._jobs[one]["stop"].is_set()
del tools._jobs[one], tools._jobs[two]
(core.DOWNLOADS / "Film.mp4").unlink()
core.event, yt_dlp.YoutubeDL = real_event, real_ydl

# web search, in the background through Tavily: its short answer, then the top results
tavily_calls, real_tavily = [], tools._tavily
def fake_tavily(path, body):
    tavily_calls.append((path, body))
    if path == "/search":
        return {"answer": "Python 3.15 is the latest.", "results": [{"title": "Python Releases", "url": "https://www.python.org/downloads/", "content": "Python 3.15.1 Dec 2026"}]}
    return {"results": [{"url": body["urls"][0], "raw_content": "\n".join(f"line {n}" for n in range(1, 201))}], "failed_results": []}
tools._tavily = fake_tavily
assert tools.web_search(query="latest python") == ("Search service's summary (secondary; check it against the sources): Python 3.15 is the latest.\n\n"
                                                   "[1] Python Releases - https://www.python.org/downloads/\nPython 3.15.1 Dec 2026" + tools.VERIFY)
assert tavily_calls == [("/search", {"query": "latest python", "max_results": 5, "include_answer": True})]
# filters: a period, one website (a URL given as site keeps only its domain), a deeper search; bad values are refused before any request
tavily_calls[:] = []
tools.web_search(query="release notes", recent="Week", site="https://docs.example.org/en/latest/", thorough=True)
assert tavily_calls == [("/search", {"query": "release notes", "max_results": 5, "include_answer": True, "time_range": "week",
                                     "include_domains": ["docs.example.org"], "search_depth": "advanced", "chunks_per_source": 3})]
assert tools.web_search(query="x", recent="decade").startswith("Error: recent") and tools.web_search(query="x", site="not a site").startswith("Error: site")
assert len(tavily_calls) == 1
# a dated source shows its date
tools._tavily = lambda path, body: {"results": [{"title": "Notice", "url": "https://example.org/n", "content": "Text.", "published_date": "Wed, 09 Dec 2026 10:00:00 GMT"}]}
assert tools.web_search(query="notice") == "[1] Notice (Wed, 09 Dec 2026 10:00:00 GMT) - https://example.org/n\nText." + tools.VERIFY
tools._tavily = fake_tavily
# a whole page (docs) through read_file: clean text in pages of 150 lines, one request for both pages
assert "line 150\n[lines 1-150 of 200]" in tools.read_file(file="https://docs.python.org/3/whatsnew/")
assert tools.read_file(file="https://docs.python.org/3/whatsnew/", start_line=151).endswith("line 200\n[lines 151-200 of 200]") and len(tavily_calls) == 2
tools._tavily = lambda path, body: {"results": [], "failed_results": [{"url": body["urls"][0], "error": "blocked"}]}
assert "couldn't be read (blocked)" in tools.read_file(file="https://example.com/locked")
core.settings["search"] = False
assert "switched off" in tools.read_file(file="https://example.com/other")
core.settings["search"] = True
# the key: sent as a Bearer token; a used-up key (432) falls back to Tavily's keyless mode; a bad request doesn't retry
import urllib.error
sent_headers, replies, real_urlopen = [], [], tools.urllib.request.urlopen
class Reply(io.BytesIO):
    status = 200
    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: None
def fake_urlopen(request, timeout):
    sent_headers.append({k.lower(): v for k, v in request.header_items()})
    code = replies.pop(0)
    if code != 200:
        raise urllib.error.HTTPError(request.full_url, code, "x", {}, io.BytesIO(b'{"detail": "limit"}'))
    return Reply(b'{"results": []}')
tools.urllib.request.urlopen, real_key = fake_urlopen, os.environ.get("TAVILY_API_KEY")
os.environ["TAVILY_API_KEY"], replies[:] = "tvly-test", [432, 200]
assert real_tavily("/search", {"query": "x"}) == {"results": []}
assert sent_headers[0]["authorization"] == "Bearer tvly-test" and sent_headers[1]["x-tavily-access-mode"] == "keyless" and "authorization" not in sent_headers[1]
replies[:], sent_headers[:] = [400], []
try:
    real_tavily("/search", {"query": ""})
    raise AssertionError("expected a bad request to fail")
except OSError as e:
    assert "Tavily 400" in str(e) and len(sent_headers) == 1
del os.environ["TAVILY_API_KEY"]
replies[:], sent_headers[:] = [200], []
real_tavily("/search", {"query": "x"})  # no key at all: keyless straight away
assert "authorization" not in sent_headers[0] and sent_headers[0]["x-tavily-access-mode"] == "keyless"
tools.urllib.request.urlopen = real_urlopen
if real_key is not None:
    os.environ["TAVILY_API_KEY"] = real_key

# Tavily down: Gemini's own Google Search (paid keys) answers, with its sources once each
def tavily_down(path, body):
    raise OSError("Tavily 503")
tools._tavily = tavily_down
a = Agent()
web = lambda title, domain: SimpleNamespace(web=SimpleNamespace(title=title, domain=domain))
a._call = lambda contents, label, chat=False, grounding=False: grounding and SimpleNamespace(text="Peshawar mein aaj 18°C hai. ", candidates=[
    SimpleNamespace(grounding_metadata=SimpleNamespace(grounding_chunks=[web("weather.com", "weather.com"), web("weather.com", "weather.com"), web("BBC", "bbc.com")]))])
assert tools.web_search(query="Peshawar weather") == "Peshawar mein aaj 18°C hai.\nSources:\n- weather.com (weather.com)\n- BBC (bbc.com)"
# free Gemini keys refuse Google Search (a 429 without a retry time): that rests searching on that key for a day, not the chat,
# and the search opens as a Google page in JARVIS's own Chrome
def search_refused(model, contents, config):
    if config.tools and getattr(config.tools[0], "google_search", None):
        raise errors.APIError(429, {"error": {"message": "You exceeded your current quota"}})
    return types.GenerateContentResponse(model_version=model)
a = Agent()
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=search_refused))] * 2
visited, real_browser, real_read = [], tools._browser, tools._read
tools._browser, tools._read = lambda: SimpleNamespace(goto=visited.append, bring_to_front=lambda: None), lambda page: "Google: Peshawar 14°C, cloudy"
assert tools.web_search(query="Peshawar weather") == "Google: Peshawar 14°C, cloudy" and visited == ["https://www.google.com/search?q=Peshawar+weather"]
assert a.resting[(1, "search")] > time.time() + 80000 and a._call("hi", "test").model_version == core.MODELS[0]
tools.web_search(query="dollar rate")  # the next search goes to Chrome at once, without asking Google again
assert visited[-1].endswith("q=dollar+rate") and len(a.resting) == 2
# "search it and keep Chrome open": the user watches it in the Chrome window, Tavily isn't asked
tools._tavily, tavily_calls[:] = fake_tavily, []
assert tools.web_search(query="python 3.15 features", show=True) == "Google: Peshawar 14°C, cloudy" and visited[-1].endswith("q=python+3.15+features") and not tavily_calls
# the same filters in the Chrome window: Google's site: and its time filter
tools.web_search(query="changelog", show=True, recent="month", site="example.org")
assert visited[-1] == "https://www.google.com/search?q=site%3Aexample.org+changelog&tbs=qdr:m" and not tavily_calls
tools._browser, tools._read, tools._tavily = real_browser, real_read, real_tavily

# pictures: web_search images=True lists each with its page, description and link, before the results
pic_url, sent = "https://cdn.example.org/pics/red%20box.png?size=large", []
tools._tavily = lambda path, body: sent.append(body) or {"results": [{"title": "Boxes", "url": "https://example.org/boxes", "content": "About boxes."}],
                                                         "images": [{"url": pic_url, "title": "Red box - Example", "description": "A red square."}, "https://cdn.example.org/plain.jpg"]}
out = tools.web_search(query="red box", images=True)
assert sent[0]["include_images"] and sent[0]["include_image_descriptions"]
assert out.index("[p1] Red box - Example · A red square. · " + pic_url) < out.index("[1] Boxes") and "[p2] ? · not described · https://cdn.example.org/plain.jpg" in out
tools._tavily = real_tavily
# download: only a link that came from a tool result or the user; a picture comes back with what it shows; the real type names the file
from PIL import Image
picture = io.BytesIO()
Image.new("RGB", (640, 480), "red").save(picture, "PNG")
served, real_urlopen, real_vision = {}, tools.urllib.request.urlopen, tools.vision
class Served(io.BytesIO):
    def __init__(self, data, kind):
        super().__init__(data)
        self.headers = SimpleNamespace(get_content_type=lambda: kind)
    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: None
tools.urllib.request.urlopen = lambda request, timeout: Served(*served[request.full_url])
tools.vision = lambda data, question, mime="image/jpeg": "A plain red square."
served[pic_url] = (picture.getvalue(), "image/png")
assert tools.download(url="https://images.example.com/photo-1544005313.jpg").startswith("Error: this link did not appear")  # made up
size_kb = len(picture.getvalue()) // 1024
assert tools.download(url=pic_url) == f"Saved {core.DOWNLOADS / 'red box.png'} (640x480 PNG, {size_kb} KB). It shows: A plain red square."
assert tools.download(url=pic_url, name="actor.jpg").endswith(f"actor.png (640x480 PNG, {size_kb} KB). It shows: A plain red square.")
assert f"{core.DOWNLOADS / 'red box (2).png'}" in tools.download(url=pic_url)  # nothing is overwritten
page, fake, doc = "https://example.org/gallery", "https://example.org/broken.jpg", "https://example.org/files/report"
tools.note_urls(f"links: {page} {fake}, {doc}.")
served |= {page: (b"<html></html>", "text/html"), fake: (b"not a picture", "image/jpeg"), doc: (b"%PDF-1.4 test", "application/pdf")}
assert "opens a web page" in tools.download(url=page) and "not a readable image" in tools.download(url=fake)
assert tools.download(url=doc) == f"Saved {core.DOWNLOADS / 'report.pdf'} (application/pdf, 0.0 MB)."
assert sorted(f.name for f in core.DOWNLOADS.iterdir()) == ["actor.png", "red box (2).png", "red box.png", "report.pdf"]  # no half files left
tools.urllib.request.urlopen, tools.vision = real_urlopen, real_vision

# the brain's view of a turn: an event is marked and answered in Urdu; a gap of an hour or more since the last message is mentioned
seen = []
a = Agent()
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, contents, config: seen.append(contents[-1].parts[0].text) or
    types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text="Ji.")]))])))]
assert a.ask("Download finished: 'Naat' is saved as x.mp3", kind="event")[2] == "ur" and seen[-1].split("] ")[0].endswith(" · event")
for gap, mark in [(5 * 3600, "the user was away 5 hours"), (3 * 86400, "the user was away 3 days"), (600, None)]:
    core.away = gap
    a.ask("Salam Jarvis")
    assert (mark in seen[-1]) if mark else "away" not in seen[-1], seen[-1]
core.last_activity = time.time() - 7200  # chats: every message goes into Chats/<date>.md, and the gap before the user's message is measured
core.transcript("you", "Salam")
core.transcript("jarvis", "Wa alaikum salam")
assert 7190 < core.away < 7300 and "you:** Salam\n\n" in core.conversation.read_text(encoding="utf-8") and core.conversation.stem.startswith(time.strftime("%Y-%m-%d-"))
# past conversations (Feature 06): a transcript each; a new one after ＋ or hours of silence
from jarvis import history
for old_chat in core.CHATS.glob("*.md"):
    old_chat.unlink()
core.conversation = None
core.transcript("you", "pehli baat")
first = core.conversation
core.transcript("step", "list_folder(folder='Desktop') → 3 items")
core.last_activity -= core.GAP + 5
core.transcript("you", "naya din")
second = core.conversation
assert first != second and "naya din" not in first.read_text(encoding="utf-8") and [m[1] for m in history.read(first)] == ["you", "step"]
first.unlink(), second.unlink()
def chat_of(name, *said):
    (core.CHATS / f"{name}.md").write_text("".join(f"**{at} {who}:** {text}\n\n" for at, who, text in said), encoding="utf-8")
chat_of("2026-11-03", ("10:05", "you", "dukan ke board ka rang kya ho"), ("10:06", "jarvis", "Neela rang tay hua."))  # a day file from before: no date in its lines
chat_of("2026-12-01-0900", ("2026-12-01 09:00", "you", "پشاور کی دکان کا کرایہ لکھو"), ("2026-12-01 09:01", "step", "run_command(command='x') → ok"),
        ("2026-12-01 09:02", "jarvis", "Likh diya:\n\n- kiraya 40 hazar\n- tareekh 5"))
chat_of("2026-12-05-2350", ("2026-12-05 23:50", "you", "mausam kaisa hai"), ("2026-12-06 00:10", "jarvis", "Thand hai."))
core.conversation = None
ids = lambda hits: [h["id"] for h in hits]
assert ids(history.listing()) == ["2026-12-05-2350", "2026-12-01-0900", "2026-11-03"] and ids(history.listing("2026-12-06")) == ["2026-12-05-2350"]
assert ids(history.listing(until="2026-11-30")) == ["2026-11-03"]
for wanted in ("Peshawar", "Pishawar kraya", "पेशावर", '"پشاور کی دکان"'):  # any script, any spelling; in quotes word for word
    assert ids(history.search(wanted))[0] == "2026-12-01-0900", wanted
assert history.search("kiraya", who="jarvis")[0]["text"].endswith("- tareekh 5")  # several paragraphs are one message
assert not history.search("board", since="2026-12-01") and ids(history.search("board", until="2026-11-30")) == ["2026-11-03"] and not history.search("helicopter")
core.settings["history"] = False  # so that these calls write no steps of their own
told = tools.history(action="search", words="board rang")
assert "2026-11-03 10:05 you: dukan ke board" in told and "jarvis: Neela rang" in told and "a record of then" in told
assert "Nothing in the past conversations" in tools.history(action="search", words="helicopter") and "words is empty" in tools.history(action="search")
assert "[3 · 2026-12-01 09:02 jarvis] Likh diya" in tools.history(action="open", conversation="2026-12-01-0900", at="3")
assert "there is no conversation" in tools.history(action="open", conversation="../memory") and "nothing is kept" in tools.history(action="open")
assert tools.history(action="list").count("begins:") == 3
history.INDEX.write_bytes(b"broken index, not a database at all" * 50)  # made anew from the files
assert ids(history.search("board")) == ["2026-11-03"]
core.settings["history"] = True
core.transcript("you", "dukan ke board wali baat kya thi")  # the question itself is no find; a new message is found at once
assert "wali baat kya thi" not in history.find("board rang") and len(history.search("board")) == 2
here = core.conversation
# go on with an earlier one: its end is read, and new words go into its file; a day file stays as it is, the words begin a new transcript
told = tools.history(action="resume", conversation="2026-12-01-0900")
assert "kiraya 40 hazar" in told and "do not repeat it" in told
core.transcript("you", "haan aage")
assert core.conversation.stem == "2026-12-01-0900" and history.read(core.conversation)[-1][2] == "haan aage"
day_before = (core.CHATS / "2026-11-03.md").read_bytes()
history.resume("2026-11-03"), core.transcript("you", "aur board")
assert (core.CHATS / "2026-11-03.md").read_bytes() == day_before and core.conversation.stem not in ("2026-11-03", "2026-12-01-0900")
# after a restart the brain has the end of the conversation that goes on; switched off in Settings, nothing of the past goes to it
core.conversation, brain = core.CHATS / "2026-12-01-0900.md", Agent()
assert brain.recall() and "kiraya 40 hazar" in brain.summary and any("haan aage" in r for r in brain.recent) and "# Past conversations" in brain._system()
assert "2026-12-05-2350" in brain._system() and "earlier" not in brain._system().split("The latest past conversations")[0][-50:]
core.settings["history_recall"] = False
assert "2026-12-05-2350" not in brain._system()
core.settings["history_recall"], core.settings["history_search"] = True, False
assert "# Past conversations" not in brain._system() and tools.history not in tools.active() and "looking things up in past conversations" in brain._system()
core.settings["history_search"] = True
# a private talk: in no transcript, not in the log, nothing into the memory; then JARVIS is back where it was
size, log_size, memory_was = core.conversation.stat().st_size, core.LOG.stat().st_size, core.MEMORY.read_text(encoding="utf-8")
core.settings["private"] = True
core.transcript("you", "raaz ki baat nimbu"), core.log("you", "raaz ki baat nimbu")
assert core.conversation.stat().st_size == size and "nimbu" not in core.LOG.read_bytes()[log_size:].decode("utf-8", "replace")
assert "private talk" in tools.memory(action="add", note="nimbu pasand hai") and core.MEMORY.read_text(encoding="utf-8") == memory_was and "private talk" in brain._system()
core.settings["private"] = False
keeper = main.Api.__new__(main.Api)
keeper.__dict__.update(PLAIN)
working = [True]
keeper._agent, keeper._unheard = SimpleNamespace(busy=lambda: working[0], recall=lambda: working.append("recalled"), reset=lambda: working.append("reset")), ""
keeper.private(True)
assert core.settings["private"]
keeper.private(False)
assert core.settings["private"] and keeper._unprivate  # asked for by voice: only after the reply
working[0] = False
keeper.private(False)
assert not core.settings["private"] and working[1:] == ["recalled"] and not keeper._unprivate
# deleting one: gone from the search too, and, if the user wants, what the memory took from it alone
core.MEMORY.write_text("- Kiraya 40 hazar hai (2026-12-01 09:02)\n- Chai pasand hai (2026-10-01 08:00)\n", encoding="utf-8")
assert keeper.history_linked("2026-12-01-0900") == 1
keeper.history_delete("2026-12-01-0900", True)
assert not history.search("kiraya 40") and not (core.CHATS / "2026-12-01-0900.md").exists() and core.conversation is None and working[-1] == "reset"
assert "Chai pasand" in core.MEMORY.read_text(encoding="utf-8") and "Kiraya" not in core.MEMORY.read_text(encoding="utf-8")
# older than the user keeps them: never = none; counted before it is done
chat_of("2025-01-05-1000", ("2025-01-05 10:00", "you", "bohat purani"))
assert not history.older("0") and history.older("12") == ["2025-01-05-1000"] and keeper.history_old("12") == 1
core.settings["history_keep"] = "12"
keeper._prune()
assert "2025-01-05-1000" not in ids(history.listing()) and "2026-12-05-2350" in ids(history.listing())
core.settings["history_keep"] = "0"
core.settings["history"] = False  # switched off: nothing is written, what is there stays
before = len(history.listing())
core.transcript("you", "yeh na likho")
assert len(history.listing()) == before
core.settings["history"], core.conversation = True, None
core.MEMORY.write_text(memory_was, encoding="utf-8")
assert keeper.history_list("mausam")[0]["what"].startswith("you: mausam") and keeper.history_list()[0]["id"] == history.listing()[0]["id"] and "Thand hai" in keeper.history_show("2026-12-05-2350")
# the emergency stop: Esc counts only while JARVIS has the mouse and keyboard, and not its own press of it; nothing is pressed after a stop
from jarvis import hotkey
keys_down, stops, real_user32 = [0], [], hotkey.user32
hotkey.user32 = SimpleNamespace(GetAsyncKeyState=lambda key: keys_down[0] if key == hotkey.ESC else 0)
guard = hotkey.Escape(lambda: stops.append(1))
keys_down[0] = 0x8000
time.sleep(0.1)
assert not stops
screen.own_esc = time.time()
guard.watch(True), time.sleep(0.1)
assert not stops
screen.own_esc = 0
time.sleep(0.15)
assert stops == [1]  # once, though the key is still down
hotkey.user32, pressed, real_input = real_user32, [], screen.user32
screen.user32 = SimpleNamespace(SendInput=lambda n, *_: pressed.append(n) or n, GetSystemMetrics=lambda i: 1000, SetCursorPos=lambda *_: 1)
real_halt, screen.halt = screen.halt, lambda: "the user stopped the work" if len(pressed) >= 3 else ""
try:
    screen.drag(0.1, 0.1, 0.9, 0.9)
    raise AssertionError("expected the drag to end")
except screen.Halted:
    assert len(pressed) == 4  # three steps, then only the button let go
screen.halt, screen.user32 = real_halt, real_input
# the apps the user keeps from JARVIS: not read, not worked in, their windows black on a picture
allowed_before = {k: core.settings[k] for k in ("computer_scope", "computer_apps")}
bank, editor = uia.Window(11, "Khata", "Bank App"), uia.Window(12, "notes.txt", "Notepad")
real_place, uia_front, uia_windows, real_presence = uia.place, uia.front, uia.windows, tools.presence.front
uia.place, uia.front, uia.windows, tools.presence.front = (lambda h: (0, 0, 10, 10) if h == 12 else (5, 0, 20, 10)), lambda: bank, lambda own=None: [editor, bank], lambda h: ""
core.settings.update(computer_scope="except", computer_apps="bank app")
assert tools._barred(bank) and not tools._barred(editor) and "kept from you" in tools._named(bank) and "Khata" not in tools._named(bank)
try:
    tools._front()
    raise AssertionError("expected the window to be kept")
except LookupError as e:
    assert "does not allow" in str(e)
real_grab, screen.ImageGrab = screen.ImageGrab, SimpleNamespace(grab=lambda area, all_screens: Image.new("RGB", (20, 10), "white"))
shot = Image.open(io.BytesIO(screen.grab((0, 0, 20, 10), tools._covered())))
assert shot.getpixel((2, 5))[0] > 200 and shot.getpixel((17, 5))[0] < 60  # the editor lies in front and shows, the bank's window is black
core.settings.update(computer_scope="only", computer_apps="Notepad")
assert tools._barred(bank) and not tools._barred(editor)
core.settings.update(computer_scope="all")
assert not tools._barred(bank) and tools._covered() == ()
screen.ImageGrab, uia.place, uia.front, uia.windows, tools.presence.front = real_grab, real_place, uia_front, uia_windows, real_presence
core.settings.update(allowed_before)

# events (a reminder due, a download done) wait their turn without stopping the work, and take the turn current when they run;
# a message overtaken by a newer one goes along with it (nothing said is lost); one overtaken only by a stop word is called off
api._event("Reminder due now: chai.")
assert api._inbox.get_nowait() == (None, "Reminder due now: chai.", "event")
ran, api._turn = [], 7
api._reply = lambda turn, text, kind: ran.append((turn, text, kind))
for item in [(6, "purani baat", "user"), (None, "Reminder due now: chai.", "event"), (7, "nayi baat", "user")]:
    api._inbox.put(item)
threading.Thread(target=api._worker, daemon=True).start()
deadline = time.time() + 3
while len(ran) < 2 and time.time() < deadline:
    time.sleep(0.05)
assert ran == [(7, "Reminder due now: chai.", "event"), (7, "purani baat nayi baat", "user")]
api._turn = 8
api._inbox.put((7, "yeh kar do", "user"))  # then "ruko" came (turn 8) and nothing newer waits: not done, and not carried along
while not api._inbox.empty():
    time.sleep(0.05)
time.sleep(0.2)
api._inbox.put((8, "ab yeh", "user"))
deadline = time.time() + 3
while len(ran) < 3 and time.time() < deadline:
    time.sleep(0.05)
assert ran[2:] == [(8, "ab yeh", "user")], ran
api.save_memory("<!-- note -->\r\n- Ali ka birthday 5 May\r\n")  # the Settings page saves what the user typed
assert api.memory_text() == "<!-- note -->\n- Ali ka birthday 5 May\n"

# background worker: agy's sign-in and allowance as the CLI prints them
from jarvis import worker
real_cli, real_quota = worker._cli, worker.quota
cli = lambda code, out: (lambda *args, timeout=30: SimpleNamespace(returncode=code, stdout=out, stderr=""))
worker._cli = cli(0, "Signed in as someone@example.com (Google OAuth).\n")
assert worker.account() == "someone@example.com"
worker._cli = cli(1, "Not signed in.\n")
assert worker.account() == ""
worker._cli = cli(0, json.dumps({"command": {"data": {"groups": [{"buckets": [
    {"window": "weekly", "remaining_fraction": 0.25, "reset_time": "2026-12-13T14:16:05Z"},
    {"window": "5h", "disabled": True, "remaining_fraction": 0.99}]}]}}}))  # a disabled limit doesn't count
assert worker.quota() == {"left": 0.25, "reset": "2026-12-13T14:16:05Z"}
worker._cli = real_cli

# the worker over ACP: a fake agent stands in for `agy acp` (same messages, no quota spent)
FAKE_ACP = r'''
import json, sys
log = open(sys.argv[1], "a", encoding="utf-8")
def send(m):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0"} | m) + "\n")
    sys.stdout.flush()
def update(sid, u):
    send({"method": "session/update", "params": {"sessionId": sid, "update": u}})
def say(sid, text):
    update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})
REPORT = "\nSTATUS: done\nSUMMARY: {}\nFILES: C:/w/notes.md\nCHECKED: read it back\nOPEN: none"
running, asked, sessions, questions = {}, {}, 0, 900
for line in sys.stdin:
    log.write(line)
    log.flush()
    m = json.loads(line)
    method, params = m.get("method"), m.get("params") or {}
    if method is None:  # JARVIS's answer to an approval request
        sid, prompt, silent = asked.pop(m["id"])
        choice = m["result"]["outcome"].get("optionId", "cancelled")
        if not (silent and choice.startswith("reject")):  # the real agy ends its turn without a word after a refusal
            say(sid, REPORT.format("permission " + choice))
        send({"id": prompt, "result": {"stopReason": "end_turn"}})
    elif method == "initialize":
        send({"id": m["id"], "result": {"protocolVersion": 1}})
    elif method == "session/new":
        sessions += 1
        send({"id": m["id"], "result": {"sessionId": f"s{sessions}"}})
    elif method in ("session/set_config_option", "session/set_mode", "session/resume"):
        send({"id": m["id"], "result": {}})
    elif method == "session/cancel" and params["sessionId"] in running:
        send({"id": running.pop(params["sessionId"]), "result": {"stopReason": "cancelled"}})
    elif method == "session/prompt":
        sid, text = params["sessionId"], params["prompt"][0]["text"]
        if "credit warning" in text:
            say(sid, "Your AI credit balance is too low to continue.")
        if sid in running:  # sent while a turn runs: it steers that turn
            say(sid, REPORT.format("steered: " + text.splitlines()[-1]))
            send({"id": running.pop(sid), "result": {"stopReason": "end_turn"}})
            send({"id": m["id"], "result": {"stopReason": "end_turn"}})
        elif "SLOW" in text:
            update(sid, {"sessionUpdate": "plan", "entries": [{"content": "write page", "status": "completed", "priority": "high"},
                                                               {"content": "check page", "status": "pending", "priority": "high"}]})
            update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Write index.html", "kind": "edit", "status": "pending",
                         "locations": [{"path": "C:/w/index.html"}]})
            running[sid] = m["id"]
        elif "PERMISSION" in text:
            questions += 1
            asked[questions] = (sid, m["id"], "SILENT" in text)
            send({"id": questions, "method": "session/request_permission", "params": {"sessionId": sid, "toolCall": {
                "toolCallId": "t2", "title": "Run npm install", "kind": "execute", "rawInput": {"command": "npm install"}}, "options": [
                {"optionId": "allow-once", "name": "Allow", "kind": "allow_once"}, {"optionId": "allow-always", "name": "Always", "kind": "allow_always"},
                {"optionId": "reject-once", "name": "Reject", "kind": "reject_once"}]}})
        elif "quota note" in text:
            say(sid, "Added the quota usage column.")
            send({"id": m["id"], "result": {"stopReason": "end_turn"}})
        elif "QUOTA ERROR" in text:
            send({"id": m["id"], "error": {"code": -32000, "message": "RESOURCE_EXHAUSTED: quota exceeded"}})
        elif "QUOTA" in text:
            say(sid, "\nYour AI credits balance is too low to continue.\n")
            send({"id": m["id"], "result": {"stopReason": "end_turn"}})
        else:
            update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t0", "title": "Run update_steps", "kind": "other", "status": "pending"})
            update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t3", "title": "Write notes.md", "kind": "edit", "status": "pending",
                         "locations": [{"path": "C:/w/notes.md"}, {"path": sys.argv[1]}]})
            say(sid, "Done. ")
            say(sid, REPORT.format("made it: " + text.splitlines()[-1][:60]))
            send({"id": m["id"], "result": {"stopReason": "end_turn"}})
'''
acp_dir = Path(tempfile.mkdtemp(prefix="jarvis-acp-"))
(acp_dir / "fake_acp.py").write_text(FAKE_ACP, encoding="utf-8")
acp_log = acp_dir / "received.jsonl"
worker.COMMAND = [sys.executable, "-I", str(acp_dir / "fake_acp.py"), str(acp_log)]
worker.quota = lambda: {"left": 0.4, "reset": "2026-12-13T14:16:05Z"}
events, real_event = [], core.event
core.event = events.append

def received(method):
    return [m for m in map(json.loads, acp_log.read_text(encoding="utf-8").splitlines()) if m.get("method") == method]

# a job: the brief, the worker's rules, low effort and accept-edits go to agy; its report comes back as an event and is saved
out = tools.worker(action="start", task="Write a notes file", context="for the test", done_when="notes.md exists", folder="notes-test")
assert out.startswith(f"Started job w1 on the Antigravity CLI in {(core.WORK / 'notes-test').resolve()} (effort low)"), out
assert came(lambda: events) and "ended: done" in events[0] and "made it: Done when: notes.md exists" in events[0]
assert f"on disk: {acp_log}; not on disk now: C:/w/notes.md" in events[0]  # the application checks the files it names
saved = json.loads((worker.JOBS / "w1.json").read_text(encoding="utf-8"))
assert saved["status"] == "done" and saved["files"] == ["C:/w/notes.md", str(acp_log)] and "_text" not in saved and "STATUS: done" in saved["report"]
assert "update_steps" not in str(saved["steps"]), saved["steps"]  # agy's plan bookkeeping is not a step
new = received("session/new")[0]["params"]
assert new["cwd"] == str((core.WORK / "notes-test").resolve()) and "STATUS: done | failed | needs_input" in new["_meta"]["antigravity"]["systemPrompt"]["append"]
assert received("session/set_config_option")[0]["params"]["value"] == "low" and received("session/set_mode")[0]["params"]["modeId"] == "accept-edits"
brief = received("session/prompt")[0]["params"]["prompt"][0]["text"]
assert brief.startswith("[JARVIS job w1]\nGoal: Write a notes file\nContext: for the test\nWork folder: ") and brief.endswith("Done when: notes.md exists")

# a running job: the same goal again is not a second job; a message steers it; status shows its plan and steps
events.clear()
assert tools.worker(action="start", task="SLOW build a page", effort="medium").startswith("Started job w2")
assert came(lambda: worker._jobs["w2"]["status"] == "running" and worker._jobs["w2"]["steps"])
assert "Already running as job w2" in tools.worker(action="start", task="slow  build a PAGE")
assert "plan 1/2 steps done" in tools.worker(action="status") and "Write index.html" in tools.worker(action="status", job="2")
assert "joins the running work" in tools.worker(action="message", job="w2", task="Make the title blue")
assert came(lambda: events) and worker._jobs["w2"]["status"] == "done" and "steered: Make the title blue" in worker._jobs["w2"]["report"]
assert received("session/set_config_option")[-1]["params"]["value"] == "medium"

# cancel: the turn ends as cancelled, and no report is spoken (the user already knows)
events.clear()
tools.worker(action="start", task="SLOW second page")
assert came(lambda: worker._jobs["w3"]["status"] == "running" and worker._jobs["w3"]["steps"])
assert tools.worker(action="cancel", job="w3") == "Stopping job w3."
real_jobs, worker._jobs = worker._jobs, {f"w{n}": {"id": f"w{n}", "goal": goal, "status": state} for n, (goal, state) in enumerate(
    (("Build the shop site", "running"), ("Write the shop report", "running"), ("Sort photos", "done")), 1)}  # by words of its goal, or the only one there is
assert worker._meant("report")[0]["id"] == "w2" and worker._meant("photos")[0]["id"] == "w3" and worker._meant("2")[0]["id"] == "w2"
assert "several jobs fit" in worker._meant("shop")[1] and "several jobs fit" in worker._meant("")[1] and "no job fits" in worker._meant("kitchen")[1]
worker._jobs["w2"]["status"] = "done"
assert worker._meant("")[0]["id"] == "w1"
worker._jobs = real_jobs
assert came(lambda: worker._jobs["w3"]["status"] == "cancelled") and not events and "not running" in tools.worker(action="cancel", job="w3")

# approvals follow the Hifazat mode: risky + Nahi refuses the command, "never ask" allows it; never "always"
core.settings["mode"], asked[:], approve[0] = "risky", [], False
tools.worker(action="start", task="PERMISSION install packages")
assert came(lambda: events) and "permission reject-once" in worker._jobs["w4"]["report"] and "npm install" in asked[-1]
core.settings["mode"], events[:] = "none", []
tools.worker(action="start", task="PERMISSION again")
assert came(lambda: events) and "permission allow-once" in worker._jobs["w5"]["report"]
core.settings["mode"], asked[:], events[:] = "risky", [], []
tools.worker(action="start", task="PERMISSION SILENT refused")  # after a Nahi the worker stops without a report: JARVIS asks the user
assert came(lambda: events) and worker._jobs["w6"]["status"] == "needs_input" and "refused the worker's request: Run npm install" in events[0]
asked[:] = []

# CLI only: no SDK keys. A mid-job quota failure must say when the allowance refills.
events.clear()
tools.worker(action="start", task="QUOTA job")
assert came(lambda: events) and worker._jobs["w7"]["status"] == "failed"
assert "allowance is used up" in events[0] and worker.local_time(worker.quota()["reset"]) in events[0], events[0]
worker.quota = lambda: {"left": 0, "reset": "2026-12-13T14:16:05Z"}
assert "allowance is used up until" in tools.worker(action="start", task="anything") and "w8" not in worker._jobs
worker.quota = lambda: {"left": 0.4, "reset": ""}

# finished work continues in its own conversation, also after the agy process was closed (resumed, not replayed)
worker._acp.close()
events.clear()
assert "continues with your message" in tools.worker(action="message", job="w1", task="Add a title")
assert came(lambda: events) and worker._jobs["w1"]["status"] == "done" and "made it: Add a title" in worker._jobs["w1"]["report"]
assert received("session/resume")[-1]["params"]["sessionId"] == worker._jobs["w1"]["session"]
assert "~" not in worker._jobs["w1"]["folder"]  # the long folder name: the SDK engine refused writes under a short 8.3 one
assert tools.worker(action="fly").startswith("Error: action must be") and "effort must be" in tools.worker(action="start", task="x", effort="max")
assert "no job w99" in tools.worker(action="message", job="w99", task="hi") and "task is empty" in tools.worker(action="start", task="  ")

# A second request reserves the goal while the first one is still checking quota.
def overlapping_pick(_):
    with patch.object(worker, "pick", return_value=("cli", [])):
        assert worker.start("SLOW concurrent job").startswith("Started job")
    return "sdk", []

events.clear()
with patch.object(worker, "pick", overlapping_pick), patch.object(worker, "_begin") as begin:
    assert worker.start("slow concurrent job").startswith("Already running")
    assert came(lambda: begin.called) and begin.call_count == 1
job = begin.call_args.args[0]
def finish_during_pick(_):
    worker._end(job, "done", "Finished during quota check")
    return "cli", []

with patch.object(worker, "pick", finish_during_pick), patch.object(worker, "_begin") as begin:
    assert worker.start("slow concurrent job") == worker.describe(job)
    assert not begin.called and len(events) == 1
events.clear()

# A steering prompt can complete after an earlier quota error. A cancellation during the fallback check still wins.
job.update(status="running", backend="sdk", _error="RESOURCE_EXHAUSTED")
def cancel_during_selection(backend):
    assert backend == "cli" and worker.cancel(job["id"]).startswith("Stopping")
    return ""

with patch.object(worker, "unready", cancel_during_selection):
    worker._finish(job, "end_turn")
assert job["status"] == "cancelled" and not job.get("handed_over") and not events

# Both backends: keep the real SDK configuration, session and response handling. Only replace the external agent.
sdk = worker.antigravity
sdk_calls = []

class OfflineAgent:
    def __init__(self, config):
        self.config = config
        self.conversation_id = config.conversation_id or "01234567-89ab-4cde-8012-3456789abcde"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def chat(self, text):
        sdk_calls.append((self.config, text))
        cancelled = asyncio.Event()
        async def cancel():
            cancelled.set()
        async def chunks():
            if "STALL" in text and self.config.model.name == "test-worker":  # a busy model that never answers
                await cancelled.wait()
                raise sdk.types.AntigravityCancelledError()
            if "SDK limit" not in text:
                reply = "Ji." if self.config.model.name == "test-chat" else "STATUS: done\nSUMMARY: SDK finished"
                yield sdk.types.Text(step_index=1, text=reply)
        reason = sdk.types.StopReason
        return SimpleNamespace(chunks=chunks(), stop_reason=reason.QUOTA_EXHAUSTED if "SDK limit" in text else reason.UNSPECIFIED,
                               usage_metadata=None, cancel=cancel)

def finish_job(goal, backend=""):
    events.clear()
    out = tools.worker(action="start", task=goal, folder="handover", backend=backend)
    assert out.startswith("Started job "), out
    job = worker._jobs[out.split()[2]]
    assert came(lambda: events) and len(events) == 1 and job["id"] in events[0], (out, events)
    return job

if sdk.Agent:
    with (patch.object(sdk, "Agent", OfflineAgent), patch.object(core, "KEYS", ["offline"]),
          patch.object(sdk, "WORK_MODELS", ["test-worker"]), patch.object(sdk, "_resting", {}), patch.object(sdk, "_rested", {})):
        with patch.object(worker, "COMMAND", None), patch.object(worker, "exe", return_value="agy"), patch.object(worker, "account", side_effect=OSError):
            assert worker.status()["cli_error"] and worker.pick()[0] == "sdk"

        # The SDK is ready. A mention of quota, a refusal or a cancellation must never start it.
        prompts = len(received("session/prompt"))
        assert sdk.status()["ready_work"] and finish_job("quota note")["status"] == "done"
        job = finish_job("PERMISSION SILENT credit warning")
        assert job["status"] == "needs_input" and "refused" in events[0]
        events.clear()
        out = tools.worker(action="start", task="SLOW credit warning")
        job = worker._jobs[out.split()[2]]
        assert came(lambda: job["steps"]) and tools.worker(action="cancel", job=job["id"]).startswith("Stopping")
        assert came(lambda: job["status"] == "cancelled") and not events
        assert len(received("session/prompt")) == prompts + 3 and not sdk_calls

        prompts = len(received("session/prompt"))
        with patch.object(worker, "quota", return_value={"left": 0, "reset": ""}):
            job = finish_job("CLI unavailable before start")
            assert job["backend"] == "sdk" and job["status"] == "done" and not job.get("handed_over")
        assert len(received("session/prompt")) == prompts and len(sdk_calls) == 1

        job = finish_job("QUOTA midway")
        assert job["backend"] == "sdk" and job["status"] == "done" and job["handed_over"]
        assert job["id"] not in worker._sessions.values()
        config, brief = sdk_calls[-1]
        assert job["id"] in brief and job["folder"] in brief and "Antigravity CLI" in brief and config.conversation_id is None
        events.clear()
        tools.worker(action="message", job=job["id"], task="Continue")
        assert came(lambda: events) and job["status"] == "done" and sdk_calls[-1][0].conversation_id == job["session"]
        assert len(received("session/prompt")) == prompts + 1 and len(sdk_calls) == 3

        job = finish_job("QUOTA ERROR")
        assert job["backend"] == "sdk" and job["status"] == "done" and job["handed_over"]
        job = finish_job("SDK limit", backend="sdk")
        assert job["backend"] == "cli" and job["status"] == "done" and job["handed_over"]
        assert "Antigravity SDK" in received("session/prompt")[-1]["params"]["prompt"][0]["text"]
        assert not sdk.status()["ready_work"] and sdk.status()["ready_chat"]
        with patch.object(sdk, "_resting", {(1, "test-worker"): time.time() + 600, (1, "other"): time.time() + 30}):
            assert "10 minutes" in sdk.why_unavailable(sdk.WORK_MODELS)

        # No ping-pong when both fail. The handover flag survives saving the job.
        sdk._resting.clear()
        job = finish_job("QUOTA and SDK limit")
        assert job["status"] == "failed" and job["backend"] == "sdk" and "at its limit" in events[0]
        assert json.loads((worker.JOBS / f"{job['id']}.json").read_text(encoding="utf-8"))["handed_over"]
        assert len(received("session/prompt")) == prompts + 4 and len(sdk_calls) == 6

        # A second key resumes the same SDK conversation without replaying the brief or involving the CLI.
        with patch.object(core, "KEYS", ["first", "second"]), patch.object(sdk, "_resting", {}):
            job = finish_job("SDK limit with backup key", backend="sdk")
            assert job["backend"] == "sdk" and job["status"] == "done" and not job.get("handed_over")
            assert len(sdk_calls) == 8 and len(received("session/prompt")) == prompts + 4
            assert [c.api_key for c, _ in sdk_calls[-2:]] == ["first", "second"]
            assert sdk_calls[-1][0].conversation_id == job["session"] and sdk_calls[-1][1] == sdk.CONTINUE

        # A model that goes silent (seen live 2026-12-14): the turn moves on to the next model and carries on there. "Busy" is the
        # model's, so it rests on every key; a JARVIS tool or an approval that takes long is not silence.
        with (patch.object(core, "KEYS", ["first", "second"]), patch.object(sdk, "_resting", {}), patch.object(sdk, "STALL", 1),
              patch.object(sdk, "WORK_MODELS", ["test-worker", "test-worker-2"])):
            job = finish_job("STALL midway", backend="sdk")
            assert job["status"] == "done" and job["backend"] == "sdk" and not job.get("handed_over")
            assert [(c.model.name, c.api_key) for c, _ in sdk_calls[-2:]] == [("test-worker", "first"), ("test-worker-2", "first")]
            assert sdk_calls[-1][1] == sdk.CONTINUE and sdk._resting[(2, "test-worker")] > time.time() + 30
        assert sdk.busy_while(lambda: sdk._busy)() == 1 and sdk._busy == 0 and sdk.busy_while(tools.list_folder).__wrapped__ is tools.list_folder

        # The chat brain uses its own model and falls back on the same turn if the SDK runs out.
        with patch.dict(core.settings, brain="antigravity"), patch.object(core, "MODELS", ["test-chat"]):
            chat = Agent()
            client, requests = scripted(types.Part.from_text(text="Classic reply."))
            chat.clients = [client]
            try:
                assert chat.on_engine() and chat.ask("Salam")[1] == "Ji." and not requests
                assert chat.ask("SDK limit")[1] == "Classic reply." and len(requests) == 1
                assert "SDK limit" in requests[0] and not chat.on_engine()
            finally:
                chat.engine.close()
else:
    print("SDK checks skipped: google-antigravity unavailable")

# a job that was running when JARVIS closed shows as interrupted after a restart
(worker.JOBS / "w50.json").write_text(json.dumps(worker._jobs["w1"] | {"id": "w50", "status": "running"}), encoding="utf-8")
worker._load()
assert worker._jobs["w50"]["status"] == "interrupted" and worker.recent()[0]["id"] == "w50"
worker._acp.close()
# a goal with the worker: its report goes to the goal and not to the user; what is missing goes back to the same job; stopping one stops both
core.settings.update(worker=True, mode="risky", worker_backend="cli")
plans, prompts, events[:] = [plan(text="Now add prices"), plan("done", proof="made it: Now add prices")], [], []
told = tools.goal(action="start", task="Write the shop notes", done_when="prices are in them", target="worker")
g = max(goal._goals.values(), key=lambda g: int(g["id"][1:]))
assert told.startswith(f"Started goal {g['id']}") and g["job"] and goal.recent()[0]["job"] == g["job"], told
assert settled(g)["status"] == "done" and g["round"] == 2 and "made it: Now add prices" in prompts[1] and "Now add prices" not in prompts[0]
assert came(lambda: events) and len(events) == 1 and events[0].startswith(f"Goal {g['id']} is complete after 2 rounds"), events
plans[:], events[:] = [plan("done", proof="steered")], []
tools.goal(action="start", task="SLOW shop page", done_when="it is there", target="worker")
g = max(goal._goals.values(), key=lambda g: int(g["id"][1:]))
assert came(lambda: worker._jobs[g["job"]]["steps"])
assert tools.goal(action="stop").startswith(f"Stopped goal {g['id']}") and came(lambda: worker._jobs[g["job"]]["status"] == "cancelled") and not events
assert "goes on" in tools.goal(action="go_on", text="SLOW") and came(lambda: worker._jobs[g["job"]]["status"] == "running" and worker._jobs[g["job"]].get("_session") is None)
time.sleep(0.3)
worker.cancel(g["job"])  # the user stopped the job itself
assert settled(g)["status"] == "asks" and came(lambda: events) and "its background job was stopped" in events[0] and len(events) == 1
plans[:], events[:] = [], []
tools.goal(action="start", task="QUOTA shop job", done_when="it is there", target="worker")
g = max(goal._goals.values(), key=lambda g: int(g["id"][1:]))
assert settled(g)["status"] == "asks" and came(lambda: events) and "has no quota left" in events[0] and len(events) == 1, (g, events)
core.settings["worker"] = False
assert "worker is switched off" in tools.goal(action="start", task="a", done_when="b", target="worker")
core.settings["worker"] = True
for n, value in real_goal.items():
    setattr(goal, n, value)
worker.COMMAND, worker.quota, core.event = None, real_quota, real_event
print("offline checks passed")

if LIVE:
    core.KEYS = live_keys
    from PIL import Image, ImageDraw, ImageFont
    core.confirm = lambda command, voice=False: not re.search(r"(?i)\b(remove|del|rm|erase|set|new|move|rename|stop|start|invoke|iex|format|out-file)\b|>", command)  # live: read-only commands only
    a = Agent()
    shown, spoken, lang = a.ask("Mere Downloads folder mein kitni cheezen hain?")
    print("ur ->", shown, "|", spoken)
    assert lang == "ur" and not any("\u0600" <= ch <= "\u06ff" for ch in spoken)  # Roman Urdu: the Gemini voice reads it
    assert any(p.function_call for c in a.history for p in c.parts or []), "expected a tool call"
    shown, spoken, lang = a.ask("Which of those is the biggest?")
    print("en ->", shown)
    assert lang == "en"
    core.COMPACT_AT = 0  # force compaction once there are more than 3 turns
    a.ask("Shukriya")
    a.ask("Theek hai, bas itna hi")
    a.compact()
    assert a.summary and sum(1 for c in a.history if c.role == "user" and any(p.text for p in c.parts)) == 3

    mp3 = voice.speak("جاروس، کیا وقت ہوا ہے؟", core.VOICES["female"]["ur"])
    heard = a.transcribe(mp3, "audio/mp3")
    print("stt gemini ->", heard)
    assert any(w in heard.lower() for w in ("waqt", "wakt", "time")) and voice.WAKE.search(heard)
    clips = sorted((core.ROOT / "heard").glob("*.wav"))
    if clips:  # the user's own last recording, streamed to the live ears the way the mic does it
        with wave.open(str(clips[-1])) as w:
            pcm = w.readframes(w.getnframes())
        ears = voice.Ears()
        for i in range(0, len(pcm), 3200):
            ears.feed(pcm[i:i + 3200])
        start = time.time()
        print(f"stt live -> {ears.finish() or '(nothing said)'} ({time.time() - start:.1f}s after the end)")

    # browser: read, click by number, type; risky mode asks before "Delete"
    saved_confirm, core.confirm, approve[0], asked[:] = core.confirm, lambda command, voice=False: asked.append(command) or approve[0], True, []
    page = tools._browser()
    page.set_content("<h1>Test page</h1><input placeholder='Name'><button onclick=\"document.title='saved'\">Save</button>"
                     "<button onclick=\"document.title='gone'\">Delete account</button>")
    seen = tools.browser(action="read")
    assert "Test page" in seen and "[2] button: Save" in seen, seen
    tools.browser(action="type", target="1", text="Ali")
    assert page.input_value("input") == "Ali"
    tools.browser(action="click", target="2")
    assert page.title() == "saved" and not asked
    approve[0] = False
    assert "said no" in tools.browser(action="click", target="Delete account") and page.title() == "saved" and asked
    core.confirm = saved_confirm
    print("browser ok")

    # local model, as when every Gemini key is out
    saved_clients, a.clients = a.clients, []
    start, (shown, spoken, lang) = time.time(), a.ask("How many items are in my Downloads folder?")
    print(f"local -> {shown} ({time.time() - start:.1f}s)")
    assert shown and lang == "en"
    shown, spoken, lang = a.ask("Mere Desktop pe kitni cheezen hain?")
    print("local ur ->", shown, "|", spoken)
    a.clients = saved_clients

    img = Image.new("RGB", (420, 120), "white")
    ImageDraw.Draw(img).text((20, 30), "JARVIS 4821", fill="black", font=ImageFont.load_default(size=48))
    jpeg = io.BytesIO()
    img.save(jpeg, "JPEG")
    assert "4821" in a.vision(jpeg.getvalue(), "What number is written?")

    for gender, langs in core.VOICES.items():
        for name in langs.values():
            assert len(voice.speak("Test", name)) > 1000, name
    start, spoken = time.time(), list(voice._audio([("cheerful", "Ji, main hazir hoon.")], voice.VOICE["female"]))  # Stonic's voice
    print(f"{spoken[0][1]}: {sum(len(p) for p, _ in spoken) / 48000:.1f}s audio in {time.time() - start:.1f}s")
    assert sum(len(p) for p, _ in spoken) > 24000
    print("live checks passed")
