"""Microphone in and voice out, both the way Stonic AI does it: live ears (gemini-3.5-transcribe-live, with Agent.transcribe as the fallback)
and an expressive voice (Gemini 3.8 TTS, with Edge TTS as the last resort)."""
import array, asyncio, contextlib, difflib, io, json, math, queue, re, threading, time, wave
from concurrent.futures import ThreadPoolExecutor
import edge_tts
import numpy as np
import sounddevice as sd
from google import genai
from google.genai import types
from . import core, echo, history, vad

RATE = 16000


def _mapper(kind):
    """Windows' "Sound Mapper" device for "input" or "output": every stream JARVIS opens on it goes to the mic or speaker Windows uses
    at that moment, so a headset plugged in or out needs no restart. Elsewhere PortAudio's default (None)."""
    mme = next((h for h in sd.query_hostapis() if h["name"] == "MME"), None)
    return next((i for i in mme["devices"] if sd.query_devices(i)[f"max_{kind}_channels"]), None) if mme else None


MIC, SPEAKER = _mapper("input"), _mapper("output")
# "ruko", "bas karo", "stop", in Latin, Urdu or Hindi letters, as the first word after "Jarvis"; "Chrome band karo" is an order, not a stop
STOP = re.compile(r"^\W*(ruk\w*|roko|bas|band|chup\w*|khamosh\w*|stop\w*|enough|cancel|رک\S*|روکو|بس|بند|چپ|سٹاپ|اسٹاپ|रुक\S*|रोको|बस|बंद|चुप|स्टॉप)(\W|$)", re.I)
# the words that may follow it: "bas karo yaar", "stop it now", "ruko ek minute". With any other word it is an order ("stop the music",
# "bas, start karo"), which was taken for a stop and ended the task (15 Dec)
STOP_TAIL = frozenset("""kar karo kardo karein kijiye do dein de den ja jao jaiye jayen ho hojao raho rahein reh ab abhi yaar yar bhai please plz zara
ek minute minat min second sec it now talking speaking working sab kuch hai na hi itna theek ok okay gaya bohat bahut mat bolo
کر کرو کردو کریں دو دیں جا جاؤ جاو جائیں ہو رہو اب ابھی یار بھائی پلیز ذرا زرا ایک منٹ سیکنڈ سب کچھ ہے نا ہی اتنا ٹھیک گیا بہت مت بولو
कर करो करें दो दें जा जाओ हो रहो अब अभी यार भाई प्लीज प्लीज़ ज़रा जरा एक मिनट सेकंड सब कुछ है ना ही इतना ठीक गया बहुत मत बोलो""".split())
# "aage bolo", "jaari rakho", "go on"; and the small words of someone who listens
# the same order with more words after it: "stop karo yaar, tum kya kar rahe ho", "ruko, pehle Downloads kholo"; not the name of a thing
# ("stop wala button"), nor its opposite ("ruko mat")
STOP_FIRST = re.compile(r"""(?:(?:stop|اسٹاپ|سٹاپ|स्टॉप)\s(?:stop|it|now|اسٹاپ|سٹاپ|स्टॉप|KARO)
    |(?:bas|بس|बस)\s(?:KARO)|(?:ruk|رک|रुक)\s(?:ja|jao|jaiye|jayen|jaein|جا|جاؤ|جاو|جائیں|जा|जाओ|जाइए)
    |ruko|rukiye|rukein|roko|رکو|رکیے|رکیں|روکو|रुको|रुकिए|रुकिये|रुकें|रोको)(?!\s(?:mat|wal[aei]|مت|وال[اےی]|मत|वाल[ाेी]))(?:\s|$)""".replace("KARO", r"ka?ro|kar\s?(?:do|dein|den|de)|karein|karen|kijiye|کرو|کر\s?(?:دو|دیں)|کریں|करो|कर\s?(?:दो|दें)|करें"), re.X)
