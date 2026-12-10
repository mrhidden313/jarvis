"""Checks for JARVIS. Offline: .venv/Scripts/python test_jarvis.py   With Gemini + Edge TTS: add --live"""
import array, io, json, re, sys
from google.genai import types
from jarvis import agent, core, tools, voice
from jarvis.agent import Agent

sys.stdout.reconfigure(encoding="utf-8")
LIVE = "--live" in sys.argv
core.attach(lambda js: (e := json.loads(js[len("onJarvis("):-1]))["event"] == "log" and LIVE and print(f"   {e['kind']:6} {e['msg']}"))
approve = [True]
core.confirm = lambda command: approve[0]  # stands in for the Haan/Nahi dialog

# tools
assert len(tools.clip("x" * 10_000)) < 4100
assert tools.resolve("Downloads") == core.HOME / "Downloads" and tools.resolve("C:/x").is_absolute()
assert "main.py" in tools.list_folder(folder=str(core.ROOT))
assert tools.list_folder(folder="C:/no/such/folder").startswith("Error")
assert "[lines 1-" in tools.read_file(file=__file__)
assert "test_jarvis.py" in tools.find_files(name="test_jarvis", folder=str(core.ROOT))
assert tools.run_command(command='Write-Output "a b"; 6*7') == "a b\n42"
approve[0] = False
assert "said no" in tools.run_command(command="Remove-Item C:/nothing")
assert "said no" in tools.open_item(target="C:/Windows/System32/calc.exe")

# mic: a fake stream feeds levels; speech then ~0.9 s of quiet ends the recording by itself
def fake_mic(levels):
    class Mic:
        def __init__(self, callback, **kwargs):
            for v in levels:
                callback(array.array("h", [v, -v] * 800).tobytes())
        __enter__ = lambda self: self
        __exit__ = lambda self, *exc: None
    return Mic
voice.sd.RawInputStream = fake_mic([0] * 3 + [3000] * 10 + [20] * 12)
assert len(voice.record()) == 44 + 22 * 3200
voice.sd.RawInputStream = fake_mic([20] * 90)
assert voice.record() is None

# reply language
assert all(agent.URDU.search(t) for t in ["Theek hai, shukriya", "Chrome kholo", "Mere Downloads mein kya hai?", "क्या हाल है", "کیا حال ہے"])
assert not any(agent.URDU.search(t) for t in ["Is there a jarvis folder there?", "Open the main file", "What's the time?"])

# context: old tool output gets trimmed, the latest turn's stays whole
a = Agent()
user = lambda t: types.Content(role="user", parts=[types.Part.from_text(text=t)])
call = types.Content(role="model", parts=[types.Part.from_function_call(name="list_folder", args={"folder": "~"})])
result = lambda: types.Content(role="user", parts=[types.Part.from_function_response(name="list_folder", response={"result": "y" * 5000})])
a.history = [user("one"), call, result(), types.Content(role="model", parts=[types.Part.from_text(text="ok")]), user("two"), call, result()]
a._shrink_old_results()
assert len(str(a.history[2].parts[0].function_response.response)) < 400
assert len(str(a.history[6].parts[0].function_response.response)) > 4000
def no_network(*args, **kwargs):
    raise RuntimeError("offline")
a._call, a.tokens, before = no_network, 10**6, list(a.history)
try:
    a.compact(keep=1)
except RuntimeError:
    pass
assert a.history == before, "a failed summary must not drop old turns"
print("offline checks passed")

if LIVE:
    from PIL import Image, ImageDraw, ImageFont
    core.confirm = lambda command: not re.search(r"(?i)\b(remove|del|rm|erase|set|new|move|rename|stop|start|invoke|iex|format|out-file)\b|>", command)  # live: read-only commands only
    a = Agent()
    shown, spoken, lang = a.ask("Mere Downloads folder mein kitni cheezen hain?")
    print("ur ->", shown, "|", spoken)
    assert lang == "ur" and any("\u0600" <= ch <= "\u06ff" for ch in spoken)
    assert any(p.function_call for c in a.history for p in c.parts or []), "expected a tool call"
    shown, spoken, lang = a.ask("Which of those is the biggest?")
    print("en ->", shown)
    assert lang == "en"
    core.COMPACT_AT = 0  # force compaction once there are more than 3 turns
    a.ask("Shukriya")
    a.ask("Theek hai, bas itna hi")
    a.compact()
    assert a.summary and sum(1 for c in a.history if c.role == "user" and any(p.text for p in c.parts)) == 3

    heard = a.transcribe(voice.speak("جاروس، کیا وقت ہوا ہے؟", core.VOICES["female"]["ur"]), "audio/mp3")
    print("stt ->", heard)
    assert any(w in heard.lower() for w in ("waqt", "wakt", "time"))

    img = Image.new("RGB", (420, 120), "white")
    ImageDraw.Draw(img).text((20, 30), "JARVIS 4821", fill="black", font=ImageFont.load_default(size=48))
    jpeg = io.BytesIO()
    img.save(jpeg, "JPEG")
    assert "4821" in a.vision(jpeg.getvalue(), "What number is written?")

    for gender, langs in core.VOICES.items():
        for name in langs.values():
            assert len(voice.speak("Test", name)) > 1000, name
    print("live checks passed")
