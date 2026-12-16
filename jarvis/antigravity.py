"""JARVIS on Google's Antigravity SDK (google-antigravity): the same agent engine as the Antigravity app and CLI, run inside JARVIS on the
Gemini API keys from .env. Two uses:
- the brain (Settings > Antigravity > Dimagh): each turn runs through an SDK agent that has JARVIS's persona, JARVIS's own tools and
  Antigravity's built-in file, terminal and web-page tools. The voice, the screen, the chat and the approvals stay JARVIS's;
- background jobs on the API keys (worker.py, backend "sdk"), next to the CLI ones on the Google sign-in.
The SDK runs its engine (localharness.exe) as a child process and talks to it over a local WebSocket. All of it lives on one asyncio loop
on its own thread, so the rest of JARVIS stays plain threads and calls run() / spawn()."""
import asyncio, contextlib, functools, hashlib, importlib.metadata, os, re, string, threading, time
from pathlib import Path
from . import core

try:
    from google.antigravity import Agent, LocalAgentConfig, types
    from google.antigravity.hooks import policy
    from google.antigravity.models import GeminiAPIEndpoint, GeminiModelOptions, ModelTarget, ModelType, ThinkingLevel
    VERSION, MISSING = importlib.metadata.version("google-antigravity"), ""
except Exception as e:  # not installed or broken: the classic brain and the CLI worker still work
    Agent, VERSION, MISSING = None, "", str(e)

HOME = core.DATA / "Antigravity"  # the engine's own files and the brain's conversations (resumable)
# background jobs: the model Antigravity is built around, then fallbacks (2026-12-14: both of the first two were "high demand" at once)
WORK_MODELS = ["gemini-4-hydrogen", "gemini-3.6-flash", "gemini-2.5-flash"]
EFFORT = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH"}
# seconds with no word from the model, and no approval open, before a turn moves on: on 2026-12-14 a busy model sent
# nothing for 4 minutes and the job just hung
STALL = 90
API_ERROR = re.compile(r"\bError (\d{3})\b|\b(429)\b|RESOURCE.?EXHAUSTED|quota", re.I)
BAD_KEY = re.compile(r"API key not valid|API_KEY_INVALID|PERMISSION_DENIED|NOT_FOUND|Error 40[134]\b", re.I)
CONTINUE = ("[Application note: the model key ran out partway through this turn and the work moved to another key. Continue from where "
            "it stopped; do not redo finished steps.]")
# Antigravity's own tools that JARVIS doesn't use: web search needs a paid key (it answered "quota limit" on the free ones,
# 2026-12-12), schedule duplicates JARVIS's reminders, the rest add model calls a voice turn doesn't need
OFF = ("SEARCH_WEB", "SCHEDULE", "RUN_WORKFLOW", "GENERATE_IMAGE")
BUILTIN = {"view_file", "create_file", "edit_file", "run_command", "read_url_content", "list_directory", "find_file", "search_directory"}


class Unavailable(RuntimeError):
    """The SDK can't serve this request now: not installed, no keys, or every key and model at its limit."""


# ---------------------------------------------------------------------------------------------------------------------------- loop

_loop, _loop_lock = None, threading.Lock()


def _get_loop():
    global _loop
    with _loop_lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="antigravity").start()
        return _loop


def run(coro, timeout=None):
    """Run a coroutine on the SDK's loop and wait for its result (from any thread except that loop's own)."""
    return asyncio.run_coroutine_threadsafe(coro, _get_loop()).result(timeout)


def spawn(coro):
    """Start a coroutine on the SDK's loop without waiting."""
    return asyncio.run_coroutine_threadsafe(coro, _get_loop())


# ---------------------------------------------------------------------------------------------------------------------------- keys

_resting, _rested = {}, {}  # (key number, model) -> time it may be used again / when it was last rested


def pick(models):
    """(key number, key, model) for the first model with a key that isn't resting, or None."""
    now = time.time()
    for model in models:
        for n, key in enumerate(core.KEYS, 1):
            if _resting.get((n, model), 0) <= now:
                return n, key, model
    return None


def rest(n, model, error):
    """A key that failed: a bad key (or a model closed to its account) rests a day; a used-up one two minutes, an hour when it is
    refused again soon after (the daily limit rather than the per-minute one); a busy one a minute."""
    text, now = str(error), time.time()
    m = API_ERROR.search(text)
    code = (m and (m[1] or m[2])) or ""
    if BAD_KEY.search(text) and code != "429":
        seconds, why = 86400, "key ya model is account pe nahi chalta"
    elif code in ("500", "502", "503", "504"):
        seconds, why = 60, f"busy ({code}), doosra model"
        for k in range(1, len(core.KEYS) + 1):  # "high demand" is the model's, not the key's: every key skips it for a minute
            _resting[(k, model)] = max(_resting.get((k, model), 0), now + seconds)
    else:
        seconds = 3600 if now - _rested.get((n, model), 0) < 900 else 120
        why = "free had poori"
    _rested[(n, model)], _resting[(n, model)] = now, now + seconds
    core.log("err", f"Antigravity · {model} · key {n}: {why}{'' if 'doosra' in why else ', agli key'}")


