"""Microphone in and voice out, both the way Stonic AI does it: live ears (gemini-3.5-transcribe-live, with Agent.transcribe as the fallback)
and an expressive voice (Gemini 3.8 TTS, with Edge TTS as the last resort)."""
import array, asyncio, io, json, math, queue, re, threading, time, wave
from concurrent.futures import ThreadPoolExecutor
import edge_tts
import sounddevice as sd
from google import genai
from google.genai import types
from . import core

RATE = 16000
# "ruko", "bas karo", "stop", in Latin, Urdu or Hindi letters, as the first word after "Jarvis"; "Chrome band karo" is an order, not a stop
STOP = re.compile(r"^\W*(ruk\w*|roko|bas|band|chup\w*|khamosh\w*|stop\w*|enough|cancel|رک\S*|روکو|بس|بند|چپ|سٹاپ|اسٹاپ|रुक\S*|रोको|बस|बंद|चुप|स्टॉप)(\W|$)", re.I)
WAKE = re.compile(r"j+[aeo]+r+\s?[vw]+[iey]*[sz]|جار\s?و\S{0,2}[سز]|जा?र्?\s?व\S{0,2}स", re.I)  # "Jarvis" as the live ears spell it: Latin, Urdu or Hindi letters

# Voice out, the way Stonic AI does it (refrences jarvis/stonic-analysis/01-voice-mouth.md)
VOICE = {"female": "Aoede", "male": "Charon"}
TTS_MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")  # full emotion, but a small request limit per key
LIVE_MODEL = "gemini-3.8-live"  # no request limit, flatter tone: Stonic's "Standard" voice, used when every key is out of TTS requests
LIVE_RULE = ("You are the voice of JARVIS, a lively and warm assistant. Each message holds one or more pairs: DELIVERY says how to sound, "
             "LINE gives the exact words. Speak every LINE in order, word for word as written, and perform its DELIVERY with real feeling, "
             "like a voice actor: real excitement, real warmth, a smile or a sigh you can hear. "
             "Never say DELIVERY or the delivery itself, and never answer, add or change anything.")
OUT_RATE = 24000  # both send 16-bit mono PCM at 24 kHz
SOUNDS = frozenset(  # the TTS model's own sounds; "[laughs]", "[Sigh]", "[soft chuckle]" map onto these
    "argh, breath, heavy breath, exhales, cackle, cheer, chuckle, cough, cry, gasp, giggle, groan, growl, grunt, grr, hiss, laugh, "
    "moan, pant, pff, phew, scream, shout, shriek, sigh, sneeze, snicker, snort, sob, throat-clearing, tsk, whimper, whispers, yawn, "
    "short pause, long pause".split(", "))
TAG = re.compile(r"\[([A-Za-z][A-Za-z ,'\-]{0,80})\]")  # "[soft and slow]" or "[sigh]"; "[1, 2]" is text, not a mark
# Free tier (seen 2026-12-11): 3 TTS requests a minute and 10 a day per key and model, so a whole reply goes in one request;
# five keys and two models give ~100 expressive replies a day before Live takes over.
FRAME = OUT_RATE // 10 * 2  # 0.1 s of audio: played one at a time, so the robot's glow follows the voice
REST = core.ROOT / ".voice-rest.json"  # keys out for the day stay out after a restart, instead of costing ~0.4 s each on the next reply
# key number -> Gemini client on the v1alpha API (v1beta doesn't serve the voice models); (key, model) -> time it may be used again
_clients = {}
_rest = {(int(k.split("|", 1)[0]), k.split("|", 1)[1]): t
         for k, t in (json.loads(REST.read_text()) if REST.exists() else {}).items() if t > time.time()}


def _rms(pcm):
    samples = array.array("h", pcm)
    return math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))


def is_stop(text):
    """A short order to stop ("Jarvis ruko", "bas karo"), not a longer message that happens to start with "bas"."""
    rest = WAKE.sub(" ", text)
    return bool(STOP.match(rest)) and len(rest.split()) <= 3


