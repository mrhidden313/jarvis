"""Checks for JARVIS. Offline: .venv/Scripts/python test_jarvis.py   With Gemini (brain and voice), Edge TTS, Ollama and Chrome: add --live"""
import array, asyncio, contextlib, io, json, queue, re, sys, tempfile, threading, time, wave
from pathlib import Path
from types import SimpleNamespace
from google.genai import errors, types
from jarvis import agent, core, tools, voice
from jarvis.agent import Agent

sys.stdout.reconfigure(encoding="utf-8")
core.LOG = Path(tempfile.gettempdir()) / "jarvis-test.log"  # keep test lines out of the real log
LIVE = "--live" in sys.argv
core.attach(lambda js: (e := json.loads(js[len("onJarvis("):-1]))["event"] == "log" and LIVE and print(f"   {e['kind']:6} {e['msg']}"))
approve, asked = [True], []
core.confirm = lambda command: asked.append(command) or approve[0]  # stands in for the Haan/Nahi dialog
core.settings["mode"] = "risky"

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
approve[0] = False
assert tools.run_command(command='Write-Output "a b"; 6*7') == "a b\n42" and not asked  # read-only: runs without asking
assert "said no" in tools.run_command(command="Remove-Item C:/nothing")
assert "said no" in tools.open_item(target="C:/Windows/System32/calc.exe")
assert "said no" in tools.write_file(file=str(note), content="x") and note.read_text() == "a\nb"  # overwriting asks first
core.settings["mode"] = "none"
assert tools.run_command(command="Set-Variable x 5; $x") == "5"
tools.COMMAND_WAIT, start = 1, time.time()  # a program that keeps running (an app window) must not freeze JARVIS
assert "Still running" in tools.run_command(command=f'& "{sys.executable}" -c "import time; time.sleep(4)"') and time.time() - start < 3
tools.COMMAND_WAIT = 120
core.settings["mode"] = "all"
assert "said no" in tools.run_command(command="Get-Date")
core.settings["mode"], asked[:] = "risky", []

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
assert len(voice.record(lambda: False)) == 22 * 3200  # 3 blocks before speech, 10 loud, 9 quiet
fed = []
voice.sd.RawInputStream = fake_mic([0] * 3 + [3000] * 10 + [20] * 12)
pcm = voice.record(lambda: False, speech=fed.append)
assert b"".join(fed) == pcm and len(fed[0]) == 4 * 3200 and len(fed) == 19  # the first word comes with the quiet before it, then block by block
voice.sd.RawInputStream = fake_mic([20] * 90)
assert voice.record(lambda: False) is None
voice.sd.RawInputStream = fake_mic([20] * 20)
assert len(voice.record(lambda: False, hold=True, max_seconds=1)) == 32000  # push-to-talk keeps quiet audio too; Gemini sorts it out
assert all(voice.WAKE.search(t) for t in ["Jarvis, time kya hai", "jaarvis sun", "Jervis", "Jarvees", "جارویس میرے", "جاروس", "جاروِس", "जार्विस", "जारवीस", "जारविस"])
assert not any(voice.WAKE.search(t) for t in ["what time is it", "jars of jam", "service", "जरूर"])
assert all(voice.is_stop(t) for t in ["Jarvis ruko", "ruko ruko", "Bas karo.", "Bas!", "Stop.", "Jarvis, band karo", "chup ho jao", "جارویس رکو", "बस करो", "रुको"])
assert not any(voice.is_stop(t) for t in ["Chrome band karo", "bas ek file bana do", "Jarvis, Downloads kholo", "achha ruko main sochta hoon", "rukhsana ko call karo"])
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
a.clients, said_lines[:] = [fake_step(busy_at=3), fake_step()], []
assert a.ask("Ek project banao")[1] == "Ho gaya." and said_lines == ["Shuru!"] and len(a.history) == 4  # turn, call, result, reply
# stopped mid-task: the step under way finishes, no new step starts, and the history has no call left without its result
a.clients, said_lines[:] = [fake_step()], []
assert a.ask("Ek project banao", stopped=lambda: bool(said_lines))[1] == "Ji, rok diya." and said_lines == ["Shuru!"]
assert [c.role for c in a.history[-4:]] == ["user", "model", "user", "model"] and "Stopped" in a.history[-1].parts[0].text
heard_turns = []  # overheard talk is marked, and the model may answer <quiet>
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, contents, config: heard_turns.append(contents[-1].parts[0].text) or
    types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text="<quiet>")]))])))]
assert a.ask("haan main aa raha hoon", overheard=True)[1] == "<quiet>" and "open mic, no name" in heard_turns[0]
answers = iter([[], [types.Part.from_text(text="Ji.")]])  # an empty answer first, as seen in real use
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, contents, config: types.GenerateContentResponse(
    candidates=[types.Candidate(content=types.Content(role="model", parts=next(answers)))])))]