def is_api_error(error):
    return bool(API_ERROR.search(str(error)))


def available(models=None):
    return bool(Agent and core.KEYS and pick(models or core.MODELS))


def why_unavailable(models=None):
    if not Agent:
        return "the Antigravity SDK is not installed"
    if not core.KEYS:
        return "there are no Gemini API keys in .env"
    models = models or core.MODELS
    if not pick(models):
        retry = min(_resting.get((n, model), 0) for model in models for n in range(1, len(core.KEYS) + 1))
        return f"every API key is at its limit for now (next retry in about {max(1, round((retry - time.time()) / 60))} minutes)"
    return ""


def status():
    """For the Settings page."""
    return {"installed": bool(Agent), "version": VERSION, "error": MISSING[:200], "keys": len(core.KEYS), "chat_model": core.MODELS[0],
            "work_model": WORK_MODELS[0], "ready_chat": available(core.MODELS), "ready_work": available(WORK_MODELS)}


def _thinking(model, level):
    """Gemini 2.5 models take a thinking budget, not a level; they get the engine's default."""
    return None if "2.5" in model else GeminiModelOptions(thinking_level=ThinkingLevel[level])


def model_target(key, model, level):
    return ModelTarget(name=model, types=[ModelType.TEXT], endpoint=GeminiAPIEndpoint(api_key=key, options=_thinking(model, level)))


def capabilities(subagents=False):
    return types.CapabilitiesConfig(enable_subagents=subagents, disabled_tools=[getattr(types.BuiltinTools, name) for name in OFF])


def command_of(args):
    """The command line of a run_command call, whatever the engine names the field."""
    for key in ("CommandLine", "command_line", "command", "commandLine"):
        if args.get(key):
            value = args[key]
            return " ".join(value) if isinstance(value, list) else str(value)
    return ""


def path_of(call):
    args = call.args or {}
    return call.canonical_path or next((str(args[k]) for k in ("TargetFile", "path", "file_path", "AbsolutePath") if args.get(k)), "")


_busy, _busy_lock = 0, threading.Lock()  # approvals waiting for the user and JARVIS tools running: no turn is stalled meanwhile


@contextlib.contextmanager
def _working():
    global _busy
    with _busy_lock:
        _busy += 1
    try:
        yield
    finally:
        with _busy_lock:
            _busy -= 1


def busy_while(fn):
    """A JARVIS tool for the engine: while it runs (a captcha to solve, a Haan/Nahi, a slow page) the model is silent on purpose."""
    @functools.wraps(fn)
    def tool(*args, **kwargs):
        with _working():
            return fn(*args, **kwargs)
    return tool


def threaded(decide):
    """An approval handler for the SDK. The user may take minutes to answer, so the waiting happens on a thread, not on the loop."""
    async def handler(call, reason=""):
        with _working():
            try:
                return bool(await asyncio.to_thread(decide, call))
            except Exception as e:  # an approval that broke is a refusal, never a silent yes
                core.log("err", f"Antigravity approval: {e}")
                return False
    return handler


# ---------------------------------------------------------------------------------------------------------------------------- session

