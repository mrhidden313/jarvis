"""The 8 tools. Gemini (and the local model) read each docstring and the type hints as the tool's description."""
import fnmatch, functools, io, os, re, subprocess, time
from pathlib import Path
from urllib.parse import quote_plus
from PIL import ImageGrab
from . import core

vision = None  # set by Agent: vision(jpeg_bytes, question) -> answer
SKIP_DIRS = {"AppData", "node_modules", "__pycache__", "site-packages", "venv"}
RUNS_CODE = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".com", ".scr", ".lnk", ".reg", ".hta", ".jar", ".py"}
NO = "The user said no. Don't do it another way; ask what they want instead."

# "risky" mode runs a command without asking only if every piece of it just looks; anything unknown asks
LOOK_WORDS = set("dir ls gci gi gc cat type ps gps tasklist ipconfig systeminfo whoami hostname ping nslookup netstat findstr echo pwd "
                 "select sort measure group where ? ft fl fw write-output write-host out-string if else elseif for while switch".split())
LOOK_VERB = re.compile(r"(get|test|resolve|select|sort|measure|where|group|compare|convertto|convertfrom)-\w+|format-(table|list|wide)", re.I)
RISKY_CLICK = re.compile(r"send|submit|buy|pay|order|checkout|delete|remove|post|publish|confirm|subscribe|purchase|transfer|bhej", re.I)


def read_only(command):
    """True for PowerShell that only reads: known look-only cmdlets and tools, no redirects to files, no .NET or method calls."""
    text = re.sub(r"[\d*]?>\s*(\$null|&1)", "", command)
    if re.search(r"[`>]|::|\.\s*\w+\s*\(|/re(lease|new)", text, re.I):  # backtick, file redirect, [Type]::X, $x.Method(), ipconfig /release
        return False
    for part in re.split(r"&&|\|\||[|;\n{}()]", text):
        words = re.sub(r"^\s*(\$[\w:]+|\w+)\s*=", "", part).split()  # "$x = Get-Item" checks Get-Item; @{Name=...} keys are fine
        if not words:
            continue
        first = words[0].lower()
        if first in ("%", "foreach", "foreach-object"):  # with arguments these invoke methods ("% Kill")
            if len(words) > 1:
                return False
        elif not (first[0] in "$\"'[-" or first[0].isdigit() or first in LOOK_WORDS or LOOK_VERB.fullmatch(first)):
            return False
    return True


def web_address(text):
    """A URL as it is, a bare domain with https://, anything else as a Google search."""
    text = text.strip()
    if text.startswith(("http://", "https://")) or re.fullmatch(r"[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?", text):
        return text if text.startswith("http") else "https://" + text
    return "https://www.google.com/search?q=" + quote_plus(text)


def clip(text, limit=4000):
    """Long output floods the context: keep the head and the tail."""
    return text if len(text) <= limit else f"{text[:limit * 3 // 4]}\n…[{len(text) - limit} chars cut]…\n{text[-limit // 4:]}"


def resolve(path):
    p = Path(os.path.expandvars(path.strip().strip('"'))).expanduser()
    return p if p.is_absolute() else core.HOME / p


def tool(fn):
    """Show every call and its result in the live log; errors go back to Gemini as text so it can react."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        core.log("tool", f"{fn.__name__}({', '.join(f'{k}={repr(v)[:100]}' for k, v in kwargs.items())})")  # a whole file's content would flood the log
        start = time.time()
        try:
            out = fn(*args, **kwargs)
        except Exception as e:
            out = f"Error: {e}"
        core.log("err" if out.startswith("Error") else "tool", f"→ {out.splitlines()[0][:120] if out else '(empty)'}  ({time.time() - start:.2f}s)")
        return out
    return run


@tool
def list_folder(folder: str) -> str:
    """List the files and folders inside a folder. Takes a full path or a path inside the user's home, like 'Downloads' or 'Documents/notes'; shows size and date modified."""
    base, rows = resolve(folder), []
    for e in sorted(os.scandir(base), key=lambda e: (e.is_file(), e.name.lower())):
        try:
            st = e.stat()
            rows.append(f"{e.name}/" if e.is_dir() else f"{e.name}  {st.st_size // 1024} KB  {time.strftime('%Y-%m-%d', time.localtime(st.st_mtime))}")
        except OSError:
            rows.append(e.name)
    return clip(f"{base} ({len(rows)} items)\n" + "\n".join(rows))


