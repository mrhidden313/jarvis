"""Microphone in (stops when you stop talking) and Edge TTS out."""
import array, asyncio, io, math, queue, threading, wave
import edge_tts
import sounddevice as sd

RATE = 16000
_stop = threading.Event()


def stop():
    _stop.set()


def record(max_seconds=20, silence_blocks=9, level=300):
    """Record 0.1 s blocks until ~0.9 s of quiet after speech, stop(), or max_seconds. Returns WAV bytes, or None if nobody spoke."""
    # shortcut: fixed loudness level, measured on the HP DHE-8008U headset (room noise RMS 0-70); tune `level` if another mic never stops or never starts
    _stop.clear()
    blocks, audio, spoke, quiet = queue.Queue(), bytearray(), False, 0
    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 10,
                           callback=lambda data, *_: blocks.put(bytes(data))):
        for i in range(max_seconds * 10):
            if _stop.is_set():
                break
            block = blocks.get(timeout=2)
            audio += block
            samples = array.array("h", block)
            if math.sqrt(sum(s * s for s in samples) / len(samples)) > level:
                spoke, quiet = True, 0
            elif spoke:
                quiet += 1
                if quiet >= silence_blocks:
                    break
            elif i > 80:  # 8 s and nobody spoke
                break
    if not (spoke or _stop.is_set()):
        return None
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(audio)
    return out.getvalue()


def speak(text, voice):
    """Text to MP3 bytes with a free Microsoft Edge voice."""
    async def run():
        return b"".join([c["data"] async for c in edge_tts.Communicate(text, voice).stream() if c["type"] == "audio"])
    return asyncio.run(run())