class Session:
    """One SDK conversation that outlives its key. When a key is used up (or busy, or bad) mid-turn, the same conversation reopens on the
    next key or model (the engine keeps it in save_dir) and carries on from where it stopped."""

    def __init__(self, label, models, build):
        self.label, self.models, self.build = label, models, build  # build(key, model, conversation_id) -> LocalAgentConfig
        self.agent = self.stack = self.slot = self.response = None
        self.conversation = None  # the engine's conversation id, once it has one
        self.fingerprint = None

    @property
    def is_open(self):
        return self.agent is not None

    async def open(self):
        slot = pick(self.models)
        if not slot:
            raise Unavailable(why_unavailable(self.models))
        n, key, model = slot
        stack = contextlib.AsyncExitStack()
        try:
            self.agent = await stack.enter_async_context(Agent(self.build(key, model, self.conversation)))
        except BaseException as e:
            await stack.aclose()
            if is_api_error(e):  # the engine checks the key while starting
                rest(n, model, e)
                return await self.open()
            raise
        self.stack, self.slot = stack, (n, model)

    async def close(self):
        stack, self.stack, self.agent = self.stack, None, None
        if stack:
            with contextlib.suppress(Exception):
                await stack.aclose()

    async def cancel(self):
        response = self.response
        if response is not None:
            with contextlib.suppress(Exception):
                await response.cancel()

    async def turn(self, text, on_chunk):
        """Send text and feed every chunk (Text, Thought, ToolCall, ToolResult) to on_chunk. Returns the stop reason's name.
        Raises types.AntigravityCancelledError when cancelled, Unavailable when every key and model is out."""
        original = text
        for _ in range(len(core.KEYS) * len(self.models) + 1):
            if not self.agent:
                await self.open()
            n, model = self.slot
            start, failure, last, stalled = time.time(), None, [time.time()], []

            async def watch():
                while True:
                    await asyncio.sleep(1)
                    if _busy:
                        last[0] = time.time()
                    elif time.time() - last[0] > STALL:
                        stalled.append(True)
                        return await self.cancel()

            watcher = asyncio.ensure_future(watch())
            try:
                self.response = response = await asyncio.wait_for(self.agent.chat(text), STALL)
                async for chunk in response.chunks:
                    last[0] = time.time()
                    on_chunk(chunk)
                stop = response.stop_reason
                if stop == types.StopReason.QUOTA_EXHAUSTED:
                    failure = "429 RESOURCE_EXHAUSTED (quota)"
            except types.AntigravityCancelledError:
                if not stalled:  # the user's cancel or a new instruction, not ours
                    raise
                failure = f"Error 503 (no reply for {STALL} s)"
            except asyncio.TimeoutError:
                failure = f"Error 503 (no reply for {STALL} s)"
            except Exception as e:
                if not is_api_error(e):
                    raise
                failure = e
            finally:
                watcher.cancel()
                self.response = None
                self.conversation = (self.agent.conversation_id if self.agent else None) or self.conversation
            if failure is not None:
                rest(n, model, failure)
                await self.close()
                text = CONTINUE if self.conversation else original  # a conversation that never began starts over with the request
                continue
            u = response.usage_metadata
            core.log("llm", f"{self.label} · antigravity {model} · key {n} · {time.time() - start:.1f}s · in {(u and u.prompt_token_count) or 0} "
                            f"(cached {(u and u.cached_content_token_count) or 0}) · out {(u and u.candidates_token_count) or 0}")
            return stop.name
        raise Unavailable(why_unavailable(self.models))


# ---------------------------------------------------------------------------------------------------------------------------- brain

def _workspaces():
    """Where the brain's file tools may work: the user's home, JARVIS's own folder, and the other drives (C: beyond the home folder
    stays reachable through run_command, which asks)."""
    places = [str(core.HOME.resolve()), str(core.DATA.resolve())]  # long names: the engine compares against the long form
    places += [f"{d}:\\" for d in string.ascii_uppercase[3:] if os.path.exists(f"{d}:\\")]
    return list(dict.fromkeys(places))


def _approve_command(call):
    from .tools import meant, read_only  # tools imports worker, which imports this module
    command = command_of(call.args or {})
    return meant("run_command", {"command": command or ">"}) and core.allowed(command or str(call.args), risky=not (command and read_only(command)))


def _approve_file(call):
    from .tools import meant
    path = Path(path_of(call))
    exists = path.is_file()
    return meant("write_file", {}) and core.allowed(f"{'Overwrite' if exists else 'Create'} {path}", risky=exists)  # as write_file: changing an existing file asks


def _log_call(chunk):
    """Antigravity's built-in tools in the live log, like JARVIS's own (those log themselves)."""
    if isinstance(chunk, types.ToolCall) and str(chunk.name) in BUILTIN:
        args = command_of(chunk.args or {}) or path_of(chunk) or str(chunk.args)
        core.log("tool", f"{chunk.name}({args[:160]})")
    elif isinstance(chunk, types.ToolResult) and str(chunk.name) in BUILTIN:
        out = str(chunk.error or chunk.result or "")
        core.log("err" if chunk.error else "tool", f"→ {out.splitlines()[0][:120] if out else '(done)'}")