assert a.ask("Kya haal hai?")[1] == "Ji."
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
    abort = lambda self: None
def broken(*args):
    raise RuntimeError("down")
    yield
def voice_keys(*fakes):
    core.KEYS, voice._clients, voice._rest = ["key"] * len(fakes), dict(enumerate(fakes)), {}
real_speaker, real_live, real_keys, played, started = voice.sd.RawOutputStream, voice._live, core.KEYS, [], []
voice.sd.RawOutputStream = Speaker
voice_keys(fake_voice_key(429), fake_voice_key())
assert voice.say("[warm] Salam. [laugh] Haan.", "female", lambda: False, lambda: started.append(1)) == "gemini-3.8-flash-tts"
assert played == [b"warm|Salam. <laugh> Haan."] and started == [1] and voice._rest[(0, "gemini-3.8-flash-tts")] > time.time()
played.clear()
voice_keys(fake_voice_key())
voice.say("[warm] Salam. [excited] Ho gaya!", "female", lambda: False)
assert played == [b"warm|Salam.+excited|Ho gaya!"]  # the whole reply in one request, each tone its own part
played.clear()
voice_keys(fake_voice_key(429))
voice._live = lambda client, model, parts, name: iter([b"live"])
assert voice.say("Hello", "male", lambda: False) == voice.LIVE_MODEL and played == [b"live"]
played.clear()
voice_keys(fake_voice_key())
voice.say("Hello", "male", lambda: True)
assert played == []  # stopped before a sound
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
    return ears.finish()
real_wait, sent, words = (voice.FINAL_WAIT, voice.SETTLED), [], []
HI, TIME = ("interim", "मेरे कंप्यूटर"), ("final", "Mere computer mein kya time hai?")
voice.FINAL_WAIT, voice.SETTLED = 5, 0.1
assert listen(fake_ear(down=True), fake_ear([HI], [TIME])) == TIME[1] and sent == [b"ab", b"cd"] and words == [HI[1]]
assert voice._rest[(0, voice.STT_MODEL)] > time.time()  # the used-up key rests
start = time.time()
assert listen(fake_ear([HI, TIME])) == TIME[1] and time.time() - start < 2  # finished before the end (a pause): no long wait
assert listen(fake_ear([TIME, ("interim", "aur")], [("final", "aur date?")])) == TIME[1] + " aur date?"  # unfinished words get their final
voice.FINAL_WAIT = 0.3
assert listen(fake_ear()) == ""  # noise: no text, nothing made up
assert listen(fake_ear([HI])) == HI[1]  # no final in time: the words heard so far still count
try:
    listen(fake_ear(down=True))
    raise AssertionError("expected no key to listen")
except RuntimeError as e:
    assert "no Gemini key could listen" in str(e)
voice.FINAL_WAIT, voice.SETTLED = real_wait
voice.sd.RawOutputStream, voice._live, core.KEYS = real_speaker, real_live, real_keys

# speech queue: updates while JARVIS works, then the reply, in order; a line from an older turn stays silent
import main
api = main.Api.__new__(main.Api)  # just the speaking part, without the window, mic or Gemini
api._lines, api._turn, api._working, api._inbox, api._quiet, api._followup = queue.Queue(), 2, 2, queue.Queue(), threading.Event(), 0
spoken_lines, real_say = [], voice.say
voice.say = lambda text, gender, stopped, started=lambda: None: spoken_lines.append(text) or "m"
threading.Thread(target=api._speaker, daemon=True).start()
for line in [(2, "[cheerful] Shuru!", False), (1, "purana jawab", True), (2, "Ho gaya.", True)]:
    api._lines.put(line)
assert api._quiet.wait(3) and spoken_lines == ["[cheerful] Shuru!", "Ho gaya."]
api.send("Jarvis ruko")  # a stop word ends the task and the voice, and is not a new task
assert api._turn == 3 and api._inbox.empty()
api.send("Jarvis, Desktop pe kya hai?")
assert api._inbox.get_nowait() == (4, "Jarvis, Desktop pe kya hai?", False)
voice.say = real_say
voice._clients, voice._rest = {}, {}

# reply language
assert all(agent.URDU.search(t) for t in ["Theek hai, shukriya", "Chrome kholo", "Mere Downloads mein kya hai?", "tumhe kis ne banaya?", "क्या हाल है", "کیا حال ہے"])
assert not any(agent.URDU.search(t) for t in ["Is there a jarvis folder there?", "Open the main file", "What's the time?"])
assert [agent.reply_lang(t) for t in ["0", "baramulla", "Chrome kholo", "What's the time?"]] == ["ur", "ur", "ur", "en"]  # garbled speech from real use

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
    saved_confirm, core.confirm, approve[0], asked[:] = core.confirm, lambda command: asked.append(command) or approve[0], True, []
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