GO_ON = frozenset("""aage agay aagay bolo bolte bolti raho batao batate jari jaari rakho rakhein continue go on carry phir
آگے بولو بولتے بولتی رہو بتاؤ جاری رکھو رکھیں پھر आगे बोलो बोलते बोलती रहो बताओ जारी रखो फिर""".split())
NOD = GO_ON | frozenset("""haan han hanji haanji ji jee hmm hmmm hm mhm mm uh huh acha achha accha theek thik hai ok okay sahi bilkul yes yeah yep right
good great nice wah zabardast ab abhi ہاں جی ہم ہوں ہمم اچھا ٹھیک ہے اوکے صحیح بالکل واہ زبردست اب ابھی
हाँ हां जी हम्म हूँ अच्छा ठीक है ओके सही बिल्कुल बिलकुल वाह ज़बरदस्त जबरदस्त अब अभी""".split())
WAKE = re.compile(r"j+[aeo]+r+\s?[vw]+[iey]*[sz]|جار\s?و\S{0,2}[سز]|जा?र्?\s?व\S{0,2}स", re.I)  # "Jarvis" as the live ears spell it: Latin, Urdu or Hindi letters

# Voice out, the way Stonic AI does it (refrences jarvis/stonic-analysis/01-voice-mouth.md)
VOICE = {"female": "Aoede", "male": "Charon"}
TTS_MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")  # full emotion, but a small request limit per key
LIVE_MODEL = "gemini-3.8-live"  # no request limit, flatter tone: Stonic's "Standard" voice, used when every key is out of TTS requests
LIVE_RULE = ("You are the voice of JARVIS, a lively and warm assistant. Each message holds one or more pairs: DELIVERY says how to sound, "
             "LINE gives the exact words. Speak every LINE in order, word for word as written, and perform its DELIVERY with real feeling, "
             "like a voice actor: real excitement, real warmth, a smile or a sigh you can hear. "
             "Never say DELIVERY or the delivery itself, and never answer, add or change anything. ")
# Replies are Roman Urdu: without this the voice sometimes read it as English words, with an English accent (heard 2026-12-14)
ACCENT = ("Read Roman Urdu (Urdu written in Latin letters) as natural Pakistani Urdu, the way it is spoken in Pakistan, never with an "
          "English accent; English words keep their English pronunciation")
LIVE_RULE += ACCENT + "."
OUT_RATE = 24000  # both send 16-bit mono PCM at 24 kHz
SOUNDS = frozenset(  # the TTS model's own sounds; "[laughs]", "[Sigh]", "[soft chuckle]" map onto these
    "argh, breath, heavy breath, exhales, cackle, cheer, chuckle, cough, cry, gasp, giggle, groan, growl, grunt, grr, hiss, laugh, "
    "moan, pant, pff, phew, scream, shout, shriek, sigh, sneeze, snicker, snort, sob, throat-clearing, tsk, whimper, whispers, yawn, "
    "short pause, long pause".split(", "))
TAG = re.compile(r"\[([A-Za-z][A-Za-z ,'\-]{0,80})\]")  # "[soft and slow]" or "[sigh]"; "[1, 2]" is text, not a mark
# Free tier (seen 2026-12-11): 3 TTS requests a minute and 10 a day per key and model, so a whole reply goes in one request;
# five keys and two models give ~100 expressive replies a day before Live takes over.
FRAME = OUT_RATE // 10 * 2  # 0.1 s of audio: played one at a time, so the robot's glow follows the voice
SAID = 4000  # bytes of audio a letter of the reply takes, about: only to guess how far a line got whose sound hasn't all come in yet
REST = core.ROOT / ".voice-rest.json"  # keys out for the day stay out after a restart, instead of costing ~0.4 s each on the next reply
# key number -> Gemini client on the v1alpha API (v1beta doesn't serve the voice models); (key, model) -> time it may be used again
_clients = {}
_rest = {(int(k.split("|", 1)[0]), k.split("|", 1)[1]): t
         for k, t in (json.loads(REST.read_text()) if REST.exists() else {}).items() if t > time.time()}


def _rms(pcm):
    samples = array.array("h", pcm)
    return math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))


