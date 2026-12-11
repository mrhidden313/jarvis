"""Checks for JARVIS. Offline: .venv/Scripts/python test_jarvis.py   With Gemini (brain and voice), Edge TTS, Ollama and Chrome: add --live"""
import array, asyncio, contextlib, io, json, os, queue, re, shutil, sys, tempfile, threading, time, wave, zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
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
assert a.ask("haan main aa raha hoon", kind="overheard")[1] == "<quiet>" and "open mic, no name" in heard_turns[0]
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

# feature switches: a feature switched off in Settings takes its tool away; computer use starts off
names = lambda: [f.__name__ for f in tools.active()]
assert len(tools.ALL) == 15 and "computer" not in names() and "web_search" in names()
core.settings["search"], core.settings["computer"] = False, True
assert "web_search" not in names() and "computer" in names()
core.settings["search"], core.settings["computer"] = True, False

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
assert tools.web_search(query="latest python") == ("Answer drawn from these results: Python 3.15 is the latest.\n\n"
                                                   "[1] Python Releases - https://www.python.org/downloads/\nPython 3.15.1 Dec 2026")
assert tavily_calls == [("/search", {"query": "latest python", "max_results": 5, "include_answer": True})]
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
tools._browser, tools._read, tools._tavily = real_browser, real_read, real_tavily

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
