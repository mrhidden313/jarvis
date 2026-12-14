"""Checks for JARVIS. Offline: .venv/Scripts/python test_jarvis.py   With Gemini (brain and voice), Edge TTS, Ollama and Chrome: add --live"""
import array, asyncio, contextlib, io, json, os, queue, re, shutil, sys, tempfile, threading, time, wave, zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-")  # the test run's memory, reminders and chats stay out of the real JARVIS Home
from google.genai import errors, types
from jarvis import agent, core, reminders, screen, tools, voice
from jarvis.agent import Agent

sys.stdout.reconfigure(encoding="utf-8")
core.LOG = Path(tempfile.gettempdir()) / "jarvis-test.log"  # keep test lines out of the real log
LIVE = "--live" in sys.argv
core.attach(lambda js: (e := json.loads(js[len("onJarvis("):-1]))["event"] == "log" and LIVE and print(f"   {e['kind']:6} {e['msg']}"))
approve, asked = [True], []
core.confirm = lambda command: asked.append(command) or approve[0]  # stands in for the Haan/Nahi dialog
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
core.settings["mode"] = "none"
assert tools.run_command(command="Set-Variable x 5; $x") == "5"
assert tools.run_command(command="Write-Output failed; exit 3") == "failed\n(exit code 3)"  # a failure says so, even with output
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
a.clients, said_lines[:], tools._said["at"] = [fake_step(busy_at=3), fake_step()], [], 0
assert a.ask("Ek project banao")[1] == "Ho gaya." and said_lines == ["Shuru!"] and len(a.history) == 4  # turn, call, result, reply
# stopped mid-task: the step under way finishes, no new step starts, and the history has no call left without its result
a.clients, said_lines[:], tools._said["at"] = [fake_step()], [], 0
assert a.ask("Ek project banao", stopped=lambda: bool(said_lines))[1] == "Ji, rok diya." and said_lines == ["Shuru!"]
assert [c.role for c in a.history[-4:]] == ["user", "model", "user", "model"] and "Stopped" in a.history[-1].parts[0].text
heard_turns = []  # overheard talk is marked, and the model may answer <quiet>
a.clients = [SimpleNamespace(models=SimpleNamespace(generate_content=lambda model, contents, config: heard_turns.append(contents[-1].parts[0].text) or
    types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part.from_text(text="<quiet>")]))])))]
assert a.ask("haan main aa raha hoon", kind="overheard")[1] == "<quiet>" and "open mic, no name" in heard_turns[0]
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
assert a.ask("Ek calculator bana do")[1] == "Ho gaya." and "called no tool" in heard[1] and len(heard) == 3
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
assert api._inbox.get_nowait() == (4, "Jarvis, Desktop pe kya hai?", "user")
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

# JARVIS Home: the test run writes only into its temporary folder
assert core.DATA == Path(os.environ["JARVIS_HOME"]) and all(d.is_dir() for d in (core.WORK, core.DOWNLOADS, core.CHATS))

# feature switches: a feature switched off in Settings takes its tool away; computer use and the worker start off
names = lambda: [f.__name__ for f in tools.active()]
assert len(tools.ALL) == 17 and "computer" not in names() and "worker" not in names() and "web_search" in names()
core.settings["search"], core.settings["computer"], core.settings["worker"] = False, True, True
assert "web_search" not in names() and "computer" in names() and "worker" in names()
assert "# Skill: the background worker" in Agent()._system()  # the worker's skill rides along only while the worker is on
core.settings["search"], core.settings["computer"], core.settings["worker"] = True, False, False
assert "# Skill:" not in Agent()._system()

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
assert "hidden" in tools.memory(action="add", note="Gmail ka password hai Farman@123 aur card 4111 1111 1111 1111")
saved = core.MEMORY.read_text(encoding="utf-8")
assert saved.startswith("<!--") and "- Chai bina cheeni peete hain\n" in saved and "Farman@123" not in saved and "4111" not in saved
assert "Chai bina cheeni" in Agent()._system() and "pakki memory" not in Agent()._system()  # the note at the top is for the user only
assert "Removed 1" in tools.memory(action="remove", note="CHAI") and "Chai" not in core.MEMORY.read_text(encoding="utf-8")
assert tools.memory(action="remove", note="chai").startswith("Error") and not list(core.DATA.glob("*.tmp"))
fake_key = "AIza" + "0" * 35  # built here, so no key-shaped text sits in the repository
assert tools.redact(f"key {fake_key} hai") == "key [hidden key] hai" and tools.redact("mera pin 4821 hai, OTP: 553201") == "mera pin [hidden] hai, OTP: [hidden]"
assert tools.redact("CNIC 17301-1234567-1, phone 0300 1234567, card 5555-5555-5555-4444") == "CNIC 17301-1234567-1, phone 0300 1234567, card [hidden card]"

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
assert "--- page 1 ---\nBijli ka bill 4500 rupay, aakhri tareekh 15 December" in tools.read_file(file=str(docs / "bill.pdf"))
from PIL import Image
Image.new("RGB", (200, 100), "white").save(docs / "scan.pdf")
looked, real_vision = [], tools.vision
tools.vision = lambda data, question, mime="image/jpeg": looked.append((data[:5], mime)) or "--- page 1 ---\nScanned bill 4500"
assert "Scanned bill 4500" in tools.read_file(file=str(docs / "scan.pdf")) and looked == [(b"%PDF-", "application/pdf")]
(docs / "purana.doc").write_bytes(b"x")
assert "save it as .docx" in tools.read_file(file=str(docs / "purana.doc"))