@tool
def read_file(file: str, start_line: int = 1) -> str:
    """Read a text file such as notes, code, logs or csv. Returns up to 150 lines from start_line; call again with a later start_line to read more."""
    path, start = resolve(file), max(start_line, 1)
    if path.stat().st_size > 20_000_000:
        return "Error: the file is over 20 MB, too big to read."
    # shortcut: binary files (pdf, docx) come out as garbage; add Gemini document reading when it's needed
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    part = lines[start - 1:start + 149]
    return clip("\n".join(part)) + f"\n[lines {start}-{start + len(part) - 1} of {len(lines)}]"


@tool
def write_file(file: str, content: str) -> str:
    """Create or overwrite a text file (code, notes, config, html) with exactly this content; missing folders are made. Build projects file by file with it."""
    path = resolve(file)
    if not core.allowed(f"{'Overwrite' if path.exists() else 'Create'} {path} ({len(content.splitlines())} lines)", risky=path.exists()):
        return NO
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return f"Wrote {len(content.splitlines())} lines to {path}."


@tool
def find_files(name: str, folder: str = "~") -> str:
    """Find files or folders by name. Searches inside folder (default: the user's home); name is part of a name like 'invoice' or a pattern like '*.pdf'."""
    pattern = name if any(c in name for c in "*?[") else f"*{name}*"
    hits, deadline = [], time.time() + 10
    for root, dirs, files in os.walk(resolve(folder)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith((".", "$"))]
        hits += [os.path.join(root, f) for f in fnmatch.filter(dirs + files, pattern)]
        if len(hits) >= 50 or time.time() > deadline:
            return "\n".join(hits[:50]) + "\n(stopped early, more may exist)"
    return "\n".join(hits) or f"Nothing named '{name}' in {resolve(folder)}"


@tool
def open_item(target: str) -> str:
    """Open a file, folder or app. Give a path or an app name like 'notepad', 'calc' or 'Downloads'."""
    path = resolve(target)
    item = str(path) if path.exists() else target
    if Path(item).suffix.lower() in RUNS_CODE and not core.allowed(f"Open {item}"):
        return NO
    os.startfile(item)
    return f"Opened {item}"


@tool
def open_chrome(url_or_search: str) -> str:
    """Open a website or a Google search in the user's own Chrome, for the user to look at. Give a URL like 'youtube.com' or the words to search. To read or use a page yourself, use browser instead."""
    url = web_address(url_or_search).replace('"', "%22")  # a raw quote would break out of the argument
    os.startfile("chrome", arguments=f'"{url}"')
    return f"Opened Chrome: {url}"


@tool
def screenshot(question: str = "What is on the screen?") -> str:
    """Look at the user's screen and answer a question about it. Covers all monitors; ask things like 'what does this error say?' or 'which apps are open?'."""
    image = ImageGrab.grab(all_screens=True)
    image.thumbnail((1600, 1600))
    jpeg = io.BytesIO()
    image.convert("RGB").save(jpeg, "JPEG", quality=80)
    return vision(jpeg.getvalue(), question)


COMMAND_WAIT = 120  # seconds


@tool
def run_command(command: str) -> str:
    """Run a PowerShell command on the user's Windows PC. Use it only when the other tools can't do the job (system info, processes, network, moving or deleting files, installing, running code); the user may be asked to approve it first.
    It waits until the command finishes (at most 2 minutes), so start anything that keeps running, such as an app, a script with a window
    or a server, with Start-Process (for example Start-Process python 'app.py'): it then runs on its own and you can go on."""
    if not core.allowed(command, risky=not read_only(command)):
        return NO
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'\n" + command
    p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],  # not -EncodedCommand: that turns errors into CLIXML
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", cwd=core.HOME,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        out = p.communicate(timeout=COMMAND_WAIT)[0]
    except subprocess.TimeoutExpired:  # an app window it opened holds the output pipe: stop waiting, but leave the app open
        return f"Still running after {COMMAND_WAIT} s, left running (an app window or a server?). If it should have finished, it may be stuck."
    return clip(out.strip() or f"(no output, exit code {p.returncode})")


_playwright = _page = None
# numbers the clickable things on screen so the model can say "click 7"
NUMBER_JS = r"""() => { let n = 0; document.querySelectorAll('[data-jarvis]').forEach(e => e.removeAttribute('data-jarvis'));
  return [...document.querySelectorAll('a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=textbox],[contenteditable=true]')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight; })
    .slice(0, 80).map(e => { e.setAttribute('data-jarvis', ++n);
      const label = e.innerText || e.value || e.placeholder || e.getAttribute('aria-label') || e.title || e.name || '';
      return `[${n}] ${e.tagName.toLowerCase()}: ${label.trim().replace(/\s+/g, ' ').slice(0, 70)}`; }).join('\n'); }"""