def level(pcm):
    """How loud the speech in a 16 kHz recording is, in dB: its loudest 0.1 s blocks (90th percentile), so pauses don't pull it down.
    On the HP headset the user's own words measured 50-61 dB, noise 12-32 dB (2026-12-14)."""
    blocks = np.frombuffer(pcm, np.int16)[:len(pcm) // 2 // 1600 * 1600].astype(np.float64).reshape(-1, 1600)
    return float(20 * np.log10(np.percentile(np.sqrt((blocks ** 2).mean(1)), 90) + 1e-9)) if len(blocks) else 0.0


def _called(word):
    """Whether this may be "Jarvis" misheard: "Garmi", "Jaris", "Marzi" (15 Dec). Only good for judging a word before "ruk"."""
    return len(word) > 3 and any(r in word and difflib.SequenceMatcher(None, word, name).ratio() >= 0.5
                                 for r, name in (("r", "jarvis"), ("ر", "جاروس"), ("र", "जार्विस")))


def _words(text):
    """The words of what was heard, without "Jarvis" and punctuation."""
    return [w for w in (w.strip(".,!?؟۔،।…\"'“”‘’-").lower() for w in WAKE.sub(" ", text).split()) if w]


def is_nod(text):
    """Only a sign of listening ("hmm", "acha theek hai") or "go on" ("aage bolo"): nothing that JARVIS should break off its talk for."""
    words = _words(text)
    return bool(words) and all(w in NOD for w in words)


def is_go_on(text):
    """"Haan, ab aage bolo": after a stop, JARVIS's talk is wanted after all."""
    return is_nod(text) and not GO_ON.isdisjoint(_words(text))


def _uncalled(words):
    """(the words without a misheard "Jarvis" at the start, how many that were)."""
    heard = 0
    while heard < min(2, len(words) - 1) and _called(words[heard]):
        heard += 1
    return words[heard:], heard


def stops_first(text):
    """An order to stop with more words after it: the running task ends, and the whole message then goes to the brain."""
    return bool(STOP_FIRST.match(" ".join(_uncalled(_words(text))[0])))


# an order to stop everything at once, the background jobs and downloads too: "sab kaam rok do", "stop everything". "Sab band karo" without
# "kaam" is none: the windows or the lights may be meant
ALL = frozenset("sab sabhi saare sare saray saara sara tamam everything all سب سبھی سارے سارا تمام सब सभी सारे सारा तमाम".split())
JOBS = frozenset("kaam kaamon kam work jobs tasks کام کاموں काम कामों".split())
HALTS = re.compile(r"rok\w*|ruk\w*|stop\w*|cancel\w*|روک\S*|رک\S*|رکو|کینسل|سٹاپ|اسٹاپ|रोक\S*|रुक\S*|कैंसिल|स्टॉप", re.I)
CLOSES = frozenset("band بند बंद".split())
NEVER = frozenset("mat na مت نہ मत ना".split())
# only JARVIS's voice: "chup ho jao", "apni awaaz band karo", "bolna band karo"; its work goes on
HUSH = re.compile(r"(?:(?:apni|اپنی|अपनी)\s)?(?:(?:awaa?z|bolna|آواز|بولنا|आवाज़?|बोलना)\s(?:band|بند|बंद)|chup\w*|khamosh\w*|quiet|hush|چپ|خاموش\S*|चुप|ख़?ामोश)(?=\s|$)", re.I)


def stops_all(text):
    """An order to end everything that runs, and nothing else."""
    words = _uncalled(_words(text))[0]
    halts = any(HALTS.fullmatch(w) for w in words) or not CLOSES.isdisjoint(words) and not JOBS.isdisjoint(words)
    return halts and not ALL.isdisjoint(words) and NEVER.isdisjoint(words) and all(
        w in STOP_TAIL or w in ALL or w in JOBS or w in CLOSES or HALTS.fullmatch(w) or w in ("ko", "ke", "کو", "को") for w in words)


def hushes(text):
    """An order to JARVIS to be quiet, and nothing else."""
    words = " ".join(_uncalled(_words(text))[0])
    return bool(m := HUSH.match(words)) and all(w in STOP_TAIL for w in words[m.end():].split())


def named(text):
    """Whether JARVIS is called by name, also by what the ears make of it at the start."""
    return bool(WAKE.search(text)) or _uncalled(_words(text))[1] > 0


def is_stop(text):
    """An order to stop and nothing else ("Jarvis ruko", "bas karo"), not a message that happens to start with "bas"."""
    words, heard = _uncalled(_words(text))
    if heard and words[0] in ("band", "بند", "बंद"):
        return False  # "... band karo": what was taken for the name may be the thing to close
    return bool(words) and bool(STOP.match(words[0])) and all(w in STOP_TAIL or STOP.match(w) for w in words[1:])


def _mic():
    """The mic's sound, 0.1 s at a time, each with the moment it came, for as long as it is asked for. A mic that stops sending is opened again
    at once: the user's headset did so six times on 14 and 16 Dec, for no reason Windows noted, and sent again once reopened. One that stays
    silent after that is gone: an error."""
    came = True
    while came:
        came, blocks, start = False, queue.Queue(), time.monotonic()
        with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 10, device=MIC,
                               callback=lambda data, *_: blocks.put((bytes(data), time.monotonic()))) as stream:
            try:
                while True:
                    yield blocks.get(timeout=1 if came else 2)
                    came = True
            except queue.Empty:
                state = "band"
                with contextlib.suppress(sd.PortAudioError):  # a dead stream may not even say how it is
                    state = "chalu" if stream.active else "band"
                if came:
                    core.log("mic", f"Mic {time.monotonic() - start:.0f} s chal kar chup ho gaya (Windows ke mutabiq {state}): foran dobara khol raha hoon")
    raise RuntimeError("mic se awaaz aani band ho gayi (device nikal gaya?)")


