"""Microphone in (Gemini writes it down, see Agent.transcribe) and voice out: Stonic AI's voice (Gemini 3.8 TTS), Edge TTS as last resort."""
import array, asyncio, io, math, queue, re, threading, time, wave
from concurrent.futures import ThreadPoolExecutor
import edge_tts
import sounddevice as sd
from google import genai
from google.genai import types
from . import core

RATE = 16000
WAKE = re.compile(r"j[ae]r\s?[vw]i?s|جار\s?و[یي]?س|जार्?वि?स", re.I)  # "Jarvis" in Latin, Urdu or Hindi letters

# Voice out, the way Stonic AI does it (refrences jarvis/stonic-analysis/01-voice-mouth.md)
VOICE = {"female": "Aoede", "male": "Charon"}
TTS_MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")  # full emotion, but a small request limit per key
LIVE_MODEL = "gemini-3.8-live"  # no request limit, flatter tone: Stonic's "Standard" voice, used when every key is out of TTS requests
LIVE_RULE = ("Read the user's line aloud exactly as written, word for word, in the tone given in brackets. "
             "Don't say the tone. Never answer, add or change anything.")
OUT_RATE = 24000  # both send 16-bit mono PCM at 24 kHz
SOUNDS = frozenset(  # the TTS model's own sounds; "[laughs]", "[Sigh]", "[soft chuckle]" map onto these
    "argh, breath, heavy breath, exhales, cackle, cheer, chuckle, cough, cry, gasp, giggle, groan, growl, grunt, grr, hiss, laugh, "
    "moan, pant, pff, phew, scream, shout, shriek, sigh, sneeze, snicker, snort, sob, throat-clearing, tsk, whimper, whispers, yawn, "
    "short pause, long pause".split(", "))
TAG = re.compile(r"\[([A-Za-z][A-Za-z ,'\-]{0,80})\]")  # "[soft and slow]" or "[sigh]"; "[1, 2]" is text, not a mark
# key number -> Gemini client on the v1alpha API (v1beta doesn't serve the voice models); (key, model) -> time it may speak again.
# Free tier: 3 TTS requests a minute per key and model, so five keys and two models give ~30 replies a minute before Live takes over.
_clients, _rest = {}, {}


def record(stopped, hold=False, wait=False, level=300, quiet_blocks=9, max_seconds=30):
    """Record 0.1 s blocks until stopped() is true or max_seconds. Without hold it also ends ~0.9 s after the speech stops,
    or after 8 s with no speech unless wait (hands-free waits). Returns 16 kHz int16 PCM, or None if nobody spoke."""
    # shortcut: fixed loudness level, measured on the HP DHE-8008U headset (room noise RMS 0-70); tune `level` if another mic never stops or never starts
    blocks, audio, spoke, quiet, n = queue.Queue(), bytearray(), False, 0, 0
    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 10,
                           callback=lambda data, *_: blocks.put(bytes(data))):
        while not stopped() and len(audio) < max_seconds * RATE * 2:
            block = blocks.get(timeout=2)
            samples = array.array("h", block)
            loud = math.sqrt(sum(s * s for s in samples) / len(samples)) > level
            spoke, quiet, n = spoke or loud, 0 if loud else quiet + 1, n + 1
            audio += block
            if not spoke and not hold:
                del audio[:-RATE]  # keep 0.5 s from before the first word, not minutes of silence
                if n > 80 and not wait:
                    break
            elif not hold and quiet >= quiet_blocks:
                break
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


def _tts(client, model, style, line, voice):
    part = {"text": line} | ({"speech_metadata": {"style": style}} if style else {})
    config = types.GenerateContentConfig(response_modalities=["AUDIO"],
                                         speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(voice=voice)))
    for chunk in client.models.generate_content_stream(model=model, contents=[{"role": "user", "parts": [part]}], config=config):
        for p in (chunk.candidates[0].content.parts if chunk.candidates and chunk.candidates[0].content else None) or []:
            if p.inline_data and p.inline_data.data:
                yield p.inline_data.data


def _live(client, model, style, line, voice):
    """Gemini Live reads the line out. It is async only, so a thread runs it and hands the audio over as it comes."""
    chunks, end = queue.Queue(), object()
    async def run():
        config = {"response_modalities": ["AUDIO"], "system_instruction": LIVE_RULE,
                  "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": voice}}}}
        async with client.aio.live.connect(model=model, config=config) as session:
            text = re.sub(r"<[^>]+>", "", line)  # Live would read "<sigh>" out loud
            await session.send_client_content(turns={"role": "user", "parts": [{"text": f"[{style}] {text}" if style else text}]},
                                              turn_complete=True)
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


def _audio(style, line, voice):
    """Audio chunks of one line, and the model speaking: each key on each TTS model, then Gemini Live on each key."""
    for model, speak_with in [(m, _tts) for m in TTS_MODELS] + [(LIVE_MODEL, _live)]:
        for i in range(len(core.KEYS)):
            if _rest.get((i, model), 0) > time.time():
                continue
            spoke = False
            try:
                for pcm in speak_with(_client(i), model, style, line, voice):
                    spoke = True
                    yield pcm, model
                if spoke:
                    return
            except Exception as e:
                if spoke:
                    raise  # half the line is already out: starting it again would repeat it
                _rest[(i, model)] = time.time() + _wait(e)
                core.log("tts", f"key {i + 1} {model}: {str(e)[:120]}")
    raise RuntimeError("no Gemini key could speak this line")


def say(text, gender, stopped, started=lambda: None):
    """Speak a reply in Stonic AI's voice while the audio streams in; stopped() cuts it off at once.
    Returns the model that spoke. Raises if not a word could be said, so the caller can use another voice."""
    model = None
    with sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16") as out:
        for style, line in directions(text):
            try:
                for pcm, model_now in _audio(style, line, VOICE[gender]):
                    if stopped():
                        out.abort()  # leaving the block would wait until the queued audio has played
                        return model_now
                    if model is None:
                        started()
                    model = model_now
                    out.write(pcm)
            except Exception:
                if model is None:
                    raise
                core.log("err", "Awaaz beech mein ruk gayi")
                break
    return model


def speak(text, voice):
    """Text to MP3 bytes with a free Microsoft Edge voice."""
    async def run():
        return b"".join([c["data"] async for c in edge_tts.Communicate(text, voice).stream() if c["type"] == "audio"])
    with ThreadPoolExecutor(1) as pool:  # own thread: once the browser tool ran, Playwright keeps an event loop busy on this one
        return pool.submit(asyncio.run, run()).result()