def record(stopped, hold=False, wait=False, speech=None, level=300, quiet_blocks=9, max_seconds=30):
    """Record 0.1 s blocks until stopped() is true or max_seconds. Without hold it also ends ~0.9 s after the speech stops,
    or after 8 s with no speech unless wait (hands-free waits). From the first word on, speech(pcm) gets the audio as it comes,
    starting with the 0.5 s before that word. Returns 16 kHz int16 PCM, or None if nobody spoke."""
    # shortcut: fixed loudness level, measured on the HP DHE-8008U headset (room noise RMS 0-70); tune `level` if another mic never stops or never starts
    blocks, audio, spoke, quiet, n, fed = queue.Queue(), bytearray(), False, 0, 0, 0
    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 10,
                           callback=lambda data, *_: blocks.put(bytes(data))):
        while not stopped() and len(audio) < max_seconds * RATE * 2:
            block = blocks.get(timeout=2)
            loud = (rms := _rms(block)) > level
            core.emit("level", value=round(min(rms / 2500, 1), 2), mic=True)  # the robot glows with the voice it hears
            spoke, quiet, n = spoke or loud, 0 if loud else quiet + 1, n + 1
            audio += block
            if not spoke and not hold:
                del audio[:-RATE]  # keep 0.5 s from before the first word, not minutes of silence
                if n > 80 and not wait:
                    break
                continue
            if speech:
                speech(bytes(audio[fed:]))
                fed = len(audio)
            if not hold and quiet >= quiet_blocks:
                break
    core.emit("level", value=0, mic=True)
    return bytes(audio) if spoke or (hold and len(audio) > RATE) else None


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
SETTLED = 1.0  # after a pause Google finishes a sentence by itself, before the end: with nothing unfinished this long after the end, nothing more comes


class Ears:
    """feed() the speech while it is spoken, then finish(): the text is ready ~0.5 s after the last word, not after a whole upload."""

    def __init__(self, heard=lambda words: None):  # heard(the words so far), several times a second while the user speaks
        self._blocks, self._done, self._sent, self.text, self.error = queue.Queue(), threading.Event(), False, "", None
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
            while not listening.done() and time.time() < end + FINAL_WAIT and not (finals and not interim and time.time() > end + SETTLED):
                await asyncio.sleep(0.05)
            if listening.done():
                listening.result()  # a broken line raises here, and the batch way takes over
        finally:
            listening.cancel()
        self.text = " ".join(finals + [interim]).strip()  # words still unfinished at the timeout were spoken too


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
    contents = [{"role": "user", "parts": [{"text": line} | ({"speech_metadata": {"style": style}} if style else {}) for style, line in parts]}]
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


def say(text, gender, stopped, started=lambda: None):
    """Speak a reply in Stonic AI's voice while the audio streams in; stopped() cuts it off at once.
    Returns the model that spoke. Raises if not a word could be said, so the caller can use another voice."""
    model, parts = None, directions(text)
    if not parts:
        return None
    with sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16") as out:
        try:
            for pcm, model_now in _audio(parts, VOICE[gender]):
                for at in range(0, len(pcm), FRAME):
                    if stopped():
                        out.abort()  # leaving the block would wait until the queued audio has played
                        core.emit("level", value=0)
                        return model_now
                    if model is None:
                        started()
                    model = model_now
                    out.write(pcm[at:at + FRAME])
                    core.emit("level", value=round(min(_rms(pcm[at:at + FRAME]) / 5000, 1), 2))
        except Exception:
            if model is None:
                raise
            core.log("err", "Awaaz beech mein ruk gayi")
    core.emit("level", value=0)
    return model


def speak(text, voice):
    """Text to MP3 bytes with a free Microsoft Edge voice."""
    async def run():
        return b"".join([c["data"] async for c in edge_tts.Communicate(text, voice).stream() if c["type"] == "audio"])
    with ThreadPoolExecutor(1) as pool:  # own thread: once the browser tool ran, Playwright keeps an event loop busy on this one
        return pool.submit(asyncio.run, run()).result()