def record(stopped, hold=False, wait=False, speech=None, over=lambda audio, quiet: quiet >= 0.9, level=300, max_seconds=30):
    """Record 0.1 s blocks until stopped() is true or max_seconds. Without hold it also ends when over(the audio, seconds of silence since
    the last speech) says so, or after 8 s with no speech (30 s when hands-free waits, so a mic plugged in meanwhile is picked up on the next open).
    From the first word on, speech(pcm) gets the audio as it comes, starting with the 0.5 s before that word.
    JARVIS's own voice is taken out of each block (echo.py); Silero tells speech from noise (vad.py), else loudness does.
    A mic that is gone is an error, unless something was said already: then that is returned, and the next recording tells.
    Returns 16 kHz int16 PCM, or None if nobody spoke."""
    # shortcut: the loudness fallback is a fixed level, measured on the HP DHE-8008U headset (room noise RMS 0-70); tune `level` for another mic
    audio, spoke, quiet, n, fed = bytearray(), False, 0, 0, 0
    detector = vad.Detector() if vad.on() else None
    with contextlib.closing(_mic()) as mic:
        while not stopped() and len(audio) < max_seconds * RATE * 2:
            try:
                block = next(mic)
            except (RuntimeError, sd.PortAudioError) as e:
                if not spoke:
                    raise
                core.log("err", f"Mic: {e}; jo suna ja chuka tha woh rakh liya")
                break
            block = echo.clean(*block)
            rms = _rms(block)
            loud = detector.speech(block) if detector else rms > level
            core.emit("level", value=round(min(rms / 2500, 1), 2), mic=True)  # the robot glows with the voice it hears
            spoke, quiet, n = spoke or loud, 0 if loud else quiet + 1, n + 1
            audio += block
            if not spoke and not hold:
                del audio[:-RATE]  # keep 0.5 s from before the first word, not minutes of silence
                if n > (300 if wait else 80):
                    break
                continue
            if speech:
                speech(bytes(audio[fed:]))
                fed = len(audio)
            if not hold and over(audio, quiet / 10):
                break
    core.emit("level", value=0, mic=True)
    return bytes(audio) if spoke or (hold and len(audio) > RATE) else None


def agree(words, others):
    """Whether two listeners heard the same: half or more of these words stand in the other's too, in order, by their sound, so whatever the
    script. One speech of 52 s heard by two (16 Dec): 50-100% of every ten words; 300 pairs of different sentences: 44% at most."""
    a, b = ([s for w in history.words(text) if (s := history.sound(w))] for text in (words, others))
    return bool(a) and sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()) * 2 >= len(a)


