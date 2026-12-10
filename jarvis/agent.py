"""The brain: a Gemini chat that uses tools and keeps its context small, plus speech-to-text and vision."""
import re, time
from datetime import datetime
from google import genai
from google.genai import errors, types
from . import core, tools

SYSTEM = """You are JARVIS, a smart personal assistant on the user's Windows PC. You act on the PC only through your tools.
The user's home folder is {home}. Each user message starts with the current date, time and reply language in brackets.

Language: always use the reply language in the brackets, even if earlier messages used another.
- English: reply in plain English, with no <ur> part.
  Example: There are 12 files in Downloads; the newest is report.pdf.
- Urdu: reply in Roman Urdu (Urdu in Latin letters), then repeat the same reply in Urdu script inside <ur></ur>. Only that part is read aloud.
  Example: Downloads mein 12 files hain, sab se nayi report.pdf hai.<ur>ڈاؤن لوڈز میں بارہ فائلیں ہیں، سب سے نئی رپورٹ پی ڈی ایف ہے۔</ur>

Style: replies are spoken, so use 1-3 short sentences and no markdown. Summarize paths, code and raw output instead of reading them out.

Working:
- Use tools to act. Never claim something is done without a tool result.
- Prefer the specific tools; use run_command only when they can't do the job.
- Search first, then read only what you need. Don't repeat a call you already made.
- If something fails, try one other way, then say plainly what went wrong.
- If a request is unclear and a wrong guess could do harm, ask one short question."""

UR = re.compile(r"<ur>(.*?)</ur>", re.S)
# Roman Urdu and English share letters, so common Urdu words decide; Urdu or Hindi script counts too
URDU = re.compile(r"[\u0600-\u06ff\u0900-\u097f]|\b(hai|hain|mein|ka|ki|ke|ko|se|aur|nahi|nahin|kya|kyun|kaise|kahan|kab|kitna|kitni|kitne|kaun|"
                  r"mera|meri|mere|aap|tum|karo|karna|karein|kijiye|sunao|batao|bataiye|dikhao|kholo|chalao|lo|theek|thik|acha|achha|accha|"
                  r"shukriya|ji|haan|ek|ye|yeh|wo|woh|abhi|bhi|sab|koi|kuch|chahiye)\b", re.I)
BUSY = [500, 502, 503]  # brief server trouble: worth one quick retry
FALLBACK_ON = BUSY + [404, 429, 504]  # retired model, free-tier limit hit (each model has its own), hung past the timeout


def _is_user_turn(content):
    return content.role == "user" and any(p.text for p in content.parts or [])