# keys for the computer tool
assert screen.parse_keys("ctrl+shift+s") == [0x11, 0x10, 0x53] and screen.parse_keys(" Win ") == [0x5B] and screen.parse_keys("alt + f4") == [0x12, 0x73]
try:
    screen.parse_keys("ctrl+banana")
    raise AssertionError("expected an unknown key to be refused")
except ValueError as e:
    assert "unknown key 'banana'" in str(e)

# computer use, with stand-ins for the mouse, keyboard and screenshot (nothing really moves): Gemini's point (0-1000, y first)
# becomes a click at that fraction of the desktop; the glow shows each step; moving the mouse takes over; risky clicks ask
hands, pointer, real_screen, real_overlay = [], [(500, 500)], {n: getattr(screen, n) for n in ("grab", "cursor", "click", "type_text")}, tools.overlay
screen.grab, screen.cursor = lambda: b"jpeg", lambda: pointer[0]
screen.click = lambda x, y, button="left", times=1: hands.append(("click", round(x, 3), round(y, 3), button, times))
screen.type_text = lambda text: hands.append(("type", text))
tools.overlay = SimpleNamespace(show=lambda step: hands.append(("show", step)), result=lambda ok: hands.append(("result", ok)), hide=lambda: None)
tools.vision = lambda data, question, mime="image/jpeg": '```json\n{"point": [250, 750]}\n```' if "Find this" in question else "Notepad is open."
core.settings["mode"], tools._hands["at"] = "none", None
assert tools.computer(action="look") == "Notepad is open." and not hands
assert tools.computer(action="click", target="the Save button") == "Did click on 'the Save button'."
assert hands == [("show", "Click: the Save button"), ("click", 0.75, 0.25, "left", 1), ("result", True)]
pointer[0], hands[:] = (900, 120), []  # the user grabbed the mouse
assert "user moved the mouse" in tools.computer(action="type", text="salam") and not hands
assert tools.computer(action="type", text="salam") == "Typed 5 characters." and ("type", "salam") in hands  # the user said go on
tools.vision = lambda data, question, mime="image/jpeg": '{"point": null}'
assert "not on the screen" in tools.computer(action="double_click", target="a purple elephant") and hands[-1] == ("result", False)
tools.vision = lambda data, question, mime="image/jpeg": '{"point": [1200, -5]}'
assert tools._aim("anything") == (0.0, 1.0)  # an answer off the edge stays on the screen
core.settings["mode"], approve[0], asked[:] = "risky", False, []
assert "said no" in tools.computer(action="click", target="the Send button") and asked == ["Screen: click the Send button"]
assert tools.computer(action="fly").startswith("Error")
for n, fn in real_screen.items():
    setattr(screen, n, fn)
tools.overlay, tools.vision, tools._hands["at"], asked[:] = real_overlay, real_vision, None, []

# YouTube: words find the top match, a link is used as it is; play opens Chrome; a download reports back as an event when it ends
opened, real_yt, real_startfile = [], tools._yt_search, os.startfile
tools._yt_search = lambda query, count: [{"id": "abc123", "title": "Naat", "channel": "Ch", "duration": 3725}][:count]
os.startfile = lambda item, arguments="": opened.append((item, arguments))
assert tools.youtube(action="play", query="koi achhi naat") == "Playing: Naat · Ch · 1:02:05 · https://www.youtube.com/watch?v=abc123"
assert tools.youtube(action="play", query="yeh chalao https://youtu.be/xyz?t=5") == "Playing: https://youtu.be/xyz?t=5"
assert opened == [("chrome", '"https://www.youtube.com/watch?v=abc123"'), ("chrome", '"https://youtu.be/xyz?t=5"')]
assert tools.youtube(action="play", query=" ").startswith("Error") and tools.youtube(action="dance", query="x").startswith("Error")
tools._yt_search = lambda query, count: []
assert tools.youtube(action="search", query="zzz").startswith("Nothing found") and tools.youtube(action="play", query="zzz").startswith("Error")
os.startfile, tools._yt_search = real_startfile, real_yt
import yt_dlp
class FakeYDL:
    def __init__(self, options):
        self.options = options
    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: None
    def extract_info(self, url, download):
        for hook in self.options["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": 60, "total_bytes": 100})
        return {"title": "Naat"}
    def prepare_filename(self, info):
        return str(core.DOWNLOADS / "Naat.webm")
def no_video(options):
    raise RuntimeError("Video unavailable")