def peak(pcm):
    """Loudest sample: clear speech into the headset is ~10000, a mumble or noise ~800."""
    return max(map(abs, array.array("h", pcm)), default=0)


def wav(pcm):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return out.getvalue()


# Ears, the way Stonic AI hears (refrences jarvis/stonic-analysis/02-ears-stt.md): the speech streams to Google while it is spoken.
# On the user's real recordings the final text came ~0.5 s after the last word, in Roman Urdu with these hints, and noise got no text at all.
STT_MODEL = "gemini-3.5-transcribe-live"
STT_CONFIG = types.LiveConnectConfig(response_modalities=[types.Modality.TEXT], input_audio_transcription=types.AudioTranscriptionConfig(
    language_hints=types.LanguageHints(language_codes=["ur-PK", "en-US"])))
FINAL_WAIT = 2.5  # seconds to wait for the final text after the speech ends; Google sends nothing for noise, so no text by then = nothing said
SETTLED = 1.9  # after a pause Google finishes a sentence by itself, before the end: with nothing unfinished this long after the last speech, nothing more comes


class Ears:
    """feed() the speech while it is spoken, then finish(): the text is ready ~0.5 s after the last word, not after a whole upload."""

    def __init__(self, heard=lambda words: None, wait=None):  # heard(the words so far), several times a second while the user speaks
        self._blocks, self._done, self._sent, self.text, self.error = queue.Queue(), threading.Event(), False, "", None
        self.quiet, self._wait = 0.9, wait or FINAL_WAIT  # seconds of silence the recording ended with
        self.whole = True  # whether Google finished the text; False: it is as far as it had got, perhaps half of what was said
        threading.Thread(target=self._thread, args=(heard,), daemon=True).start()

    def feed(self, pcm):
        """16 kHz int16 audio; None ends the speech."""
        self._blocks.put(pcm)

    def finish(self):
        """What was said, '' for noise. Raises if no key could listen; then the batch way writes the recording down."""
        self.feed(None)
        if not self._done.wait(10):
            raise TimeoutError("live listening hung")
        if self.error:
            raise self.error
        return self.text

    def _thread(self, heard):
        try:
            asyncio.run(self._listen(heard))
        except Exception as e:
            self.error = e
        self._done.set()

    async def _listen(self, heard):
        for i in range(len(core.KEYS)):
            if _rest.get((i, STT_MODEL), 0) > time.time():
                continue
            try:
                async with _client(i).aio.live.connect(model=STT_MODEL, config=STT_CONFIG) as session:
                    return await self._stream(session, heard)
            except Exception as e:
                _rest_after(i, STT_MODEL, e)
                if self._sent:  # the speech already went to this key, so another key would get only its end
                    raise
                core.log("err", f"Live sunna · key {i + 1}: {str(e)[:90]}, agli key")
        raise RuntimeError("no Gemini key could listen")

    def _next(self):
        try:
            return self._blocks.get(timeout=40)
        except queue.Empty:  # the recording broke off without finish(): end the line instead of waiting forever
            return None

    async def _stream(self, session, heard):
        finals, interim, ended = [], "", asyncio.Event()

        async def receive():
            nonlocal interim
            async for message in session.receive():
                content = message.server_content
                if content and content.interim_input_transcription and content.interim_input_transcription.text:
                    interim = content.interim_input_transcription.text  # the sentence so far, growing as it's spoken
                    heard(" ".join(finals + [interim]))
                if content and content.input_transcription and content.input_transcription.text:
                    finals.append(content.input_transcription.text)
                    interim = ""
                    if ended.is_set():
                        return

        listening = asyncio.create_task(receive())
        try:
            while (pcm := await asyncio.to_thread(self._next)) is not None:
                self._sent = True  # set before sending: a block lost to a broken send means the batch way must take the whole recording
                await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=f"audio/pcm;rate={RATE}"))
            await session.send_realtime_input(audio_stream_end=True)  # "write it down now"
            ended.set()
            end = time.time()
            while not listening.done() and time.time() < end + self._wait and not (finals and not interim and time.time() > end + SETTLED - self.quiet):
                await asyncio.sleep(0.05)
            if listening.done():
                listening.result()  # a broken line raises here, and the batch way takes over
        finally:
            listening.cancel()
        self.text, self.whole = " ".join(finals + [interim]).strip(), not interim  # words still unfinished at the timeout were spoken too