def _browser():
    """JARVIS's own Chrome window (separate profile, so logins there stay); opened on first use, reopened if the user closed it."""
    global _playwright, _page
    if _page is None or _page.is_closed():
        from playwright.sync_api import sync_playwright
        _playwright = _playwright or sync_playwright().start()
        context = _playwright.chromium.launch_persistent_context(str(core.ROOT / ".chrome-jarvis"), channel="chrome", headless=False,
                                                                 no_viewport=True, args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                                                                 ignore_default_args=["--enable-automation"])  # no "robot" marks, so fewer captchas
        _page = context.pages[0] if context.pages else context.new_page()
        _page.set_default_timeout(10_000)
    return _page


# a captcha the user must solve: a visible reCAPTCHA/hCaptcha/Cloudflare box, Cloudflare's wait page or Google's "unusual traffic" page
CAPTCHA_JS = r"""() => location.pathname.startsWith('/sorry/') || document.title === 'Just a moment...' ||
  [...document.querySelectorAll('iframe')].some(f => /recaptcha\/.*(size=normal|bframe)|hcaptcha\.com.*(checkbox|challenge)|challenges\.cloudflare\.com/.test(f.src)
    && f.getBoundingClientRect().height > 30)"""


def _read(page):
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(600)  # let scripts draw the page
    if page.evaluate(CAPTCHA_JS):
        page.bring_to_front()
        core.emit("message", role="jarvis", text="Chrome mein captcha aaya hai. Please use hal kar dein, hal hote hi kaam khud aage chalega.")
        for _ in range(90):  # up to 3 minutes for the user to solve it
            page.wait_for_timeout(2000)
            if not page.evaluate(CAPTCHA_JS):
                break
        else:
            return "A captcha is blocking this page and the user did not solve it in 3 minutes. Tell the user."
        page.wait_for_load_state("domcontentloaded")
    return clip(f"{page.title()}\n{page.url}\n\nText:\n{clip(page.inner_text('body'), 2500)}\n\nOn screen ([number] = target):\n{page.evaluate(NUMBER_JS)}", 6000)


@tool
def browser(action: str, target: str = "", text: str = "", enter: bool = False) -> str:
    """Use a Chrome window yourself: read pages, click, fill in forms, check a website. Actions:
    open (target = URL or words to search), read (text and numbered buttons/links/fields on screen), click (target = [number] from read, or visible text),
    type (target = field number; text = what to type; enter=True presses Enter after), screenshot (text = question about how the page looks),
    scroll (target = up or down), back. open, click, scroll and back return the page like read does."""
    page = _browser()
    if action == "open":
        page.goto(web_address(target))
    elif action == "click" or action == "type":
        el = page.locator(f"[data-jarvis='{target.strip('[] ')}']") if target.strip("[] ").isdigit() else page.get_by_text(target).first
        label = el.evaluate("e => (e.innerText || e.value || e.getAttribute('aria-label') || e.placeholder || '').trim().slice(0, 80)") or target
        if action == "type":
            if not core.allowed(f"Browser: type '{text}' into '{label}' on {page.url}", risky=False):
                return NO
            el.fill(text)
            if enter:
                el.press("Enter")
                return _read(page)
            return f"Typed into '{label}'."
        if not core.allowed(f"Browser: click '{label}' on {page.url}", risky=bool(RISKY_CLICK.search(label))):
            return NO
        el.click()
    elif action == "scroll":
        page.mouse.wheel(0, -700 if target == "up" else 700)
    elif action == "back":
        page.go_back()
    elif action == "screenshot":
        return vision(page.screenshot(type="jpeg", quality=70), text or "Describe this page briefly.")
    elif action != "read":
        return "Error: action must be open, read, click, type, screenshot, scroll or back."
    return _read(page)


@tool
def say(message: str) -> str:
    """Say something to the user out loud right away while you keep working: your plan when a task starts, or a short update after a big step.
    Put it in the same response as your next tool call so it costs no time. Not for your final answer."""
    core.speak(message)
    return "Said. Keep working."


ALL = [list_folder, read_file, write_file, find_files, open_item, open_chrome, screenshot, run_command, browser, say]
