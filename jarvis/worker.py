"""The background worker: Google's Antigravity agent, on one of two separate backends. JARVIS hands it a brief and keeps talking with the
user; progress, approval requests and the final report come back by themselves.
- cli: the Antigravity CLI (agy), driven through its Agent Client Protocol server (`agy acp`, JSON-RPC over stdio). agy keeps its own
  Google sign-in (Windows Credential Manager, one login shared with the Antigravity app) and weekly allowance; JARVIS only runs agy and
  never touches its token. agy's own log: ~/.gemini/antigravity-cli/log/acp-server-*.log
- sdk: the Antigravity SDK (antigravity.py) on the Gemini API keys from .env, moving to the next key when one is used up.
A job runs on exactly one backend at a time. Settings choose which goes first; when the first can't take a job the other does, and a job
whose backend runs out of allowance midway is handed over once to the other, which continues from the work folder."""
import asyncio, itertools, json, os, re, shutil, subprocess, threading, time
from datetime import datetime
from pathlib import Path
from . import antigravity, core

JOBS = core.DATA / "Jobs"
HOME = core.DATA / "Worker"  # agy's data for JARVIS's sessions (settings, conversations, logs), apart from the user's own ~/.gemini
SKILLS = Path(__file__).parent / "skills"
INSTALLER = "irm https://antigravity.google/cli/install.ps1 | iex"  # Google's official installer: per user, no admin rights, checks SHA-512
EFFORTS = ("low", "medium", "high")
IDLE_CLOSE = 600  # seconds with no job running before the agy process is closed; its conversations stay resumable
taken = lambda job, report: False  # set by goal.py: whether a goal takes the end of this job, so that the user needn't be told of it
COMMAND = None  # the ACP server command; tests put a fake agent here
NO_WINDOW = subprocess.CREATE_NO_WINDOW
URL = re.compile(r"https://[^\s\"'<>]+")
REPORT = re.compile(r"^[\s*#>-]*STATUS\W*(done|failed|needs_input)\b", re.I | re.M)
OUT_OF_QUOTA = re.compile(
    r"\b(?:credits? balance is too low|resource.?exhausted|(?:quota|rate limit)(?: has been| is)? (?:exceeded|exhausted|reached|used up)"
    r"|(?:exceeded|exhausted|reached) (?:your |the )?(?:current |weekly |daily )?(?:quota|rate limit)|out of quota|rate limited)\b", re.I)
LIVE = ("starting", "running")
NAMES = {"cli": "Antigravity CLI", "sdk": "Antigravity SDK"}
BRIEF = """[JARVIS job {id}]
Goal: {goal}
Context: {context}
Work folder: {folder}
Done when: {done_when}"""
HANDOVER = """

Another worker ({old}) began this job and stopped when its allowance ran out. Its last recorded steps:
{steps}
Check what is already in the work folder and finish the job from there."""


def exe():
    """agy.exe, or None when it isn't installed."""
    path = shutil.which("agy") or os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe")
    return path if Path(path).is_file() else None