def hear(pcm):
    """A whole recording through the live ears at once: 4 s for 7 s of speech (16 Dec), also while the other models are busy."""
    ears = Ears(wait=8)  # nothing was sent while it was spoken, so the text comes later than usual
    ears.quiet = 0
    ears.feed(pcm + bytes(RATE * 2))  # sent at once, a sentence is only finished when a second of silence follows it
    return ears.finish()


def plain(text):
    """The reply without its [tone] and [sound] marks: for the chat, and for voices that would read them out."""
    return " ".join(TAG.sub(" ", text).split())


def _sound(name):
    """'laughs' / 'sigh' / 'pause' / 'soft chuckle' -> the model's sound name, else None (then it's a tone)."""
    stem = name.removesuffix("ing")
    for candidate in (name, name.removesuffix("s"), stem, stem + "e", "short " + name):
        if candidate in SOUNDS:
            return candidate
    words = name.split()
    return _sound(words[1]) if len(words) == 2 else None  # "[deep sigh]"; a longer mark is a tone


def directions(text):
    """'[soft and slow] Sir... [sigh] afsos hai. [steady] Main yahin hoon.'
    -> [('soft and slow', 'Sir... <sigh> afsos hai.'), ('steady', 'Main yahin hoon.')]: a tone lasts until the next one."""
    parts, style, said, at = [], "", "", 0
    for m in TAG.finditer(text):
        said += text[at:m.start()]
        at, mark = m.end(), m.group(1).strip().lower()
        if sound := _sound(mark):
            said += f"<{sound}>"
            continue
        if any(c.isalnum() for c in said):
            parts.append((style, " ".join(said.split())))
        said, style = "", "" if mark in ("neutral", "normal") else mark
    said += text[at:]
    if any(c.isalnum() for c in said):
        parts.append((style, " ".join(said.split())))
    return parts


def _client(i):
    """Made on first use: each takes ~1 s (its own SSL setup), so making all five before the first reply held it up ~5 s."""
    if i not in _clients:
        _clients[i] = genai.Client(api_key=core.KEYS[i], http_options=types.HttpOptions(api_version="v1alpha", timeout=30_000))
    return _clients[i]


def warm():
    """Make every key's client now (JARVIS calls this at start, in the background)."""
    for i in range(len(core.KEYS)):
        _client(i)


def _wait(error):
    """Seconds Google asks to wait after a 429; a minute for anything else (bad key, model down)."""
    m = re.search(r"'retryDelay': '(\d+)", str(getattr(error, "details", "")))
    return int(m.group(1)) if m and getattr(error, "code", 0) == 429 else 60


def _rest_after(key, model, error):
    """Rest this key on this model as long as Google asks; a whole-day rest is saved for the next start."""
    _rest[(key, model)] = time.time() + _wait(error)
    if _wait(error) > 600:
        REST.write_text(json.dumps({f"{k}|{m}": t for (k, m), t in _rest.items()}))


def _tts(client, model, parts, voice):
    """One request for the whole reply: each (tone, line) is its own part with its own style (first audio ~0.5 s, no gaps between tones)."""
    contents = [{"role": "user", "parts": [{"text": line, "speech_metadata": {"style": f"{style}; {ACCENT}" if style else ACCENT}}
                                           for style, line in parts]}]
    config = types.GenerateContentConfig(response_modalities=["AUDIO"],
                                         speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(voice=voice)))
    for chunk in client.models.generate_content_stream(model=model, contents=contents, config=config):
        for p in (chunk.candidates[0].content.parts if chunk.candidates and chunk.candidates[0].content else None) or []:
            if p.inline_data and p.inline_data.data:
                yield p.inline_data.data