class Brain:
    """JARVIS's turns through an SDK agent. One conversation per chat; "Nayi baat" starts a new one. When the instructions change (memory,
    settings, switched features) the same conversation reopens with the new ones."""

    def __init__(self, system, custom_tools):
        self.system, self.custom_tools = system, custom_tools  # () -> instructions text, () -> JARVIS tool functions
        self.session, self._lock = None, None

    def fresh(self):
        """True when the next turn starts a new conversation (so earlier chat, if any, should ride along as text)."""
        return not (self.session and self.session.conversation)

    def _config(self, key, model, conversation, instructions, functions):
        return LocalAgentConfig(
            model=model_target(key, model, "MINIMAL"), api_key=key,  # minimal thinking keeps voice replies fast
            system_instructions=types.CustomSystemInstructions(text=instructions), tools=functions,
            policies=[policy.allow("*"), policy.ask_user("run_command", handler=threaded(_approve_command)),
                      policy.ask_user("create_file", handler=threaded(_approve_file)), policy.ask_user("edit_file", handler=threaded(_approve_file))],
            capabilities=capabilities(), workspaces=_workspaces(), save_dir=str(HOME / "chats"), app_data_dir=str(HOME / "engine"),
            conversation_id=conversation, session_continuation_mode=types.SessionContinuationMode.CREATE_OR_RESUME if conversation else None,
            retry_config=types.RetryConfig(api_retry=types.ModelAPIRetryConfig(max_retries=1)))  # a used-up key moves on instead of waiting

    async def _prepare(self):
        instructions, functions = self.system(), [busy_while(f) for f in self.custom_tools()]
        fingerprint = hashlib.sha1("|".join([instructions, *sorted(f.__name__ for f in functions)]).encode()).hexdigest()
        s = self.session or Session("chat", core.MODELS, None)
        self.session = s
        if s.is_open and s.fingerprint != fingerprint:
            await s.close()  # the conversation stays; it reopens with the new instructions
        s.build = lambda key, model, conversation: self._config(key, model, conversation, instructions, functions)
        s.fingerprint = fingerprint
        if not s.is_open:
            await s.open()
        return s

    def _locked(self, coro_fn, *args):
        async def go():
            self._lock = self._lock or asyncio.Lock()
            async with self._lock:
                return await coro_fn(*args)
        return go()

    def warm(self):
        """Start the engine ahead of the first question (it takes ~2.5 s)."""
        future = spawn(self._locked(self._prepare))
        future.add_done_callback(lambda f: f.exception() and core.log("err", f"Antigravity dimagh shuru nahi hua: {f.exception()}"))

    def ask(self, text, stopped=lambda: False):
        """One turn. Returns (reply, names of the tools used), or (None, tools) when the user stopped it. Raises Unavailable or the
        engine's error when it can't answer; the caller then uses the classic brain."""
        return run(self._locked(self._ask, text, stopped))

    async def _ask(self, text, stopped):
        s = await self._prepare()
        used, said = [], {}  # tool names; model response (step) -> its text: the reply is the last response's words

        def on_chunk(chunk):
            if isinstance(chunk, types.ToolCall):
                used.append(str(chunk.name))
            elif isinstance(chunk, types.Text):
                said[chunk.step_index] = said.get(chunk.step_index, "") + chunk.text
            _log_call(chunk)

        async def watch():
            while not stopped():
                await asyncio.sleep(0.15)
            await s.cancel()

        watcher = asyncio.ensure_future(watch())
        try:
            await s.turn(text, on_chunk)
        except types.AntigravityCancelledError:
            return None, used
        except Exception as e:
            e.used = used  # what already ran, so whoever takes over doesn't blindly repeat it
            raise
        finally:
            watcher.cancel()
        if stopped():
            return None, used
        return (said[max(said)] if said else "").strip(), used

    def reset(self):
        """A new chat: the next turn starts a new conversation."""
        if self.session:
            session, self.session = self.session, None
            spawn(session.close())

    def close(self):
        if self.session:
            with contextlib.suppress(Exception):
                run(self.session.close(), timeout=10)


# ---------------------------------------------------------------------------------------------------------------------------- jobs

def work_config(job, key, model, conversation, rules, approve):
    """A background job on the API keys: Antigravity's default instructions (its engineering method) plus JARVIS's worker rules,
    working in the job's folder; every terminal command goes through approve(call)."""
    return LocalAgentConfig(
        model=model_target(key, model, EFFORT.get(job["effort"], "LOW")), api_key=key,
        system_instructions=types.TemplatedSystemInstructions(sections=[types.SystemInstructionSection(title="jarvis_worker_rules", content=rules)]),
        policies=[policy.allow("*"), policy.ask_user("run_command", handler=threaded(approve))],
        capabilities=capabilities(), workspaces=[str(Path(job["folder"]).resolve())], save_dir=str(core.DATA / "Jobs" / "sdk" / job["id"]),
        app_data_dir=str(HOME / "engine"), conversation_id=conversation or None,
        session_continuation_mode=types.SessionContinuationMode.CREATE_OR_RESUME if conversation else None,
        retry_config=types.RetryConfig(api_retry=types.ModelAPIRetryConfig(max_retries=1)))