class Agent:
    def __init__(self):
        retry = types.HttpRetryOptions(attempts=2, initial_delay=0.5, http_status_codes=BUSY)  # one quick retry, then the fallback model
        # without a timeout a hung request leaves JARVIS "thinking" forever (seen with gemini-3.5-flash)
        self.client = genai.Client(api_key=core.API_KEY, http_options=types.HttpOptions(timeout=15_000, retry_options=retry))
        tools.vision = self.vision
        self.reset()

    def reset(self):
        self.history, self.summary, self.tokens = [], "", 0

    def ask(self, text):
        """One user turn. Returns (text to show, text to speak, 'ur' or 'en')."""
        lang = "ur" if URDU.search(text) else "en"
        stamp = f"{datetime.now():%a %d %b %Y, %I:%M %p} · reply in {'Urdu' if lang == 'ur' else 'English'}"
        turn = types.Content(role="user", parts=[types.Part.from_text(text=f"[{stamp}] {text}")])
        r = self._call(self.history + [turn], "chat", chat=True)
        reply = r.candidates[0].content if r.candidates else None
        self.history = list(r.automatic_function_calling_history or self.history + [turn])
        if reply and reply.parts and not any(p.function_call for p in reply.parts):  # calls left over = tool limit hit
            self.history.append(reply)
        self._shrink_old_results()
        self.tokens = r.usage_metadata.prompt_token_count or 0
        answer = r.text or "Maaf kijiye, is ka jawab nahi ban saka."
        urdu, shown = UR.search(answer), UR.sub("", answer).strip()
        # shortcut: if Gemini forgets <ur>, the English voice reads the Roman Urdu; add a transliteration call if that happens often
        return (shown, urdu.group(1).strip(), "ur") if urdu and lang == "ur" else (shown, shown, "en")

    def transcribe(self, audio, mime="audio/wav"):
        r = self._call([types.Part.from_bytes(data=audio, mime_type=mime),
                        "Write down exactly what is said. Urdu or Hindi: write it in Roman Urdu (Latin letters). English: write English. No speech: reply with nothing."], "stt")
        return (r.text or "").strip()

    def vision(self, jpeg, question):
        r = self._call([types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), question + "\nAnswer briefly."], "vision")
        return r.text or "(no answer)"

    def _call(self, contents, label, chat=False):
        config = types.GenerateContentConfig(temperature=0.4)
        if chat:
            config.system_instruction = self._system()
            config.tools = tools.ALL
            config.automatic_function_calling = types.AutomaticFunctionCallingConfig(maximum_remote_calls=8)
        start = time.time()
        for model in (core.MODEL, core.FALLBACK_MODEL):
            # minimal thinking keeps voice replies fast; 2.5 models take a budget, 3.x models a level
            config.thinking_config = types.ThinkingConfig(thinking_budget=0) if "2.5" in model else types.ThinkingConfig(thinking_level="MINIMAL")
            try:
                r = self.client.models.generate_content(model=model, contents=contents, config=config)
                break
            except errors.APIError as e:
                if e.code not in FALLBACK_ON or model == core.FALLBACK_MODEL:
                    raise
                core.log("err", f"{model} nahi chala ({e.code}), {core.FALLBACK_MODEL} se koshish")
        r.usage_metadata = r.usage_metadata or types.GenerateContentResponseUsageMetadata()
        u = r.usage_metadata
        core.log("llm", f"{label} · {model} · {time.time() - start:.1f}s · in {u.prompt_token_count or 0} (cached {u.cached_content_token_count or 0}) · out {u.candidates_token_count or 0}")
        return r

    def _system(self):
        memory = re.sub(r"<!--.*?-->", "", core.MEMORY.read_text(encoding="utf-8"), flags=re.S).strip() if core.MEMORY.exists() else ""
        return (SYSTEM.format(home=core.HOME)
                + (f"\n\nWhat the user asked you to remember:\n{memory}" if memory else "")
                + (f"\n\nEarlier in this conversation (summary):\n{self.summary}" if self.summary else ""))

    def _shrink_old_results(self):
        """Old tool outputs were already used; a stub stops them costing tokens on every turn."""
        starts = [i for i, c in enumerate(self.history) if _is_user_turn(c)]
        for content in self.history[:starts[-1] if starts else 0]:
            for p in content.parts or []:
                if p.function_response and len(str(p.function_response.response)) > 600:
                    p.function_response.response = {"result": str(p.function_response.response)[:300] + " …[old output trimmed]"}

    def compact(self, keep=3):
        """Past COMPACT_AT prompt tokens, fold all but the last `keep` turns into a short summary that rides in the system prompt."""
        starts = [i for i, c in enumerate(self.history) if _is_user_turn(c)]
        if self.tokens <= core.COMPACT_AT or len(starts) <= keep:
            return
        old = self.history[:starts[-keep]]
        transcript = "\n".join(f"{c.role}: {p.text or p.function_call or p.function_response}" for c in old for p in c.parts or [])
        r = self._call("Summarize this conversation in under 150 words so it can continue later. Keep names, facts, file paths, decisions and unfinished tasks."
                       f"\n\nEarlier summary: {self.summary or 'none'}\n\n{transcript[-30000:]}", "compact")
        # cut only once the summary exists, so a failed call loses nothing
        self.history, self.summary, self.tokens = self.history[starts[-keep]:], (r.text or self.summary).strip(), 0
        core.log("ctx", f"Context chhota kiya: {len(old)} purane messages → summary")