def _live(client, model, parts, voice):
    """Gemini Live reads the reply out, as Stonic sends it: DELIVERY and LINE for each tone. It is async only,
    so a thread runs it and hands the audio over as it comes."""
    chunks, end = queue.Queue(), object()
    async def run():
        config = {"response_modalities": ["AUDIO"], "system_instruction": LIVE_RULE,
                  "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": voice}}}}
        async with client.aio.live.connect(model=model, config=config) as session:
            lines = "\n\n".join(f"DELIVERY: {style or 'natural and warm'}\nLINE: {re.sub(r'<[^>]+>', '', line)}"  # Live would read "<sigh>" out
                                for style, line in parts)
            await session.send_client_content(turns={"role": "user", "parts": [{"text": lines}]}, turn_complete=True)
            async for m in session.receive():
                if m.data:
                    chunks.put(m.data)
                if m.server_content and m.server_content.turn_complete:
                    break
    def worker():
        try:
            asyncio.run(run())
        except Exception as e:
            chunks.put(e)
        chunks.put(end)
    threading.Thread(target=worker, daemon=True).start()
    while (item := chunks.get(timeout=40)) is not end:
        if isinstance(item, Exception):
            raise item
        yield item


def _audio(parts, voice):
    """Audio chunks of a reply, and the model speaking: each key on each TTS model, then Gemini Live on each key."""
    for model, speak_with in [(m, _tts) for m in TTS_MODELS] + [(LIVE_MODEL, _live)]:
        for i in range(len(core.KEYS)):
            if _rest.get((i, model), 0) > time.time():
                continue
            spoke = False
            try:
                for pcm in speak_with(_client(i), model, parts, voice):
                    spoke = True
                    yield pcm, model
                if spoke:
                    return
            except Exception as e:
                if spoke:
                    raise  # half the line is already out: starting it again would repeat it
                _rest_after(i, model, e)
                core.log("tts", f"key {i + 1} {model}: {str(e)[:120]}")
    raise RuntimeError("no Gemini key could speak this line")


def _gap(audio, at, queued):
    """Where a voice that was silenced at `at` goes on: at the quietest moment of the last second that was heard, so that no word starts in
    its middle. queued: seconds of audio the speaker had taken but not yet played."""
    step, end = OUT_RATE // 20 * 2, max(0, at - round(queued * OUT_RATE) * 2)
    return min(range(end - step, max(0, end - OUT_RATE * 2) - 1, -step), key=lambda i: _rms(audio[i:i + step]), default=0)


def _unsaid(text, heard):
    """The words of a line after this share (0-1) of its sound, from the start of the word that was cut."""
    words = plain(text)
    return words[words.rfind(" ", 0, round(len(words) * heard)) + 1:] if heard < 1 else ""


def say(text, gender, stopped, started=lambda: None, held=lambda: False, cut=lambda rest: None):
    """Speak a reply in Stonic AI's voice while the audio streams in. stopped() cuts it off at once, and cut(rest) gets the words the user
    didn't hear. While held() it is silent; then it goes on from where it was. started() is called at its first sound, and when it goes on.
    Returns the model that spoke. Raises if not a word could be said, so the caller can use another voice."""
    parts = directions(text)
    if not parts:
        return None
    chunks, left = queue.Queue(), threading.Event()

    def fetch():  # apart from the playing, so the sound goes on coming in while the voice is held
        try:
            for item in _audio(parts, VOICE[gender]):
                if left.is_set():
                    return
                chunks.put(item)
            chunks.put(None)
        except Exception as e:
            chunks.put(e)

    threading.Thread(target=fetch, daemon=True).start()
    model, coming, audio, at, whole, silent = None, None, bytearray(), 0, False, False
    with sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16", device=SPEAKER) as out:
        try:
            while not whole or at < len(audio):
                over = stopped()
                if not whole and (len(audio) - at < FRAME or over or not chunks.empty()):
                    try:
                        item = chunks.get(timeout=0 if over else 0.05)
                        if isinstance(item, Exception):
                            raise item
                        if whole := item is None:
                            continue
                        coming = item[1]
                        audio += item[0]
                        continue
                    except queue.Empty:
                        if not over and len(audio) - at < FRAME:
                            continue
                if over or held():
                    if at and not silent:
                        out.abort()  # else what the speaker has taken already would still play
                        echo.stopped()
                        core.emit("level", value=0)
                        at, silent = _gap(audio, at, out.latency), True
                    if over:
                        if model:
                            cut(_unsaid(text, at / (len(audio) if whole else max(len(audio), len(plain(text)) * SAID))))
                        return model
                    time.sleep(0.05)
                    continue
                if silent:
                    out.start()
                if silent or model is None:
                    started()
                model, silent, pcm = coming, False, bytes(audio[at:at + FRAME])
                at += len(pcm)
                echo.played(pcm)  # before the write: once written it may already be playing
                out.write(pcm)
                core.emit("level", value=round(min(_rms(pcm) / 5000, 1), 2))
        except Exception:
            if model is None:
                raise
            core.log("err", "Awaaz beech mein ruk gayi")
        finally:
            left.set()
    core.emit("level", value=0)
    return model