def _cli(*args, timeout=30):
    return subprocess.run([exe() or "agy", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW)


def account():
    """The Google account agy is signed in with, or '' when it is signed out."""
    p = _cli("login", "--status")
    m = re.search(r"Signed in as (\S+)", p.stdout + p.stderr)
    return (m[1].rstrip(".") if m else "signed in") if p.returncode == 0 else ""


def quota():
    """What is left of the allowance: {"left": 0-1, or None when agy doesn't say, "reset": ISO time the tightest limit refills}."""
    out = _cli("usage", "--json").stdout
    groups = json.loads(out[out.index("{"):])["command"]["data"]["groups"]
    buckets = [b for g in groups for b in g.get("buckets") or [] if not b.get("disabled") and b.get("remaining_fraction") is not None]
    tight = min(buckets, key=lambda b: b["remaining_fraction"], default=None)
    return {"left": tight["remaining_fraction"], "reset": tight.get("reset_time", "")} if tight else {"left": None, "reset": ""}


def local_time(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%a %d %b, %I:%M %p")
    except ValueError:
        return iso or "later"


def status():
    """For the Settings page: the CLI (installed, the signed-in account, the allowance left), the SDK, and which goes first."""
    extra = {"sdk": antigravity.status(), "backend": core.settings.get("worker_backend", "auto")}
    if not exe():
        return {"installed": False, "account": "", "left": None, "reset": ""} | extra
    try:
        who = account()
    except (OSError, subprocess.TimeoutExpired):
        return {"installed": True, "account": "", "left": None, "reset": "", "cli_error": True} | extra
    left = {"left": None, "reset": ""}
    if who:
        try:
            left = quota()
        except (ValueError, KeyError, OSError, subprocess.TimeoutExpired):
            pass  # no network or a new format: the card shows the quota as unknown
    return {"installed": True, "account": who} | left | extra


def unready(backend):
    """Why this backend can't take a job now, or '' when it can."""
    if backend == "sdk":
        return antigravity.why_unavailable(antigravity.WORK_MODELS)
    if not COMMAND:  # tests run a fake agent instead of agy
        if not exe():
            return "it is not installed"
        try:
            if not account():
                return "it is not signed in with Google"
        except (OSError, subprocess.TimeoutExpired):
            return "the CLI could not check its sign-in"
    try:
        left = quota()
    except Exception:
        return ""  # can't tell: agy decides
    if left["left"] is not None and left["left"] <= 0:
        return f"its allowance is used up until {local_time(left['reset'])}"
    return ""


def pick(wanted=""):
    """(backend, notes): the first backend that can take a job, in the order the user (or the brain) asked for; notes say why the
    ones before it couldn't. (None, notes) when neither can."""
    first = wanted or core.settings.get("worker_backend", "auto")
    notes = []
    for backend in (("sdk", "cli") if first == "sdk" else ("cli", "sdk")):
        why = unready(backend)
        if not why:
            return backend, notes
        notes.append(f"{NAMES[backend]}: {why}")
    return None, notes


_login = None  # the `agy login` waiting for the browser


def connect():
    """Settings' "Continue with Google": install agy when it is missing, then sign in through the browser. Runs on its own thread;
    each step reaches the page as a worker event."""
    try:
        if not exe():
            core.emit("worker", step="progress", text="Antigravity CLI install ho raha hai (Google ki official file, ~300 MB). Kuch minute lag sakte hain…")
            core.log("sys", "Worker: Antigravity CLI install ho raha hai")
            p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", INSTALLER], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=1800, creationflags=NO_WINDOW)
            if not exe():
                raise RuntimeError(f"Install nahi hua: {(p.stdout + p.stderr).strip()[-300:] or p.returncode}")
            core.log("sys", "Worker: Antigravity CLI install ho gaya")
        if account():
            return _connected()
        core.emit("worker", step="progress", text="Browser mein Google ka sign-in khul raha hai: account chun kar ijazat dein…")
        _sign_in()
    except Exception as e:
        core.log("err", f"Worker connect: {e}")
        core.emit("worker", step="error", text=str(e)[:300])


def _connected():
    core.settings["worker"] = True  # connecting it means the user wants to use it
    core.save_settings()
    core.log("sys", "Worker: Google se connected, on")
    core.emit("worker", step="status")


def _sign_in():
    global _login
    if _login and _login.poll() is None:
        return  # already waiting for the browser
    _login = p = subprocess.Popen([exe(), "login"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    timer = threading.Timer(600, p.kill)  # nobody finished signing in within 10 minutes
    timer.daemon = True
    timer.start()
    for line in p.stdout:  # agy opens the browser itself; when it can't, it prints the link and waits for the code Google shows
        if link := URL.search(line):
            core.emit("worker", step="link", url=link[0].rstrip(".,)"))
    p.wait()
    timer.cancel()
    if p.returncode == 0 and account():
        return _connected()
    core.emit("worker", step="error", text="Sign-in poora nahi hua. Dobara koshish karein.")


def send_code(code):
    """The code Google showed, for a sign-in that could not open the browser."""
    if _login and _login.poll() is None and code.strip():
        _login.stdin.write(code.strip() + "\n")
        _login.stdin.flush()


def logout():
    """Sign agy out. The Antigravity app shares this login, so it is signed out too."""
    _cli("logout")


def switch_account():
    """Settings' "Account badlein": sign out, then sign in again with the account the user picks in the browser (when the week's
    allowance of one account is used up). Runs on its own thread."""
    logout()
    connect()


class Acp:
    """One `agy acp` process. JSON-RPC 2.0, one message per line; many sessions (jobs) share the process."""

    def __init__(self, command):
        JOBS.mkdir(parents=True, exist_ok=True)
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=core.WORK,
                                  creationflags=NO_WINDOW)
        self.ids, self.pending, self.write = itertools.count(1), {}, threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
        except Exception:
            self.p.kill()  # a process that never answered must not be reused
            raise

    def alive(self):
        return self.p.poll() is None

    def _send(self, message):
        with self.write:
            self.p.stdin.write((json.dumps({"jsonrpc": "2.0"} | message) + "\n").encode())
            self.p.stdin.flush()

    def call(self, method, params, timeout=60):
        """A request; returns its result. timeout=None waits as long as the work takes (a prompt runs until its turn ends)."""
        key, box = next(self.ids), [threading.Event(), None]
        self.pending[key] = box
        self._send({"id": key, "method": method, "params": params})
        if not box[0].wait(timeout):
            self.pending.pop(key, None)
            raise TimeoutError(f"{method}: no answer in {timeout} s")
        if "error" in box[1]:
            raise RuntimeError(box[1]["error"].get("message") or str(box[1]["error"]))
        return box[1].get("result") or {}

    def notify(self, method, params):
        self._send({"method": method, "params": params})

    def reply(self, key, result=None, error=None):
        self._send({"id": key} | ({"error": error} if error else {"result": result}))

    def _read(self):
        for raw in self.p.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if "method" not in message:  # the answer to one of our requests
                if box := self.pending.pop(message.get("id"), None):
                    box[1] = message
                    box[0].set()
            elif "id" in message:  # the agent asks something (an approval): may wait minutes for the user, so not on this thread
                threading.Thread(target=_request, args=(self, message), daemon=True).start()
            else:
                _update(message.get("params") or {})
        for box in list(self.pending.values()):  # the process ended: every waiting call fails, so its job reports it
            box[1] = {"error": {"message": "the Antigravity process ended unexpectedly"}}
            box[0].set()

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()


_lock = threading.RLock()
_acp, _last = None, 0.0
_jobs, _sessions = {}, {}  # job id -> job (saved as Jobs/<id>.json); session id -> job id, for the running agy process


def _save(job):
    core.save(JOBS / f"{job['id']}.json", json.dumps({k: v for k, v in job.items() if not k.startswith("_")}, indent=1, ensure_ascii=False))


def _load():
    JOBS.mkdir(parents=True, exist_ok=True)
    files = sorted(JOBS.glob("w*.json"), key=lambda f: f.stat().st_mtime)
    for old in files[:-200]:
        old.unlink()
    for f in files[-200:]:
        try:
            job = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if job.get("status") in LIVE:  # JARVIS was closed while it ran; a message continues it
            job["status"] = "interrupted"
            _save(job)
        job.setdefault("backend", "cli")  # jobs from before the SDK backend
        _jobs[job["id"]] = job


_load()


def _prepare_home():
    """JARVIS's sessions have their own agy settings: every action beyond the mode's allowance comes to JARVIS for approval, whatever
    the user chose for their own agy in the terminal (seen 2026-12-12: their "always-proceed" let commands run without asking).
    The sign-in stays the shared one; only settings, rules and conversations live here."""
    path = HOME / "antigravity-cli" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    if settings.get("toolPermission") != "request-review":
        core.save(path, json.dumps(settings | {"toolPermission": "request-review"}, indent=1))


def _client():
    global _acp, _last
    with _lock:
        if not (_acp and _acp.alive()):
            _sessions.clear()
            _prepare_home()
            _acp = Acp(COMMAND or [exe(), "acp", "--gemini-dir", str(HOME)])
        _last = time.time()
        return _acp


def _close_if_idle():
    global _acp
    with _lock:
        if _acp and time.time() - _last >= IDLE_CLOSE - 1 and not any(j["status"] in LIVE for j in _jobs.values()):
            _acp.close()
            _acp = None
            _sessions.clear()


def _changed(job):
    core.emit("worker", step="job", id=job["id"])


def _step(job, text):
    job["steps"] = (job["steps"] + [f"{time.strftime('%H:%M:%S')} {' '.join(text.split())[:160]}"])[-30:]
    core.log("worker", f"{job['id']} · {text[:150]}")
    _save(job)
    _changed(job)


def _update(params):
    """What the worker is doing: its plan, each tool call, its words (the last of which is the report)."""
    job, u = _jobs.get(_sessions.get(params.get("sessionId"))), params.get("update") or {}
    kind = u.get("sessionUpdate")
    if not job:
        return
    if kind == "agent_message_chunk":
        job.setdefault("_text", []).append((u.get("content") or {}).get("text") or "")
    elif kind == "tool_call":
        if "update_steps" in f"{u.get('name')} {u.get('title')}":
            return  # agy's own bookkeeping of its plan: noise in the log
        _step(job, f"{u.get('kind') or 'step'}: {u.get('title') or u.get('name') or ''}")
        if u.get("kind") in ("edit", "delete", "move"):
            job["files"] += [loc["path"] for loc in u.get("locations") or [] if loc.get("path") and loc["path"] not in job["files"]]
    elif kind == "tool_call_update" and u.get("status") == "failed":
        _step(job, f"✗ {u.get('title') or 'a step failed'}")
    elif kind == "plan":
        before = sum(e["status"] == "completed" for e in job["plan"])
        job["plan"] = [{"content": e.get("content", ""), "status": e.get("status", "pending")} for e in u.get("entries") or []]
        finished = [e["content"] for e in job["plan"] if e["status"] == "completed"]
        if len(finished) > before:  # the plan's progress shows in the chat, without the voice
            core.emit("message", role="note", text=f"🛠 Worker {job['id']} · {len(finished)}/{len(job['plan'])} · {finished[-1][:120]}")
        _save(job)
        _changed(job)


def _request(acp, message):
    """The agent asks before an action outside what its mode allows (a terminal command, a change outside its folder). The user's
    Hifazat mode decides, through the same Haan/Nahi approval as JARVIS's own actions."""
    if message.get("method") != "session/request_permission":
        return acp.reply(message["id"], error={"code": -32601, "message": f"JARVIS does not handle {message.get('method')}"})
    p = message.get("params") or {}
    job, call = _jobs.get(_sessions.get(p.get("sessionId"))), p.get("toolCall") or {}
    title, raw = call.get("title") or "an action", call.get("rawInput") or {}
    command = raw.get("command") or raw.get("commandLine") or raw.get("CommandLine") or "" if isinstance(raw, dict) else ""
    command = " ".join(command) if isinstance(command, list) else str(command)
    from .tools import read_only  # tools imports this module
    looks = call.get("kind") in ("read", "search", "fetch", "think") or bool(command and read_only(command))
    who = f"Worker {job['id']}" if job else "Worker"
    if job:
        _step(job, f"? {title}")
    ok = core.allowed(f"{who}: {title}" + (f"\n{command}" if command and command not in title else ""), risky=not looks)
    kinds = ("allow_once", "allow_always") if ok else ("reject_once", "reject_always")  # never "always": every request passes the mode
    option = next((o for k in kinds for o in p.get("options") or [] if o.get("kind") == k), None)
    if job:
        _step(job, f"{'✓ allowed' if ok else '✗ refused'}: {title}")
        if not ok:
            job["_refused"] = title  # agy ends its turn after a refusal, often without a report
    acp.reply(message["id"], {"outcome": {"outcome": "selected", "optionId": option["optionId"]}} if option else {"outcome": {"outcome": "cancelled"}})


def _why(error):
    text = str(error)
    if re.search(r"auth|sign.?in|log.?in", text, re.I):
        return "it is not signed in. Ask the user to connect it in Settings > Antigravity."
    return text[:300]


def _session_setup(acp, job):
    for method, params in (("session/set_config_option", {"configId": "thought_level", "value": job["effort"]}),
                           ("session/set_mode", {"modeId": "accept-edits"})):  # edits in its folder without asking; commands still ask
        acp.call(method, {"sessionId": job["session"]} | params)


def _begin(job, brief):
    if job.get("_cancelled"):
        return _end(job, "cancelled", "")
    if job["backend"] == "sdk":
        return _sdk_run(job, brief)
    try:
        acp = _client()
        rules = (SKILLS / "worker-rules.md").read_text(encoding="utf-8")
        job["session"] = acp.call("session/new", {"cwd": job["folder"], "mcpServers": [],
                                                  "_meta": {"antigravity": {"systemPrompt": {"append": rules}}}})["sessionId"]
        _sessions[job["session"]] = job["id"]
        _session_setup(acp, job)
    except Exception as e:
        job["_text"], job["_error"] = [], f"The worker could not start: {_why(e)}"
        return _finish(job, "error")
    if job.get("_cancelled"):
        return _end(job, "cancelled", "")
    _turn(job, brief)


def _resume(job, text):
    if job.get("_cancelled"):
        return _end(job, "cancelled", "")
    if job["backend"] == "sdk":
        return _sdk_run(job, text)
    try:
        acp = _client()
        if job["session"] not in _sessions:  # a new agy process: reopen the conversation without replaying it
            acp.call("session/resume", {"sessionId": job["session"], "cwd": job["folder"], "mcpServers": []})
            _sessions[job["session"]] = job["id"]
            _session_setup(acp, job)
    except Exception as e:
        job["_text"], job["_error"] = [], f"The job could not be continued: {_why(e)}"
        return _finish(job, "error")
    if job.get("_cancelled"):
        return _end(job, "cancelled", "")
    _turn(job, text)


def _turn(job, text):
    """One prompt. A prompt sent while another runs steers it (agy adds it to the running turn); the turn ends when all have returned."""
    with _lock:
        job["_open"] = job.get("_open", 0) + 1
        if job["_open"] == 1:
            job["_text"], job["status"] = [], "running"
    _changed(job)
    try:
        stop = _client().call("session/prompt", {"sessionId": job["session"], "prompt": [{"type": "text", "text": text}]}, timeout=None)
        stop = stop.get("stopReason", "end_turn")
    except Exception as e:
        stop, job["_error"] = "error", _why(e)
    with _lock:
        job["_open"] -= 1
        if job["_open"]:
            return
    _finish(job, stop)


# ------------------------------------------------------------------------------------------------- the SDK backend (API keys)

def _sdk_approve(job):
    """Before a terminal command the SDK worker asks; the Hifazat mode decides, as for the CLI worker and JARVIS itself."""
    def decide(call):
        from .tools import read_only  # tools imports this module
        command = antigravity.command_of(call.args or {})
        title = f"run {command}" if command else str(call.name)
        _step(job, f"? {title}")
        ok = core.allowed(f"Worker {job['id']}: {title}", risky=not (command and read_only(command)))
        _step(job, f"{'✓ allowed' if ok else '✗ refused'}: {title}")
        if not ok:
            job["_refused"] = title
        return ok
    return decide


def _sdk_chunk(job, chunk):
    t = antigravity.types
    if isinstance(chunk, t.Text):
        job.setdefault("_text", []).append(chunk.text)
    elif isinstance(chunk, t.ToolCall):
        name, path = str(chunk.name), antigravity.path_of(chunk)
        _step(job, f"{name}: {antigravity.command_of(chunk.args or {}) or path}")
        if name in ("create_file", "edit_file") and path and path not in job["files"]:
            job["files"].append(path)
    elif isinstance(chunk, t.ToolResult) and chunk.error:
        _step(job, f"✗ {chunk.name}: {chunk.error}")


async def _sdk_turns(job, text):
    """The job as an SDK conversation (kept on disk, so a later message resumes it). A message from the user while it works pauses the
    current step and continues with the instruction; cancel stops it."""
    rules = (SKILLS / "worker-rules.md").read_text(encoding="utf-8")
    s = antigravity.Session(f"worker {job['id']}", antigravity.WORK_MODELS,
                            lambda key, model, conversation: antigravity.work_config(job, key, model, conversation, rules, _sdk_approve(job)))
    s.conversation = job.get("session") or None
    job["_sdk"] = s

    async def watch():
        while True:
            await asyncio.sleep(0.2)
            if (job.get("_cancelled") or job.get("_steer")) and s.response is not None:
                return await s.cancel()

    try:
        while True:
            if job.get("_cancelled"):
                return "cancelled"
            job["_text"], watcher = [], asyncio.ensure_future(watch())
            try:
                stop = await s.turn(text, lambda chunk: _sdk_chunk(job, chunk))
                return "end_turn" if stop == "UNSPECIFIED" else stop.lower()
            except antigravity.types.AntigravityCancelledError:
                steer = job.pop("_steer", None)
                if steer is None or job.get("_cancelled"):
                    return "cancelled"
                text = (f"[New instruction from the user, via JARVIS]\n{steer}\n"
                        "Continue the job from where you were, taking this into account, and finish with the report.")
            finally:
                watcher.cancel()
                if s.conversation and job.get("session") != s.conversation:
                    job["session"] = s.conversation
                    _save(job)
    finally:
        job.pop("_sdk", None)
        await s.close()


def _sdk_run(job, text):
    with _lock:
        job["status"] = "running"
    _changed(job)
    try:
        stop = antigravity.run(_sdk_turns(job, text))
    except antigravity.Unavailable as e:
        stop, job["_error"] = "quota", str(e)
    except Exception as e:
        stop, job["_error"] = "error", str(e)[:300]
    _finish(job, stop)


# ------------------------------------------------------------------------------------------------- the end of a turn

def _brief(job):
    return BRIEF.format(id=job["id"], goal=job["goal"], context=job["context"] or "nothing beyond the goal", folder=job["folder"],
                        done_when=job["done_when"] or "the goal is met and you have checked it")


def _hand_over(job):
    """The backend ran out of allowance midway: once per job, the other backend continues it from the work folder (never both at once:
    the first has already stopped)."""
    old, other = job["backend"], "sdk" if job["backend"] == "cli" else "cli"
    if job.get("handed_over") or unready(other):
        return False
    with _lock:  # checking the other backend can take time; cancellation during that check wins
        if job.get("_cancelled") or job.get("handed_over") or job["status"] not in LIVE:
            return False
        if old == "cli":
            _sessions.pop(job["session"], None)
        steps = "\n".join(job["steps"][-10:]) or "(none recorded)"
        job.update(backend=other, handed_over=True, session="", status="starting", _text=[])
        job.pop("_error", None)
    _step(job, f"↪ {NAMES[old]} ka quota khatam: kaam {NAMES[other]} ko diya")
    core.emit("message", role="note", text=f"🛠 Worker {job['id']}: {NAMES[old]} ka quota khatam, kaam {NAMES[other]} pe jaari")
    threading.Thread(target=_begin, args=(job, _brief(job) + HANDOVER.format(old=NAMES[old], steps=steps)), daemon=True).start()
    return True


def _out_of_allowance(job):
    if job["backend"] == "sdk":
        return f"\n(Every Gemini API key is at its limit for now: {job.get('_error') or 'quota'}.)"
    try:
        return f"\n(The Antigravity CLI's allowance is used up; it refills {local_time(quota()['reset'])}.)"
    except Exception:
        return "\n(The Antigravity CLI's allowance is used up.)"


def _finish(job, stop):
    text, extra = "".join(job.get("_text") or []).strip(), ""
    report = REPORT.search(text)
    cancelled = bool(job.get("_cancelled")) or stop == "cancelled"
    # ACP may send a quota notice as the final message or as a JSON-RPC error. A refusal must never move to another worker.
    # A steering prompt can return end_turn after the original prompt has already reported a quota error.
    notice = f"{text}\n{job.get('_error', '')}"
    out = not (cancelled or report or job.get("_refused")) and (stop == "quota" or bool(OUT_OF_QUOTA.search(notice)))
    if out and _hand_over(job):
        return
    if cancelled or job.get("_cancelled"):
        status = "cancelled"
    elif report:
        status = report[1].lower()
    elif out:
        status, extra = "failed", _out_of_allowance(job)
    elif job.get("_refused"):  # seen 2026-12-12: after a "Nahi" agy stops without a word
        status, extra = "needs_input", (f"\n(The user refused the worker's request: {job['_refused']}. The worker stopped there. "
                                        "Ask the user how to go on, and send their answer with message.)")
    elif stop == "error" or job.get("_error"):
        status, text = "failed", notice.strip()
    elif stop == "end_turn" and text:
        status = "done"
    else:  # no words at all, or max_tokens, max_turn_requests, refusal
        status, extra = "failed", f"\n(The worker stopped without a report: {stop}.)"
    job.pop("_refused", None)
    _end(job, status, text + extra)


ICONS = {"done": "✅ kaam poora", "failed": "⚠️ kaam nahi hua", "needs_input": "❓ aap se kuch poochhna hai", "cancelled": "⏹ rok diya"}


def _end(job, status, report):
    global _last
    with _lock:
        if job.get("_cancelled"):
            status, report = "cancelled", ""
        job.update(status=status, report=report[-4000:], ended=time.strftime("%Y-%m-%d %H:%M"))
        for key in ("_cancelled", "_error", "_steer"):
            job.pop(key, None)
        _last = time.time()
    _save(job)
    _changed(job)
    core.log("worker", f"{job['id']} · {status}")
    core.emit("message", role="note", text=f"🛠 Worker {job['id']}: {ICONS.get(status, status)}")
    if status == "cancelled":  # the user stopped it and has already been told
        taken(job, "")
    else:
        files = ""
        if job["files"]:  # checked here, so the brain can report without spending a step on it
            here = [f for f in job["files"] if Path(f).exists()]
            gone = [f for f in job["files"] if f not in here]
            files = (f"\nFiles it touched, checked by the application: on disk: {', '.join(here) or 'none'}"
                     + (f"; not on disk now: {', '.join(gone)}" if gone else ""))
        told = f"Worker's report:\n{report[-3000:] or '(no report)'}{files}"
        if not taken(job, told):
            core.event(f"Background worker job {job['id']} ended: {status}. Goal: {job['goal']}\n{told}")
    timer = threading.Timer(IDLE_CLOSE, _close_if_idle)
    timer.daemon = True
    timer.start()


def _job(key):
    key = key.strip().lower()
    return _jobs.get(key if key.startswith("w") else f"w{key}")


def _meant(key):
    """(the job meant by an id, by words of its goal, or by nothing while only one runs; why none, in words for the brain)."""
    if job := _job(key):
        return job, ""
    live = [j for j in _jobs.values() if j["status"] in LIVE]
    wanted = re.findall(r"\w+", key.lower())
    if re.fullmatch(r"\s*w?\d+\s*", key, re.I):
        return None, f"Error: there is no job {key}. Use status to see the jobs."
    for jobs in (live, [j for j in _jobs.values() if j["status"] not in LIVE] if wanted else []):  # what runs is meant before what is done
        fit = [j for j in jobs if all(w in j["goal"].lower() for w in wanted)]
        if len(fit) == 1:
            return fit[0], ""
        if fit:
            return None, "Error: nothing was done, several jobs fit: " + "; ".join(f"{j['id']} ({j['goal'][:80]})" for j in fit[:8]) + ". Ask the user which one."
    return None, f"Error: no job fits '{key}'. Use status to see the jobs." if wanted else "Error: no job is running."


def start(goal, context="", done_when="", folder="", effort="", backend=""):
    goal, effort = " ".join(goal.split()), (effort or core.settings.get("worker_effort") or "low").strip().lower()
    backend = backend.strip().lower()
    if not goal:
        return "Error: task is empty: say what the worker should achieve."
    if effort not in EFFORTS:
        return "Error: effort must be low, medium or high."
    if backend not in ("", "auto", "cli", "sdk"):
        return "Error: backend must be cli, sdk, or empty to let the application choose."
    # Remember overlapping starts even if the other job finishes during a slow CLI quota check.
    with _lock:
        existing = {key for key, job in _jobs.items() if job["status"] not in LIVE}
    chosen, notes = pick(backend if backend in ("cli", "sdk") else "")
    path = Path(os.path.expandvars(folder.strip().strip('"'))).expanduser() if folder.strip() else core.WORK
    path = path if path.is_absolute() else core.WORK / path  # "my-site" is a new folder in the Work folder
    with _lock:  # reserve the goal atomically after the potentially slow account and quota checks
        same = next((j for key, j in _jobs.items() if (key not in existing or j["status"] in LIVE) and j["goal"].lower() == goal.lower()), None)
        if same:
            if same["status"] not in LIVE:
                return describe(same)
            return f"Already running as job {same['id']}: send changes with message instead of starting it again."
        if not chosen:
            return f"Error: no worker can take the job now ({'; '.join(notes)}). Do the work yourself, or tell the user when one frees up."
        path.mkdir(parents=True, exist_ok=True)
        path = path.resolve()  # the long name: the SDK engine refused writes under a short 8.3 one (SALARP~1), 2026-12-14
        number = max((int(k[1:]) for k in _jobs if k[1:].isdigit()), default=0) + 1
        job = {"id": f"w{number}", "goal": goal, "context": context.strip(), "done_when": done_when.strip(), "folder": str(path),
               "effort": effort, "backend": chosen, "status": "starting", "started": time.strftime("%Y-%m-%d %H:%M"), "session": "",
               "plan": [], "steps": [], "files": [], "report": ""}
        _jobs[job["id"]] = job
    _save(job)
    threading.Thread(target=_begin, args=(job, _brief(job)), daemon=True).start()
    core.emit("message", role="note", text=f"🛠 Worker {job['id']} shuru ({NAMES[chosen]}): {goal[:120]}")
    _changed(job)
    why = f" ({'; '.join(notes)}, so the {NAMES[chosen]} took it)" if notes else ""
    return (f"Started job {job['id']} on the {NAMES[chosen]} in {path} (effort {effort}){why}. You will get a message when it finishes, "
            "fails or needs an answer; until then do not check on it unless the user asks.")


def message(key, text):
    (job, none), text = _meant(key), text.strip()
    if not job:
        return none
    if not text:
        return "Error: the message is empty."
    if job["status"] == "starting":
        return f"Error: job {job['id']} is still starting; send the message again in a moment."
    if job["status"] == "running":
        _step(job, f"↪ {text}")
        if job["backend"] == "sdk":  # the SDK can't add to a running turn: the current step stops and the work continues with this
            job["_steer"] = f"{job['_steer']}\n{text}" if job.get("_steer") else text
            return f"Sent to job {job['id']}: it pauses its current step and continues with this instruction."
        threading.Thread(target=_turn, args=(job, f"[New instruction from the user, via JARVIS]\n{text}"), daemon=True).start()
        return f"Sent to job {job['id']}: it joins the running work."
    if not job.get("session"):
        return f"Error: job {job['id']} never started, so it can't continue. Start it again."
    job["status"] = "starting"
    _step(job, f"↪ {text}")
    threading.Thread(target=_resume, args=(job, f"[Message from the user, via JARVIS]\n{text}"), daemon=True).start()
    return f"Job {job['id']} continues with your message. You will get a message when it is done."


def cancel(key):
    job, none = _meant(key)
    if not job:
        return none
    with _lock:
        if job["status"] not in LIVE:
            return f"Job {job['id']} is not running ({job['status']})."
        job["_cancelled"] = True
    if job["backend"] == "sdk":  # its turn notices within a fraction of a second, or doesn't begin
        return f"Stopping job {job['id']}."
    if _acp and _acp.alive() and job.get("session") in _sessions:
        _acp.notify("session/cancel", {"sessionId": job["session"]})
    elif job["status"] == "running":  # its process is gone: nothing left to stop
        _end(job, "cancelled", "")
    return f"Stopping job {job['id']}."


def describe(job, full=False):
    plan = job["plan"]
    line = (f"{job['id']} [{job['status']}] {job['goal'][:150]} · on the {NAMES[job['backend']]} · folder {job['folder']} · "
            f"started {job['started']}")
    if plan:
        line += f" · plan {sum(e['status'] == 'completed' for e in plan)}/{len(plan)} steps done"
    if full:
        line += "".join([f"\nPlan: " + "; ".join(f"[{e['status']}] {e['content']}" for e in plan) if plan else "",
                         "\nRecent steps:\n" + "\n".join(job["steps"][-8:]) if job["steps"] else "",
                         f"\nReport:\n{job['report']}" if job["report"] else ""])
    return line


def report(key=""):
    if key.strip():
        job = _job(key)
        return describe(job, full=True) if job else f"Error: there is no job {key}."
    recent = sorted(_jobs.values(), key=lambda j: int(j["id"][1:]))[-8:]
    return "\n".join(describe(j) for j in reversed(recent)) or "No worker jobs yet."


def recent():
    """For the Settings page: the newest jobs first."""
    return [{"id": j["id"], "goal": j["goal"], "status": j["status"], "started": j["started"], "step": (j["steps"] or [""])[-1][9:],
             "backend": j["backend"],
             "done": sum(e["status"] == "completed" for e in j["plan"]), "total": len(j["plan"])}
            for j in sorted(_jobs.values(), key=lambda j: -int(j["id"][1:]))[:10]]