events, real_event, real_ydl = [], core.event, yt_dlp.YoutubeDL
core.event, yt_dlp.YoutubeDL = events.append, FakeYDL
tools._yt_download("https://youtu.be/xyz", audio=True)
yt_dlp.YoutubeDL = no_video
tools._yt_download("https://youtu.be/gone", audio=False)
assert events == [f"Download finished: 'Naat' is saved as {core.DOWNLOADS / ('Naat.mp3' if shutil.which('ffmpeg') else 'Naat.webm')}",
                  "Download failed (https://youtu.be/gone): Video unavailable"]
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
assert 7190 < core.away < 7300 and "you:** Salam\n\n" in (core.CHATS / f"{time.strftime('%Y-%m-%d')}.md").read_text(encoding="utf-8")

# events (a reminder due, a download done) wait their turn without stopping the work, and take the turn current when they run;
# a message overtaken by a newer one is skipped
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
assert ran == [(7, "Reminder due now: chai.", "event"), (7, "nayi baat", "user")]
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

def until(check, secs=10):
    end = time.time() + secs
    while not check() and time.time() < end:
        time.sleep(0.05)
    return check()

def received(method):
    return [m for m in map(json.loads, acp_log.read_text(encoding="utf-8").splitlines()) if m.get("method") == method]

# a job: the brief, the worker's rules, low effort and accept-edits go to agy; its report comes back as an event and is saved
out = tools.worker(action="start", task="Write a notes file", context="for the test", done_when="notes.md exists", folder="notes-test")
assert out.startswith(f"Started job w1 on the Antigravity CLI in {(core.WORK / 'notes-test').resolve()} (effort low)"), out
assert until(lambda: events) and "ended: done" in events[0] and "made it: Done when: notes.md exists" in events[0]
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
assert until(lambda: worker._jobs["w2"]["status"] == "running" and worker._jobs["w2"]["steps"])
assert "Already running as job w2" in tools.worker(action="start", task="slow  build a PAGE")
assert "plan 1/2 steps done" in tools.worker(action="status") and "Write index.html" in tools.worker(action="status", job="2")
assert "joins the running work" in tools.worker(action="message", job="w2", task="Make the title blue")
assert until(lambda: events) and worker._jobs["w2"]["status"] == "done" and "steered: Make the title blue" in worker._jobs["w2"]["report"]
assert received("session/set_config_option")[-1]["params"]["value"] == "medium"

# cancel: the turn ends as cancelled, and no report is spoken (the user already knows)
events.clear()
tools.worker(action="start", task="SLOW second page")
assert until(lambda: worker._jobs["w3"]["status"] == "running" and worker._jobs["w3"]["steps"])
assert tools.worker(action="cancel", job="w3") == "Stopping job w3."
assert until(lambda: worker._jobs["w3"]["status"] == "cancelled") and not events and "not running" in tools.worker(action="cancel", job="w3")

# approvals follow the Hifazat mode: risky + Nahi refuses the command, "never ask" allows it; never "always"
core.settings["mode"], asked[:], approve[0] = "risky", [], False
tools.worker(action="start", task="PERMISSION install packages")
assert until(lambda: events) and "permission reject-once" in worker._jobs["w4"]["report"] and "npm install" in asked[-1]
core.settings["mode"], events[:] = "none", []
tools.worker(action="start", task="PERMISSION again")
assert until(lambda: events) and "permission allow-once" in worker._jobs["w5"]["report"]
core.settings["mode"], asked[:], events[:] = "risky", [], []
tools.worker(action="start", task="PERMISSION SILENT refused")  # after a Nahi the worker stops without a report: JARVIS asks the user
assert until(lambda: events) and worker._jobs["w6"]["status"] == "needs_input" and "refused the worker's request: Run npm install" in events[0]
asked[:] = []

# CLI only: no SDK keys. A mid-job quota failure must say when the allowance refills.
events.clear()
tools.worker(action="start", task="QUOTA job")
assert until(lambda: events) and worker._jobs["w7"]["status"] == "failed"
assert "allowance is used up" in events[0] and worker.local_time(worker.quota()["reset"]) in events[0], events[0]
worker.quota = lambda: {"left": 0, "reset": "2026-12-13T14:16:05Z"}
assert "allowance is used up until" in tools.worker(action="start", task="anything") and "w8" not in worker._jobs
worker.quota = lambda: {"left": 0.4, "reset": ""}

# finished work continues in its own conversation, also after the agy process was closed (resumed, not replayed)
worker._acp.close()
events.clear()
assert "continues with your message" in tools.worker(action="message", job="w1", task="Add a title")
assert until(lambda: events) and worker._jobs["w1"]["status"] == "done" and "made it: Add a title" in worker._jobs["w1"]["report"]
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
    assert until(lambda: begin.called) and begin.call_count == 1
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
    assert until(lambda: events) and len(events) == 1 and job["id"] in events[0], (out, events)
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
        assert until(lambda: job["steps"]) and tools.worker(action="cancel", job=job["id"]).startswith("Stopping")
        assert until(lambda: job["status"] == "cancelled") and not events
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
        assert until(lambda: events) and job["status"] == "done" and sdk_calls[-1][0].conversation_id == job["session"]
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
worker.COMMAND, worker.quota, core.event = None, real_quota, real_event
print("offline checks passed")

if LIVE:
    core.KEYS = live_keys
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