def echo_test(seconds=3):
    """Settings > Echo > Test: a soft hiss from the speaker for `seconds` while the mic listens. Says how loud it came into the mic over the
    room's own sound, and how much echo cancellation took out of it (dB). Nothing goes to the cloud."""
    if echo.EchoCanceller is None:
        return {"text": f"Echo cancellation ka package nahi chala: {echo.MISSING}"}
    t = np.arange(int(seconds * OUT_RATE)) / OUT_RATE
    noise = np.random.default_rng().standard_normal(len(t)) * 1500 * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))  # every pitch, so it can learn them all
    hiss = noise.clip(-32767, 32767).astype(np.int16).tobytes()
    blocks, line, canceller = [], echo.Timeline(), echo.EchoCanceller(RATE)  # its own: hands-free may be listening at the same time
    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 10, device=MIC,
                           callback=lambda data, *_: blocks.append((bytes(data), time.monotonic()))):
        with sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16", device=SPEAKER) as out:
            time.sleep(0.6)  # the room's own sound first
            start = time.monotonic()
            for at in range(0, len(hiss), FRAME):
                line.played(hiss[at:at + FRAME], OUT_RATE)
                echo.played(hiss[at:at + FRAME])  # hands-free, if it is listening, takes it out too
                out.write(hiss[at:at + FRAME])
        time.sleep(0.3)  # the last of the echo
    cleaned = [echo.clean(b, at, canceller, line) for b, at in blocks]  # in order: it learns the room as it goes
    late = [i for i, (_, at) in enumerate(blocks) if start + seconds / 2 < at <= start + seconds]  # by then it has learned
    level = lambda pcms: 20 * math.log10(max(_rms(b"".join(pcms)), 1))
    room = level([b for b, at in blocks if at < start])
    heard = level([blocks[i][0] for i in late]) - room
    removed = heard + room - level([cleaned[i] for i in late])
    if heard < 6:
        text = "Mic ne speaker ki awaaz nahi suni (headset jaisa): yahan echo ka masla nahi."
    else:
        text = (f"Mic ne speaker ki awaaz suni (kamre se {heard:.0f} dB oonchi); echo cancellation ne {removed:.0f} dB kam ki."
                + (" Theek hai." if removed >= 20 else " Yeh kam hai: speaker ki awaaz halki karein ya mic speaker se door rakhein.")
                + ("" if core.settings["echo"] else " Echo cancellation abhi band hai, is liye JARVIS ko apni awaaz sunai degi."))
    echo.last_test = {"heard": round(heard, 1), "removed": round(removed, 1), "text": text, "at": time.strftime("%H:%M")}
    core.log("sys", f"Echo test · {echo.device('In')} / {echo.device('Out')} · {text}")
    return echo.last_test


def speak(text, voice):
    """Text to MP3 bytes with a free Microsoft Edge voice."""
    async def run():
        return b"".join([c["data"] async for c in edge_tts.Communicate(text, voice).stream() if c["type"] == "audio"])
    with ThreadPoolExecutor(1) as pool:  # own thread: once the browser tool ran, Playwright keeps an event loop busy on this one
        return pool.submit(asyncio.run, run()).result()
