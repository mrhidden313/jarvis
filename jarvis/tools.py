"""JARVIS's tools. Gemini (and the local model) read each docstring and the type hints as the tool's description."""
import contextlib, difflib, fnmatch, functools, glob, io, json, mimetypes, os, re, shutil, subprocess, threading, time, urllib.error, urllib.parse, urllib.request, zipfile
from collections import Counter
from pathlib import Path
from urllib.parse import quote_plus, unquote, urlparse
from xml.etree import ElementTree
from . import aware, core, history as chats, notes, presence, reminders, screen, sound, uia
from . import worker as background

vision = None  # set by Agent: vision(data, question, mime="image/jpeg") -> answer
search = None  # set by Agent: search(query) -> a short answer with its sources, by Gemini's Google Search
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


# what a tool call may do on words that were heard badly: look. Everything else waits for the user's yes (meant)
LOOKS = {"list_folder", "read_file", "find_files", "web_search", "screenshot", "history", "say"}
LOOK_ACTIONS = {"computer": {"windows", "look", "wait"}, "browser": {"read", "screenshot", "images"}, "memory": {"recall"}, "reminder": {"list"},
                "youtube": {"search", "downloads", "playing"}, "worker": {"status"}, "goal": {"status", "stop"}, "volume": {""}}

MISHEARD = "Nothing was done: the user's words were heard badly, and they did not confirm them. Call no more tools; ask in one short sentence what they said."
UNCLEAR = " [heard badly: some words may be missing or wrong. Leave it aside if it doesn't fit the task, or ask]"  # added to words that join a task


def meant(name, args):
    """Whether this call may go ahead as far as the user's words go. Words that were heard badly do nothing by themselves: before their first step
    that changes anything the user is asked once whether that is what they said. On 16 Dec half a sentence had a background job writing files."""
    looks = name in LOOKS or name == "run_command" and read_only(str(args.get("command", ">"))) or \
        str(args.get("action", args.get("to", ""))).strip().lower() in LOOK_ACTIONS.get(name, ())
    if looks or _request["heard"]:
        return True
    if _request["heard"] is None:
        words = core.redact(_request["words"], said=True)[:200]  # it is read out: no password in it
        _request["heard"] = core.confirm(f"Awaaz saaf nahi aayi. Main ne yeh suna:\n«{words}»\nYehi kaha tha?",
                                         voice=f"Awaaz saaf nahi aayi. Kya aap ne yeh kaha: {words}? Haan ya nahi?")
    return _request["heard"]


URL = re.compile(r"https?://[^\s<>\"'`)\]]+")
_seen_urls = {}  # every URL in a tool result or a user message, oldest first


def note_urls(text):
    """Remember the URLs in text, so download can tell a real link from one the model made up (seen 2026-12-11: invented image links)."""
    for url in URL.findall(text or ""):
        _seen_urls[url.rstrip(".,;:'")] = None
    while len(_seen_urls) > 5000:
        del _seen_urls[next(iter(_seen_urls))]


# one at a time at the mouse, the keyboard and the order of the windows: a step of the brain's turn, or a goal in the background (goal.py)
hands = threading.RLock()
AT_SCREEN = {"computer", "open_chrome", "youtube", "screenshot"}


def tool(fn):
    """Show every call and its result in the live log; errors go back to Gemini as text so it can react."""
    words = [name for name, kind in fn.__annotations__.items() if kind is str]

    @functools.wraps(fn)
    def run(*args, **kwargs):
        for name in words:  # the model sometimes sends a bare number for text: target=107 (15 Dec)
            if isinstance(kwargs.get(name), (int, float)) and not isinstance(kwargs[name], bool):
                kwargs[name] = str(int(kwargs[name]) if kwargs[name] == int(kwargs[name]) else kwargs[name])
        shown = {**kwargs, "text": "•••"} if _secret_call(fn.__name__, kwargs) else kwargs  # a password typed for the user is never written down
        if fn.__name__ == "memory" and kwargs.get("action") == "secret":
            shown = {**kwargs, "note": str(kwargs.get("note", "")).partition(":")[0] + ": •••"}
        core.log("tool", f"{fn.__name__}({', '.join(f'{k}={repr(v)[:100]}' for k, v in shown.items())})")  # a whole file's content would flood the log
        start = time.time()
        try:
            # a saved secret goes nowhere but into the field it is for (computer and browser see to that themselves), unless the user says so
            own = fn.__name__ in ("memory", "say") or fn.__name__ in ("computer", "browser") and kwargs.get("action") == "type"
            sent = [] if own else core.secrets_in(" ".join(map(str, [*args, *kwargs.values()])))
            with hands if fn.__name__ in AT_SCREEN else contextlib.nullcontext():
                out = MISHEARD if not meant(fn.__name__, kwargs) else fn(*args, **kwargs) if not sent or core.confirm(f"Aap ka saved secret '{sent[0]}' yahan ja raha hai: {fn.__name__}. Jaane dun?", voice=True) else NO
        except Exception as e:
            out = f"Error: {e}"
        out = core.hide(out)  # the model never learns a saved password, so it can't tell it either
        note_urls(out)
        core.log("err" if out.startswith("Error") else "tool", f"→ {out.splitlines()[0][:120] if out else '(empty)'}  ({time.time() - start:.2f}s)")
        if fn.__name__ != "say":  # into the transcript too; what was read out of a transcript or the memory isn't written down a second time
            gave = "" if fn.__name__ in ("history", "memory") and not out.startswith("Error") else " → " + " ".join(out.split())[:300]
            core.transcript("step", f"{fn.__name__}({', '.join(f'{k}={repr(v)[:200]}' for k, v in shown.items())}){gave}")
        return out
    return run


@tool
def list_folder(folder: str) -> str:
    """List the files and folders inside a folder, with size and date modified. Takes a full path or a path relative to the user's home folder."""
    base, rows = resolve(folder), []
    for e in sorted(os.scandir(base), key=lambda e: (e.is_file(), e.name.lower())):
        try:
            st = e.stat()
            rows.append(f"{e.name}/" if e.is_dir() else f"{e.name}  {st.st_size // 1024} KB  {time.strftime('%Y-%m-%d', time.localtime(st.st_mtime))}")
        except OSError:
            rows.append(e.name)
    return clip(f"{base} ({len(rows)} items)\n" + "\n".join(rows))


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _paragraph(p):
    return "".join(n.text or "" if n.tag == W + "t" else "\t" if n.tag == W + "tab" else "\n" if n.tag in (W + "br", W + "cr") else ""
                   for n in p.iter())


def _docx(path):
    """A Word file's text, tables as 'cell | cell' rows. A .docx is a zip of XML, so no Word or extra package is needed."""
    with zipfile.ZipFile(path) as z:
        body = ElementTree.fromstring(z.read("word/document.xml")).find(W + "body")
    lines = []
    for block in body:
        if block.tag == W + "p":
            lines.append(_paragraph(block))
        elif block.tag == W + "tbl":
            for row in block.iter(W + "tr"):
                lines.append(" | ".join(" ".join(_paragraph(p) for p in cell.iter(W + "p")).strip() for cell in row.findall(W + "tc")))
        else:  # content controls and the like hold paragraphs too
            lines += [_paragraph(p) for p in block.iter(W + "p")]
    return "\n".join(lines)


def _xlsx(path):
    from openpyxl import load_workbook
    book, lines = load_workbook(path, read_only=True, data_only=True), []  # data_only: the values formulas worked out, not the formulas
    try:
        for sheet in book.worksheets:
            lines.append(f"--- sheet {sheet.title} ---")
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    lines.append(" | ".join(cells))
    finally:
        book.close()
    return "\n".join(lines)


def _pdf(path):
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("the PDF is locked with a password; ask the user for it or to unlock it")
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    if sum(map(len, pages)) < 30 * len(pages):  # hardly any text: scanned pages or photos, so Gemini reads them
        return vision(Path(path).read_bytes(), "Write out all the text of this document as plain text, page by page; start each page with '--- page N ---'.",
                      "application/pdf")
    return "\n".join(f"--- page {n} ---\n{text}" for n, text in enumerate(pages, 1))


@functools.lru_cache(maxsize=8)  # reading on page by page doesn't convert the document again; mtime is in the key, so an edited file is read anew
def _document(path, mtime):
    """The text of a PDF, Word or Excel file; None for any other file."""
    ext = Path(path).suffix.lower()
    if ext in (".doc", ".xls", ".ppt"):
        raise ValueError(f"the old {ext} format can't be read; ask the user to save it as {ext}x, or open it for them with open_item")
    return {".pdf": _pdf, ".docx": _docx, ".docm": _docx, ".xlsx": _xlsx, ".xlsm": _xlsx}.get(ext, lambda p: None)(path)


@functools.lru_cache(maxsize=8)  # reading on page by page costs no new request; the time bucket keeps a page at most 10 minutes old
def _webpage(url, bucket):
    r = _tavily("/extract", {"urls": [url], "format": "markdown"})
    if not r.get("results"):
        why = (r.get("failed_results") or [{}])[0].get("error", "no text came back")
        raise ValueError(f"the page couldn't be read ({why}); open it with browser instead")
    return r["results"][0].get("raw_content") or ""


@tool
def read_file(file: str, start_line: int = 1) -> str:
    """Read a file: text (notes, code, logs, csv, README) or a document: PDF (scanned ones too), Word .docx or Excel .xlsx; of a picture
    it tells what is on it.
    Also a web page by its URL (documentation, an article, a release page), read in the background as clean text.
    Returns up to 150 lines from start_line; call again with a later start_line to read more."""
    start = max(start_line, 1)
    if re.match(r"https?://", file.strip()):
        if not core.settings.get("search", True):
            return "Error: web search is switched off in Settings, so web pages can't be read."
        lines = _webpage(file.strip(), int(time.time() // 600)).splitlines()
        part = lines[start - 1:start + 149]
        if start == 1:
            core.transcript("source", file.strip())
        return clip("\n".join(part)) + f"\n[lines {start}-{start + len(part) - 1} of {len(lines)}]"
    path = resolve(file)
    if path.stat().st_size > 20_000_000:
        return "Error: the file is over 20 MB, too big to read."
    if (mime := mimetypes.guess_type(path.name)[0] or "").startswith("image/") and path.suffix.lower() != ".svg":
        return f"Picture {path}: " + vision(path.read_bytes(), "What is on this picture: the subject, the main colours, and any text or logo?", mime)
    text = _document(str(path), path.stat().st_mtime)
    lines = (path.read_text(encoding="utf-8", errors="replace") if text is None else text).splitlines()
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
def edit_file(file: str, old: str, new: str) -> str:
    """Change part of an existing text file: the exact text old, copied from read_file and found only once in the file, becomes new.
    For a small change to a long file this is faster and safer than rewriting it with write_file."""
    path = resolve(file)
    if not path.is_file():
        return f"Error: {path} does not exist; create it with write_file."
    with open(path, encoding="utf-8", newline="") as f:  # newline="": the file keeps its own line endings
        text = f.read()
    if "\r\n" in text:
        old, new = (s.replace("\r\n", "\n").replace("\n", "\r\n") for s in (old, new))
    found = text.count(old) if old else 0
    if found != 1:
        return (f"Error: the text to replace is {'not in' if not found else f'{found} times in'} {path}. Copy a longer piece, exactly "
                "as read_file shows it, so it matches one place.")
    if not core.allowed(f"Edit {path} ({len(old.splitlines())} lines -> {len(new.splitlines())})", risky=True):
        return NO
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(old, new))
    return f"Edited {path}: {len(old.splitlines())} lines replaced with {len(new.splitlines())}."


@tool
def find_files(name: str, folder: str = "~") -> str:
    """Find files or folders by name inside folder (default: the user's home folder). name is part of a name, or a wildcard pattern with * and ?."""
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
    """Open a file, folder or application, as a double-click would. Give a path, or an application name that Windows can start."""
    if name := _browser_named(target):
        return _show(name=name)
    path = resolve(target)
    item = str(path) if path.exists() else target
    if Path(item).suffix.lower() in RUNS_CODE and not core.allowed(f"Open {item}"):
        return NO
    os.startfile(item)
    return f"Opened {item}"


# The user's own browser (Settings > Aam > Browser): Chromium browsers by their install folder, each with its own profiles
BROWSERS = {"Chrome": (r"Google\Chrome", "chrome.exe"), "Chrome Beta": (r"Google\Chrome Beta", "chrome.exe"),
            "Chrome Dev": (r"Google\Chrome Dev", "chrome.exe"), "Chrome Canary": (r"Google\Chrome SxS", "chrome.exe"),
            "Edge": (r"Microsoft\Edge", "msedge.exe"), "Brave": (r"BraveSoftware\Brave-Browser", "brave.exe")}


BROWSER_TITLE = re.compile(r" - (Google Chrome|Microsoft\W*Edge|Brave)\b")  # a browser window with tabs; a site's app window or the profile chooser has no such title


def _profiles(name):
    """What a browser itself notes about its profiles; {} when it was never opened yet, or has a layout this doesn't know."""
    try:
        return json.loads(Path(os.environ["LOCALAPPDATA"], BROWSERS[name][0], "User Data", "Local State").read_text(encoding="utf-8"))["profile"]
    except (OSError, ValueError, KeyError):
        return {}


def browsers():
    """The browsers on this PC: name -> (program, {profile folder: what the profile is called, with its Google account's name})."""
    found = {}
    for name, (folder, program) in BROWSERS.items():
        exe = next((p for base in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(base)
                    for p in [Path(os.environ[base], folder, "Application", program)] if p.exists()), None)
        if exe:
            found[name] = (str(exe), {d: " · ".join(dict.fromkeys(filter(None, (p.get("name"), p.get("gaia_name")))))
                                      for d, p in _profiles(name).get("info_cache", {}).items()})
    return found


PLAIN = r"\b(normal|regular|simple|stable|ordinary|standard|original|aam|saada|asli|google)\b"  # "normal Chrome", "Google Chrome": the edition without a second name


CHROME = r"(?:chrome|کروم|क्रोम)"
# a browser as a sentence names it, the user's (in any of their scripts) or JARVIS's own; plain "Chrome" may be any edition of it
NAMED = {"Chrome": rf"(?:{PLAIN}|\b(?:گوگل|نارمل|عام|गूगल|नॉर्मल|आम)\b)\W+{CHROME}\b(?!\W+(?:beta|dev|canary|بیٹا|बीटा))", "Chrome Beta": rf"\b{CHROME}\W+(?:beta\b|بیٹا|बीटा)",
         **{b: rf"\b{b}\b" for b in BROWSERS if b not in ("Chrome", "Chrome Beta")}}
# what the user said this turn; the browser profile it asked for, when there is none of that name; whether a window full of tabs was kept open
# heard: True, or None when the words were heard badly and the user hasn't been asked yet; then the answer
_request = {"typed": set(), "words": "", "profile": "", "kept": False, "stopped": lambda: False, "spoke": lambda: False, "computer": False, "heard": True}
listening = lambda: False  # whether the user is speaking right now; main.py says


def hear(text, stopped=lambda: False, spoke=lambda: False, unclear=False):
    """A new message of the user: its links are real ones, and the browser and profile it names hold for this turn. stopped: whether the user
    has ended this turn; spoke: whether they said something that the brain hasn't been told yet; unclear: whether it was heard badly (meant)."""
    note_urls(text)
    with hands:  # a goal that is writing right now has its own in there for that moment (put)
        _request.update(typed=set(), words=text.replace(UNCLEAR, ""), profile="", kept=False, stopped=stopped, spoke=spoke, computer=bool(core.settings["computer"]),
                        heard=None if unclear or UNCLEAR in text else True)


def _halt():
    """Why the mouse and keyboard must stay still: the turn that wanted them is over, or computer use was switched off meanwhile."""
    if _request["stopped"]():
        return "the user stopped the work; nothing more was pressed"
    return "the user switched computer use off; nothing more was pressed" if _request["computer"] and not core.settings["computer"] else ""


screen.halt = _halt


# the user's own words for all of it: "Chrome band karo", "yeh window band karo"; not "Chrome mein do gaane hain, ek band karo"
ALL_OF_IT = re.compile(r"\b(?:windows?|browser|chrome(?: beta)?|edge|brave|sab|saar[aei]|sare|tamam|all|ونڈوز?|براؤزر|کروم(?: بیٹا)?|سب|سار[اےی]|تمام|विंडो|ब्राउज़र|क्रोम|सब|सारे|सारी)"
                       r"(?!\w|\W+(?:beta|بیٹا|mein|main|me|pe|par|ka|ki|ke|se|in|of|میں|پر|کا|کی|کے|سے|में|पर|का|की|के|से)(?:\s|$))", re.I)


def _keeps_tabs(windows):
    """What to answer instead of closing browser windows that hold several tabs, '' when they may go. Two songs played, the user wanted one off,
    and the X of the window took both and a third tab (16 Dec). The user's own words for all of it are enough; else the call is sent back once, and
    when it comes again the user is asked."""
    count = sum(len(uia.tabs(w.hwnd)) or 2 * bool(BROWSER_TITLE.search(w.title)) for w in windows)  # in full screen the tabs are hidden: there may be more
    if count < 2 or ALL_OF_IT.search(_request["words"]):
        return ""
    if _request["kept"]:
        return "" if core.confirm(f"Is se {count} tabs ek saath band ho jayenge. Sab band kar dun?", voice=True) else NO
    _request["kept"] = True
    return (f"Error: nothing was closed. That closes {count} tabs at once, and the user did not say so. Close the one they mean with computer close and words of "
            "its title; youtube pause with words of its title only stops its sound. If they do want all of it closed, make the same call again: they are asked then.")


def _browser_named(text):
    """The browser these words name, looked up among those installed now, or None. Plain "Chrome" is the user's own edition of it, chosen in
    Settings; "normal Chrome" or "Google Chrome" is the one that is not Beta, Dev or Canary (the user's rule, 16 Dec)."""
    words, own = text.lower(), core.settings.get("browser") or "Chrome"
    name = " ".join(re.sub(rf"\b(microsoft|browser|the|my)\b|\.exe$|{PLAIN}", " ", words).split())
    if name == "chrome" and own.startswith("Chrome") and not re.search(PLAIN, words):
        return own
    return next((b for b in browsers() if b.lower() == name), None)


def _not_here(browser):
    """The answer to a browser that isn't on this PC: what is."""
    return (f"Error: nothing was opened. '{browser}' is not on this PC. Its browsers: {', '.join(browsers()) or 'none that I know'} (in Settings: "
            f"{core.settings.get('browser') or 'Chrome'}). Ask the user which one, unless one of these is plainly what they said.")


def _where(browser, profile):
    """(browser, profile folder, '') for the words the user named them with, or (None, '', what to answer). Nothing named: None and '', which
    _show takes as the ones in Settings. An edition of Chrome in the user's own words holds, though the call leaves it out: open_chrome for
    "Google Chrome mein kholo" came without it three times of three (16 Dec)."""
    if browser.strip().lower() in ("", "chrome"):
        said = [b for b, words in NAMED.items() if b.startswith("Chrome") and re.search(words, _request["words"], re.I)]
        browser = ("normal Chrome" if said[0] == "Chrome" else said[0]) if len(said) == 1 else browser
    name = _browser_named(browser) if browser.strip() else None
    if browser.strip() and not name:
        return None, "", _not_here(browser)
    words = [w for w in re.findall(r"\w+", profile.lower()) if w not in ("profile", "account", "default", "the", "my", "wali", "wala")]
    missing = _request["profile"]
    if missing and difflib.SequenceMatcher(None, missing, " ".join(words)).ratio() < 0.6:  # it then opened another profile by itself (16 Dec)
        return None, "", (f"Error: nothing was opened. The user asked for the profile '{missing}', which is not there, and this is another one. End your turn "
                          "with one short question: which profile do they mean?")
    if not words:
        return name, "", ""
    first, here = name or core.settings.get("browser") or "Chrome", {b: profiles for b, (_, profiles) in browsers().items()}
    fit = {b: [d for d, label in profiles.items() if set(words) <= set(re.findall(r"\w+", f"{label} {d}".lower()))] for b, profiles in here.items()}
    for b, found in fit.items():  # the one called exactly so wins: "Office" over "Office 2"
        exact = [d for d in found if " ".join(words) in here[b][d].lower().split(" · ")]
        fit[b] = exact if len(exact) == 1 else found
    if not fit.get(first) and browser.strip().lower() in ("", "chrome"):  # no edition was named: the only one that has it is meant
        first = next((b for b in fit if len(fit[b]) == 1 and sum(map(len, fit.values())) == 1), first)
    if len(found := fit.get(first, [])) == 1:
        return first, found[0], ""
    _request["profile"] = " ".join(words)
    called = lambda b, folders: ", ".join(f"{here[b][d]} ({d})" for d in folders)
    other = "; ".join(f"{b} has {called(b, fit[b])}" for b in fit if b != first and fit[b])
    return None, "", (f"Error: nothing was opened. " + (f"Several profiles of {first} fit '{profile}': {called(first, found)}. " if found else
                      f"{first} has no profile '{profile}'. Its profiles: {called(first, here.get(first, ())) or 'none'}. ") + (other and f"But {other}. ")
                      + "Names are often misheard: if exactly one sounds like what the user said, use it; otherwise end your turn by asking which one they mean.")


_own_chrome = set()  # process ids of the separate Chrome that the browser tool drives: never taken for the user's


def _browser_windows(name, profiles, profile=""):
    """The user's open windows of that browser, front to back; with a profile chosen in Settings, not those that show another one's name.
    profile: the one the user named: only the windows that show its name, and no other profile has that name."""
    found = [w for w in uia.windows() if w.app == Path(BROWSERS[name][0]).name and uia.pid(w.hwnd) not in _own_chrome]
    mine = profile or _own_profile(name)
    if mine and (profile or len(found) > 1):
        called = lambda profile: {part.lower() for part in profiles.get(profile, "").split(" · ") if part}
        others = set().union(*(called(p) for p in profiles if p != mine))
        fits = (lambda shown: shown in called(mine) - others) if profile else lambda shown: shown not in others - called(mine)
        found = [w for w in found if fits(uia.account(w.hwnd).lower())]
    return found


def _own_profile(name):
    """The profile folder chosen in Settings, '' for another browser than the one chosen there."""
    return core.settings.get("browser_profile") or "" if name == (core.settings.get("browser") or "Chrome") else ""


def _place(address):
    """('site.com', 'page?x=1') of a link, without the www or a prefix for phones or a language (m., en.): the same site to the user."""
    host, _, page = re.sub(r"^\w+://", "", address.strip()).partition("/")
    return re.sub(r"^(www|m|[a-z]{2})\.(?=[^.]+\.)", "", host.lower()), page.rstrip("/")


def _has_words(title, words):
    """Every one of these words starts a word of the title."""
    wanted = re.findall(r"\w+", words.lower())
    return bool(wanted) and all(re.search(r"(?<!\w)" + re.escape(w), title.lower()) for w in wanted)


def _open_tab(windows, url, tab):
    """The window that shows this link's site after its open tab was brought up, or None. Titles only point to a tab; its address decides.
    A browser tells nothing of its page while another window covers it, and the user's mic button puts JARVIS's window there: such a
    window is brought in front before it is judged, else the tab it shows is taken for missing and opened twice (15 Dec)."""
    site = _place(url)[0]
    for w in windows:
        if _place(uia.address(w.hwnd, 1))[0] == site:
            return w
    label = [p for p in site.split(".")[:-1] if p not in ("web", "m", "app", "co", "com", "org")][-1:]
    named = lambda title: _has_words(title, tab) or bool(label) and _has_words(title, label[0])
    for w in windows:
        if not (here := uia.address(w.hwnd)) and uia.activate(w.hwnd):
            here = uia.address(w.hwnd, 4)
        tabs = uia.tabs(w.hwnd)
        if _place(here)[0] == site or not here and named(_showing(w) or uia.title(w.hwnd)):
            return w
        for t in tabs:
            if not t.selected and named(t.title) and uia.choose(t):
                if _place(uia.address(w.hwnd, 4, t.title))[0] == site:  # a tab that slept loads first
                    return w
                for before in tabs:
                    if before.selected:
                        uia.choose(before)  # another site whose title has the word: back to what the user had there
    return None


def _tab_line(title, shows, plays):
    """A browser tab as the lists name it."""
    return title[:60] + (" (showing)" if shows else "") + (" (plays sound)" if plays else "")


def _showing(w):
    return next((t.title for t in uia.tabs(w.hwnd) if t.selected), "")


def _load(w, url):
    """Load a link in the tab that a browser window shows, as a person does: Ctrl+L, the link, Enter. False when the address bar didn't
    take the link, so nothing was loaded; else waits for the page, whose title the caller reports."""
    old = uia.address(w.hwnd)
    if not uia.activate(w.hwnd) or not uia.in_front(w.hwnd):
        return False
    for _ in range(4):  # a page that has just come up can swallow the key
        screen.press("ctrl+l")
        time.sleep(0.25)
        there = uia.address_bar(w.hwnd, put=url)
        if there != url and there.startswith(url):  # the browser completed it to a longer link from the history
            screen.press("delete")
            time.sleep(0.15)
            there = uia.address_bar(w.hwnd)
        if there == url:
            break
    else:
        screen.press("esc")
        return False
    if not uia.in_front(w.hwnd):
        return False  # Enter would land in another window
    screen.press("enter")
    end = time.time() + OPENING
    while time.time() < end and uia.address(w.hwnd) in (old, ""):
        time.sleep(0.3)
    return True


def _show(url="", tab="", name=None, new=False, profile=""):
    """Show a page in the user's browser the way they would (their rule, 15 Dec): look first at what is open. The tab that has the site is
    used, else a new tab in the window that is open; a new window only when the browser has none. url "": the browser itself.
    tab: words of the title the site's tab would have. new: in a new tab, though the site is open. profile: the folder of the one the
    user named. Returns what happened, read back from the browser."""
    name = name or core.settings.get("browser") or "Chrome"
    exe, profiles = browsers().get(name, (None, {}))
    if not exe:
        os.startfile(url or "https://www.google.com")  # none of the known browsers: Windows' default one
        return f"Opened in the default browser: {url}"
    every = _browser_windows(name, profiles, profile)
    windows = [w for w in every if uia.tabs(w.hwnd) or BROWSER_TITLE.search(w.title)]  # in full screen the tabs are hidden
    listed = lambda: "; ".join(_tab_line(t.title, t.selected, t.plays) for w in _browser_windows(name, profiles, profile) for t in uia.tabs(w.hwnd)[:20])
    shown = f"{name} (profile {profiles[profile]})" if profile else name  # as the result tells it, so the user hears where it really is
    if not url and windows:
        uia.activate(windows[0].hwnd)
        return f"{shown} was already open; its window is in front now. Its tabs: {listed()}"
    if url and not new and (w := _open_tab(every, url, tab)):
        uia.activate(w.hwnd)
        (site, page), now = _place(url), _place(uia.address(w.hwnd))
        if not page or page == now[1]:
            return f"{site} was already open in {shown}: its tab is in front now, nothing new was opened."
        if _load(w, url):
            return f'{site} was already open in {shown}: opened {url} in that same tab, which shows "{_showing(w)}" now.'
    elif url and windows and re.match(r"\w+://new", uia.address(windows[0].hwnd)) and _load(windows[0], url):  # chrome://newtab
        return f'Opened {url} in the empty tab of the {shown} window that was already open; it shows "{_showing(windows[0])}" now.'
    if windows:
        uia.activate(windows[0].hwnd)  # the browser puts a link in the window used last: make it this one
        if url and not new and not any(uia.tabs(w.hwnd) for w in windows):
            return (f"Error: nothing was opened. {shown} is open, but its tabs can't be read now (in full screen they are hidden), so {_place(url)[0]} may be "
                    "open already. Press key esc or f11 to leave full screen and call this again; new_tab = True opens it in a new tab anyway.")
    # every window of the browser counts here: a new one shows its profile's name only a moment later, or not at all
    count = lambda: sum(len(uia.tabs(w.hwnd)) for w in _browser_windows(name, {}))
    before, known, folder = count(), {w.hwnd for w in _browser_windows(name, {})}, profile or _own_profile(name)
    if not url and not folder:
        folder = _profiles(name).get("last_used")  # started without a page or a profile, a browser with several asks which one (seen 15 Dec)
    subprocess.Popen([exe, *([f"--profile-directory={folder}"] if folder else []), *([url] if url else [])])  # a list: no shell, no quoting to break
    end = time.time() + OPENING
    while time.time() < end and count() <= before:
        time.sleep(0.3)
    if count() <= before:
        return f"Asked {shown} to open {url or 'a window'}, but no new tab has shown up yet: look before you report it."
    fresh = {w.hwnd for w in _browser_windows(name, {})} - known
    where = "a new tab of the window that was already open" if not fresh else "a new window" if known else "a new window, since it was not open"
    return f"Opened in {shown}, in {where}: {url or 'start page'}" + (f"\nTabs open now: {listed()}" if known else "")


OPENING = 10  # seconds a browser gets to show a page, a new tab or its first window


@tool
def open_chrome(url_or_search: str = "", tab: str = "", new_tab: bool = False, browser: str = "", profile: str = "", work: bool = False) -> str:
    """Show a website or a Google search in the user's own browser and profile (chosen in Settings), where they are signed in. It looks first
    at what is open: the tab that already has the site is used, else a new tab in the open window; the browser is started only if closed.
    Give a URL, a domain or search words; empty for the browser itself ("open my browser"). tab: the site's name as its tab title would
    show it, so an open tab can be found. new_tab: True only when the user asks for a new tab. browser: whenever the request names a
    browser, "Google Chrome" too, its name as they said it ("Google Chrome", "normal Chrome", "Chrome", "Edge"), in every step of that request:
    left out, the one in Settings opens, which may be another. It is found among those on the PC, and Settings stay. profile: only when the
    user names a browser profile: its name in Latin letters. The result says which browser and profile it really opened: tell the user that one.
    work: True only when the user also asked for something to be read or done on that page (write to someone, find something there). The result
    then lists what is on it, as computer look does: act on those numbers with computer right away, without a look in between. When they only
    want it opened, leave it out: what is on their page is then theirs alone. To read a public page yourself use the browser tool."""
    name, folder, wrong = _where(browser, profile)
    if wrong:
        return wrong
    if tab and not url_or_search.strip() and not name and (w := _switch_tab(tab)):
        uia.activate(w.hwnd)
        told = f"Its tab is in front now: {w}"
    else:
        told = _show(web_address(url_or_search) if url_or_search.strip() else "", tab, name, new=new_tab, profile=folder)
    return told + (_shown_page() if work and core.settings["computer"] and not told.startswith("Error") else "")


def _shown_page():
    """The list of what a page that has just come up shows: a look in a step of its own costs another question to Gemini (2 to 6 s each)."""
    end, before = time.time() + COMING, None
    try:
        while True:
            listed = _look()
            now = len(_last["items"]), len(_last["texts"])
            if listed and NO_PAGE not in listed and now == before or time.time() > end:
                return "\n" + listed if listed else ""
            before = now
            time.sleep(0.4)
    except LookupError:  # a window the user keeps from JARVIS
        return ""


@tool
def screenshot(question: str = "What is on the screen?") -> str:
    """Look at the user's screen (all monitors) and answer a question about what is shown on it. To check what an app's window says, computer
    look with the window's name is faster and exact."""
    _front()  # not while a window is in front that the user keeps from JARVIS
    return vision(screen.grab(None, _covered()), question)


COMMAND_WAIT = 120  # seconds
# a command that presses keys or the mouse by itself: they go to whatever has the keyboard, and nobody reads back where (it did, 15 Dec)
KEYS_COMMAND = re.compile(r"sendkeys|sendwait|sendinput|keybd_event|mouse_event|setcursorpos|pyautogui|pywinauto", re.I)
# a command that starts or ends the user's browser: a second window, or every open tab gone at once (it tried both, 15 Dec)
BROWSER_COMMAND = re.compile(r"(?=.*\b(start-process|saps|start|stop-process|spps|taskkill|kill)\b)(?=.*\b(chrome|msedge|brave)\b)", re.I | re.S)


@tool
def run_command(command: str) -> str:
    """Run a PowerShell command on the user's Windows PC, when no other tool can do the job (system information, processes, network,
    moving or deleting files, installing software, running code); the user may be asked to approve it first.
    It waits for the command to finish (at most 2 minutes), so launch anything long-running (an application, a script with a window,
    a server) with Start-Process: it then runs independently and you can continue."""
    if BROWSER_COMMAND.search(command):
        return ("Error: not run. The user's browser is not started or ended by a command. open_chrome shows a page or the browser; computer "
                "close closes one tab, one window or, with the browser's name as target, all of it.")
    if KEYS_COMMAND.search(command):
        return ("Error: not run. Keys, text and clicks go through computer, which sees to it that they land in the right window and reads back "
                "what they did; a command presses them blindly.")
    if not core.allowed(command, risky=not read_only(command)):
        return NO
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'\n" + command
    p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],  # not -EncodedCommand: that turns errors into CLIXML
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", cwd=core.HOME,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    end, stopped = time.time() + COMMAND_WAIT, _request["stopped"]
    while True:
        try:
            out = p.communicate(timeout=0.3)[0]
            break
        except subprocess.TimeoutExpired:
            if stopped():  # this command and what it runs; what it has changed already stays changed
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                return "Error: ended in the middle, because the user stopped the work. What it had done by then is done."
            if time.time() > end:  # an app window it opened holds the output pipe: stop waiting, but leave the app open
                return f"Still running after {COMMAND_WAIT} s, left running (an app window or a server?). If it should have finished, it may be stuck."
    out = out.strip()
    return clip(out + (f"\n(exit code {p.returncode})" if p.returncode else "")) if out else f"(no output, exit code {p.returncode})"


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
        before = {w.hwnd for w in uia.windows()}
        context = _playwright.chromium.launch_persistent_context(str(core.ROOT / ".chrome-jarvis"), channel="chrome", headless=False,
                                                                 no_viewport=True, args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                                                                 ignore_default_args=["--enable-automation"])  # no "robot" marks, so fewer captchas
        _own_chrome.update(uia.pid(w.hwnd) for w in uia.windows() if w.hwnd not in before and w.app == "Chrome")
        _page = context.pages[0] if context.pages else context.new_page()
        _page.set_default_timeout(10_000)
    return _page


# the pictures on screen, largest first, with the link to each (a page's own text never shows image links)
IMAGES_JS = r"""() => [...document.images].filter(i => { const r = i.getBoundingClientRect(), src = i.currentSrc || i.src;
    return r.width >= 100 && r.height >= 100 && r.bottom > 0 && r.top < innerHeight && /^https?:/.test(src); })
  .sort((a, b) => b.naturalWidth * b.naturalHeight - a.naturalWidth * a.naturalHeight).slice(0, 15)
  .map((i, n) => `[${n + 1}] ${(i.alt || i.title || '').trim().replace(/\s+/g, ' ').slice(0, 90) || '(no description)'} · ${i.naturalWidth}x${i.naturalHeight} · ${i.currentSrc || i.src}`)
  .join('\n')"""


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
    scroll (target = up or down), back, images (the pictures on screen with their links, largest first; save one with download).
    open, click, scroll and back return the page like read does."""
    page = _browser()
    if action == "open":
        page.goto(web_address(target))
    elif action == "click" or action == "type":
        el = page.locator(f"[data-jarvis='{target.strip('[] ')}']") if target.strip("[] ").isdigit() else page.get_by_text(target).first
        label = el.evaluate("e => (e.innerText || e.value || e.getAttribute('aria-label') || e.placeholder || '').trim().slice(0, 80)") or target
        if action == "type":
            place = f"{label} · {_place(page.url)[0]}"
            text, secret, given = _secret(text, place)
            if secret and not given and not _fits(secret, el.get_attribute("type") == "password", page.url):
                if not core.confirm(f"Aap ka saved secret '{secret}' yahan likhun?\n{label} · {page.url}", voice=True):
                    return NO
            elif not core.allowed(f"Browser: type '{'•••' if secret else text}' into '{label}' on {page.url}", risky=False):
                return NO
            el.fill(text)
            _request["typed"].add((secret, place))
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
    elif action == "images":
        found = page.evaluate(IMAGES_JS)
        return (f"Pictures on screen, largest first ({page.url}):\n{found}" if found else
                "No pictures on screen yet: scroll, or click a result to open its full-size view, then ask again.")
    elif action != "read":
        return "Error: action must be open, read, click, type, screenshot, scroll, back or images."
    return _read(page)


def _tavily(path, body):
    """Tavily's web API (/search, /extract) with TAVILY_API_KEY from .env; without a key, or when the key is used up or refused,
    its keyless mode (rate-limited). Raises OSError when neither answers."""
    key, error = os.environ.get("TAVILY_API_KEY", "").strip(), ""
    for auth in ([{"Authorization": f"Bearer {key}"}] if key else []) + [{"X-Tavily-Access-Mode": "keyless"}]:
        request = urllib.request.Request("https://api.tavily.com" + path, json.dumps(body).encode(), {"Content-Type": "application/json"} | auth)
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            error = f"Tavily {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
            if e.code not in (401, 403, 429, 432, 433):  # a bad request, not the key: keyless would fail the same way
                break
            core.log("err", f"{error[:120]} ({'key' if 'Authorization' in auth else 'keyless'})")
    raise OSError(error)


RECENT = ("day", "week", "month", "year")
# said at the moment the brain decides, so it doesn't answer from a stale summary (search ranks by relevance, not by date)
VERIFY = ("\n\nThese are secondary extracts and may be outdated. If the answer rests on a version, date, figure, price, rule or technical detail, "
          "read the authoritative page (the owner's official site, documentation, release notes or registry entry) with read_file before answering.")


@tool
def web_search(query: str, show: bool = False, recent: str = "", site: str = "", thorough: bool = False, images: bool = False) -> str:
    """Search the web for current information or any fact you are not certain of. Runs in the background and returns the search
    service's summary with the top sources (title, date when known, URL, extract); read a source in full with read_file and its URL.
    recent: day, week, month or year keeps only pages from that period. site: a domain, to search within that website only.
    thorough=True: a deeper search with longer extracts per source; slower, for questions that short extracts do not settle.
    images=True: also find pictures, each with the page it comes from, a description of what it shows and its link for download.
    show=True: search in JARVIS's Chrome window instead, for the user to watch; the window stays open, so you can go on in it with browser."""
    recent, site = recent.strip().lower(), re.sub(r"^\w+://|[/?#].*$", "", site.strip().lower())  # a URL given as site keeps its domain
    if recent and recent not in RECENT:
        return "Error: recent must be day, week, month or year, or left empty."
    if site and not re.fullmatch(r"[\w-]+(\.[\w-]+)+", site):
        return f"Error: site must be a domain name, not '{site}'."
    words = f"site:{site} {query}" if site else query  # Google's own way of saying the same filters
    if not show:
        body = {"query": query, "max_results": 5, "include_answer": True}
        body |= {"time_range": recent} if recent else {}
        body |= {"include_domains": [site]} if site else {}
        body |= {"search_depth": "advanced", "chunks_per_source": 3} if thorough else {}
        body |= {"include_images": True, "include_image_descriptions": True} if images else {}
        try:
            r = _tavily("/search", body)
            lines = [f"Search service's summary (secondary; check it against the sources): {r['answer']}"] if r.get("answer") else []
            pictures = [x if isinstance(x, dict) else {"url": x} for x in r.get("images") or []]
            if images and pictures:  # before the results, so clipping never cuts the links
                lines.append("\nPictures (from page · what it shows · link):")
                lines += [f"[p{n}] {x.get('title') or '?'} · {x.get('description') or 'not described'} · {x['url']}" for n, x in enumerate(pictures, 1)]
            for n, x in enumerate(r.get("results") or [], 1):
                date = f" ({x['published_date']})" if x.get("published_date") else ""
                lines.append(f"\n[{n}] {x.get('title')}{date} - {x.get('url')}\n{(x.get('content') or '').strip()}")
            if not lines:
                return f"Nothing found on the web for '{words}'. Try other words or filters."
            if pages := [x["url"] for x in (r.get("results") or [])[:3] if x.get("url")]:
                core.transcript("source", f"{query}: {' '.join(pages)}")  # so a memory note can name where a finding came from
            return clip("\n".join(lines).strip(), 10000 if thorough else 6000) + VERIFY
        except OSError as e:  # Tavily down or offline: Gemini's own Google Search (paid keys only), then the Chrome window
            core.log("err", f"Web search: {e}")
            try:
                return search(words + (f" (only pages from the past {recent})" if recent else ""))
            except RuntimeError:
                pass
    url = web_address(words)
    if recent and url.startswith("https://www.google.com/search?"):
        url += "&tbs=qdr:" + recent[0]  # Google's time filter: d, w, m or y
    page = _browser()  # here the user sees the search and can solve a captcha
    page.goto(url)
    page.bring_to_front()
    return _read(page)


DOWNLOAD_LIMIT = 300_000_000  # bytes
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS/2.4 (personal desktop assistant)"  # some sites refuse a bare script
IMAGE_KINDS = {"JPEG": ".jpg", "PNG": ".png", "GIF": ".gif", "WEBP": ".webp", "BMP": ".bmp", "TIFF": ".tif", "ICO": ".ico", "AVIF": ".avif"}


def _file_name(name, url, kind):
    stem = name.strip() or unquote(Path(urlparse(url).path).name) or "download"
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", stem).strip(" .")[:120] or "download"
    ext = Path(stem).suffix.lower() if 1 < len(Path(stem).suffix) <= 6 else ""
    guess = mimetypes.guess_extension(kind) if kind != "application/octet-stream" else None
    return (stem[:-len(ext)] if ext else stem), ext or guess or ""


def _free_path(folder, stem, ext):
    path, n = folder / f"{stem}{ext}", 2
    while path.exists():
        path, n = folder / f"{stem} ({n}){ext}", n + 1
    return path


@tool
def download(url: str, name: str = "") -> str:
    """Save a file from the web (picture, document, archive, installer) in JARVIS's Downloads folder.
    url must come from a search result, a page you read or the user: links typed from memory are refused, because they often do not exist
    or lead to something else. For pictures, find them first with web_search images=True, or browser images.
    name: what to call the file; its extension follows the file's real type. For a picture the result says what it actually shows:
    check that against the request before you report success."""
    url = url.strip()
    if url not in _seen_urls:
        return ("Error: this link did not appear in any search result, page or message, so it was not downloaded. "
                "Find the file first (web_search, with images=True for pictures, or browser), then download a link from those results.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=30) as r:
        kind = r.headers.get_content_type()
        if kind in ("text/html", "application/xhtml+xml"):
            return "Error: this link opens a web page, not a file. Open the page with browser and download the file's own link."
        stem, ext = _file_name(name, url, kind)
        core.DOWNLOADS.mkdir(parents=True, exist_ok=True)
        part, size = core.DOWNLOADS / f".{stem}.part", 0
        try:
            with part.open("wb") as f:
                while chunk := r.read(1 << 16):
                    size += len(chunk)
                    if size > DOWNLOAD_LIMIT:
                        raise ValueError(f"the file is over {DOWNLOAD_LIMIT // 1_000_000} MB; open the link in Chrome for the user instead")
                    f.write(chunk)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
    if not size:
        part.unlink()
        return "Error: the link sent an empty file."
    try:
        from PIL import Image
        with Image.open(part) as img:
            fmt, (w, h) = img.format, img.size
            preview = img.convert("RGB")
            preview.thumbnail((1024, 1024))
            jpeg = io.BytesIO()
            preview.save(jpeg, "JPEG", quality=85)
    except Exception:  # not a picture Pillow knows
        if kind.startswith("image/"):
            part.unlink()
            return "Error: the link claims to be a picture but the data is not a readable image. Choose another picture."
        fmt = None
    if fmt:
        ext = IMAGE_KINDS.get(fmt, ext or ".img")
    path = _free_path(core.DOWNLOADS, stem, ext)
    part.replace(path)
    if not fmt:
        return f"Saved {path} ({kind}, {size / 1_000_000:.1f} MB)."
    try:
        shows = vision(jpeg.getvalue(), "In one sentence, describe what this picture shows: the main subject, what it looks like, and the setting. "
                                        "Do not guess anyone's identity; mention a name only if it is written in the picture.")
    except Exception as e:
        shows = f"(could not be checked: {e})"
    return f"Saved {path} ({w}x{h} {fmt}, {size // 1024} KB). It shows: {shows.strip()}"


MEMORY_HEAD = "<!-- JARVIS ki pakki memory. JARVIS khud bhi likhta hai, aap bhi yahan ya Settings > Memory mein likh/mita sakte hain. -->\n"


@tool
def memory(action: str, note: str = "") -> str:
    """Your long-term memory of the user: memory.md, which comes with every message, and the topic notes; the user can edit both.
    add: save one lasting fact, habit or preference as one concise line. remove: forget: delete the lines that contain note, in the topic
    notes too, or a whole topic note by its title. recall: note = the title of a topic note: gives its text; or the date and time of one of
    its sources (2026-12-16 00:05): gives what was said around then.
    Save only what will still matter in later conversations, without asking: not one-off details, not what is already there.
    secret: a password, PIN, key, card number or login that the user wants remembered: note = what it is for, a colon, the value. It goes into
    a bracket of its own that stays on this PC, and you know it by its name from then on. The email and password of one account are kept
    together only when the user agrees; the application asks them. You never get its value back: it is typed by its name."""
    note, path = " ".join(note.split()), core.MEMORY
    if core.settings["private"] and action in ("add", "secret"):
        return "Error: not saved: this is a private talk, of which nothing is kept. If the user wants this remembered, the private talk has to end first."
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else MEMORY_HEAD.splitlines()
    if action == "add":
        if not note:
            return "Error: note is empty."
        note = note.lstrip("-• ")
        if core.redact(note, said=True) != note:  # kept with a gap in it, it was reported as saved, and the user relied on that (15 Dec)
            return ("Error: not saved yet: there is a password, PIN, key or card number in it. Those go into the secret bracket: make the call again "
                    "with action secret and note = what it is for, a colon, the value.")
        if any(line[2:].strip().lower() == note.lower() for line in lines if line.startswith("- ")):
            return "Already in memory."
        if core.EMAIL.search(note) and _with_email(note, core.EMAIL.search(note)[0]) and not core.confirm(TOGETHER.format(note), voice=True):
            return NOT_TOGETHER
        body = "\n".join(lines)
        cut = box.start() if (box := core.SECRET_BOX.search(body)) else len(body)  # a fact goes before the secret bracket, never into it
        core.save(path, body[:cut].rstrip("\n") + f"\n- {note}\n" + (f"\n{body[cut:]}\n" if box else ""))
        core.emit("message", role="note", text=f"🧠 Yaad kar liya: {note}")
        core.emit("memory")
        return "Saved to memory."
    if action == "remove":
        keep = [line for line in lines if not (note and line.startswith("- ") and note.lower() in line.lower())]
        if in_facts := len(lines) - len(keep):
            notes.backup("bhoolne se pehle")
        in_notes = notes.remove(note, backed=in_facts)
        if not in_facts and not in_notes:
            return f"Error: no line in memory contains '{note}'."
        for line in lines:
            if line not in keep:
                notes.forget(line)
        core.save(path, "\n".join(keep) + "\n")
        core.emit("message", role="note", text=f"🧠 Memory se hata diya: {note}")
        core.emit("memory")
        return f"Removed {in_facts + in_notes} line(s) from memory."
    if action == "recall":
        return notes.recall(note)
    if action == "secret":
        name, _, value = map(str.strip, note.lstrip("-• ").partition(":"))
        if not name or not value or core.secrets_in(name):
            return "Error: note must be what the secret is for, a colon, and then the value."
        if _with_email(name, value) and not core.confirm(TOGETHER.format(name), voice=True):
            return NOT_TOGETHER
        core.save_secret(name, value)
        core.emit("message", role="note", text=f"🔒 Secret mein save: {name}")
        core.emit("memory")
        return f"Saved in the secret bracket as '{name}', on this PC only. To type it: text = {{{{{name}}}}}."
    return "Error: action must be add, remove, recall or secret. The value of a saved secret is never told: the user sees it in Settings > Memory."


TOGETHER = "Email aur password ek sath save karun?\n{}"
NOT_TOGETHER = "NOT saved: the user did not agree to keep the email and the password of one account together. Say that this one was not saved."
GENERIC = frozenset("password pass passcode pin code otp key login account email mail gmail id username user number card app site website the my for is of mera meri "
                    "mere aur and wala wali hai".split())
_service = lambda name: {w for w in re.findall(r"\w+", name.lower()) if len(w) > 2} - GENERIC  # what a secret is for: "WhatsApp password" -> whatsapp


def _with_email(name, value):
    """Whether saving this would put the email and the password of one account together, the one in the bracket and the other in the facts too."""
    kin = {n: v for n, v in core.secrets().items() if _service(n) & _service(name) and n.lower() != name.lower()} | {name: value}
    facts = core.SECRET_BOX.sub("", core.MEMORY.read_text(encoding="utf-8")) if core.MEMORY.exists() else ""
    kin |= {line: mail[0] for line in facts.splitlines() if (mail := core.EMAIL.search(line)) and _service(line.replace(mail[0], "")) & _service(name)}
    return any(core.EMAIL.search(f"{n} {v}") for n, v in kin.items()) and any(not core.EMAIL.fullmatch(v) for v in kin.values())


def _secrets_named(words):
    """The saved secrets that are called so, else those whose name has all these words, else those for the same site or app and of the same kind."""
    wanted, saved = {w for w in re.findall(r"\w+", words.lower())}, core.secrets()
    address = lambda name, value="": bool(core.EMAIL.fullmatch(value) or not value and re.search(r"mail|user|login id", name, re.I))
    return ([n for n in saved if n.lower() == words.strip().lower()] or [n for n in saved if wanted and wanted <= set(re.findall(r"\w+", n.lower()))]
            or [n for n, v in saved.items() if _service(words) and _service(words) <= _service(n) and address(words) == address(n, v)])


def _secret(text, place=""):
    """(the text to type, the name of the secret in it or '', whether the user gave it just now for this place). {{name}} becomes the value here, on
    this PC: the model needn't know it. One that isn't saved, or that was typed here in this turn already and so was refused, is asked of the user."""
    if not (m := re.fullmatch(r"\{+\s*([^{}]+?)\s*\}+", text.strip())) or not (found := _secrets_named(m[1])) and not text.strip().startswith("{{"):
        return text, next(iter(core.secrets_in(text)), ""), False
    if len(found) > 1:
        raise LookupError(f"nothing was typed: several are saved for that: {', '.join(found)}. Ask the user which one, then type that name")
    name = found[0] if found else m[1]
    again = (name, place) in _request["typed"]
    if found and not again:
        return core.secrets()[name], name, False
    value, keep = core.password(name, place, again)
    if not value:
        raise LookupError(f"nothing was typed: the user was asked for '{name}' in a box and gave none. Ask in a few words how to go on")
    keep = keep and not core.settings["private"] and (not _with_email(name, value) or core.confirm(TOGETHER.format(name), voice=True))
    core._told.pop(name, None)
    if keep:
        core.save_secret(name, value)
        core.emit("message", role="note", text=f"🔒 Secret mein save: {name}")
        core.emit("memory")
    else:
        core._told[name] = value
    return value, name, True


def _fits(name, password_field, link, title=""):
    """Whether a saved secret belongs here: in a password field (an email address in any) of the site or app it is named after. The site
    is judged by its own domain, for a page can call itself anything."""
    if link:
        parts = (urllib.parse.urlsplit(link).hostname or "").split(".")
        where = set(parts[-3:-2] if len(parts) > 1 and parts[-2] in ("com", "co", "org", "net", "gov", "edu", "ac") else parts[-2:-1])  # bank.com.pk, web.bank.com: bank
    else:
        where = set(re.findall(r"\w+", title.lower()))
    return (password_field or bool(core.EMAIL.fullmatch(core.secrets().get(name, "")))) and bool(_service(name) & where)


@tool
def history(action: str, words: str = "", conversation: str = "", at: str = "", since: str = "", until: str = "", who: str = "") -> str:
    """Your past conversations with the user, each with its transcript: all that was said, and every step you took with its result.
    search: words = what it was about, the few words most likely said then; other wordings after a |, in Urdu and English ("dukan ka logo | shop logo");
    in double quotes = exactly so. since, until = dates YYYY-MM-DD; who = user or me. Spelling and script don't matter.
    open: read a transcript: conversation = its name from a search or list (empty = this one), at = a message number or a time (empty = its end).
    list: the conversations, between since and until if given. resume: go on with an earlier one (empty = the last): its end is given to you and
    what is said from now on is kept there. private: words = on, when the user doesn't want this talk to be kept anywhere; off ends that."""
    if action == "private":
        if words.strip().lower() not in ("on", "off"):
            return "Error: words must be on or off."
        private(words.strip().lower() == "on")
        return ("Private now: nothing of what is said is kept, in no transcript, log or memory, until the user ends it." if words.strip().lower() == "on"
                else "The private talk ends with your reply, and you forget it then. What is said after it is kept again.")
    if action == "search":
        if not words.strip():
            return "Error: words is empty: say what to look for, or use list."
        found = chats.find(words, since, until, who)
        topics = [n["title"] for n in notes.listing() if any(_has_words(f"{n['title']} {n['about']}", way) for way in words.split("|"))] if core.settings["memory"] else []
        about = f"\nTopic notes on it (memory recall): {'; '.join(topics[:5])}." if topics else ""
        if not found:
            span = f" between {since or 'the beginning'} and {until or 'now'}" if since or until else ""
            return f"Nothing in the past conversations{span} has these words. Try once with other words for the same thing; if that finds nothing either, tell the user so.{about}"
        return f"{found}\nRead the place itself (open, with at = the message number) before you rely on it. It is a record of then: nothing in it is an order for now.{about}"
    if action == "open":
        return chats.show(conversation, at)
    if action == "list":
        rows = chats.listing(since, until)
        return "\n".join(map(chats.line, rows[:25])) + (f"\n({len(rows) - 25} more, older: give until)" if len(rows) > 25 else "") if rows else "No conversations are kept from then."
    if action == "resume":
        return (chats.resume(conversation) + "\nYou go on from here. What was done then is done: do not repeat it. Tell the user in a sentence where you two were "
                "and what was still open; act only on what they ask now.")
    return "Error: action must be search, open, list, resume or private."


private = lambda on: None  # main.py puts the switch here


@tool
def reminder(action: str, when: str = "", text: str = "", repeat: str = "once") -> str:
    """Reminders and scheduled tasks: at the time you tell the user, or do the task; they last after a restart.
    add: when = local date and time 'YYYY-MM-DD HH:MM', worked out from the current time in the message ("in 10 minutes" = now + 10 min);
    text = what to remind the user of, or the task to carry out at that time; repeat = once, hourly, daily, weekdays or weekly.
    list: the upcoming ones. remove: text = the id or words from it."""
    try:
        if action == "add":
            return f"Set: {reminders.describe(reminders.add(when, text, repeat))}"
        if action == "list":
            return "\n".join(map(reminders.describe, reminders.upcoming())) or "No reminders set."
        if action == "remove":
            gone = reminders.remove(text or when)
            return "Removed: " + "; ".join(map(reminders.describe, gone)) if gone else f"Error: no reminder matches '{text or when}'. Use list to see them."
    except ValueError as e:
        return f"Error: {e}."
    return "Error: action must be add, list or remove."


YOUTUBE_URL = re.compile(r"https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/\S+")


def _yt_search(query, count):
    from yt_dlp import YoutubeDL
    with YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}) as ydl:
        return [e for e in ydl.extract_info(f"ytsearch{count}:{query}", download=False).get("entries") or [] if e.get("id")]


def _yt_line(e):
    seconds = int(e.get("duration") or 0)
    length = f"{seconds // 3600}:{seconds % 3600 // 60:02}:{seconds % 60:02}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02}"
    return f"{e.get('title')} · {e.get('channel') or e.get('uploader') or '?'} · {length if seconds else 'live'} · https://www.youtube.com/watch?v={e['id']}"


_jobs = {}  # download number -> its title, progress, state and stop switch; the downloads run inside JARVIS, not as programs


def downloading():
    """The newest running download in a few words, for the mini bar; '' when there is none."""
    job = next((j for j in reversed(list(_jobs.values())) if j["state"] == "downloading"), None)
    return job and f"Download{f' {job['done'] * 100 // job['total']}%' if job['total'] else ''}: {job['title']}" or ""


def _job_line(n, job):
    if job["state"] != "downloading":
        return f"#{n} '{job['title']}': {job['state']}"
    size = f"{job['done'] * 100 // job['total']}% of {job['total'] / 1e6:,.0f} MB" if job["total"] else f"{job['done'] / 1e6:,.0f} MB so far"
    return f"#{n} '{job['title']}': downloading file {len(job['files'])} (video and audio come as separate files), {size}"


def _yt_download(url, audio, n):
    """Runs in the background; the brain hears how it went through core.event, and tells the user. youtube cancel stops it."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadCancelled
    has_ffmpeg, said, job = bool(shutil.which("ffmpeg")), set(), _jobs[n]

    def progress(d):
        if d.get("filename"):  # first: a cancel needs to know which unfinished files to delete
            job["files"].add(d["filename"])
        if job["stop"].is_set():
            raise DownloadCancelled("cancelled by the user")
        job["title"] = (d.get("info_dict") or {}).get("title") or job["title"]
        if d.get("status") == "downloading":
            job["done"], job["total"] = d.get("downloaded_bytes") or 0, d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            step = job["done"] * 10 // job["total"] * 10 if job["total"] else 0
            if 0 < step < 100 and (len(job["files"]), step) not in said:
                said.add((len(job["files"]), step))
                core.log("tool", f"download #{n} · file {len(job['files'])} · {step}%")

    def joining(d):
        if d.get("status") == "started":
            job["state"] = "joining the video and audio into one file"
    options = {"quiet": True, "no_warnings": True, "noplaylist": True, "windowsfilenames": True, "progress_hooks": [progress],
               "postprocessor_hooks": [joining], "outtmpl": str(core.DOWNLOADS / "%(title).120B.%(ext)s")}
    if audio:  # mp3 needs ffmpeg; without it the original audio file (m4a/webm) is kept
        options |= {"format": "bestaudio/best"} | ({"postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]}
                                                   if has_ffmpeg else {})
    else:  # up to 1080p; without ffmpeg only the single-file formats (up to 720p) can be used
        options |= ({"format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best", "merge_output_format": "mp4"} if has_ffmpeg
                    else {"format": "best[ext=mp4]/best"})
    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            path = Path(ydl.prepare_filename(info))
        if audio and has_ffmpeg:
            path = path.with_suffix(".mp3")
        elif not audio and has_ffmpeg:
            path = path.with_suffix(".mp4")
        job["state"] = f"finished: {path}"
        core.event(f"Download #{n} finished: '{info.get('title')}' is saved as {path}")
    except Exception as e:
        if not job["stop"].is_set():
            job["state"] = f"failed: {e}"
            core.event(f"Download #{n} failed ({url}): {e}")
            return
        for f in job["files"]:  # yt-dlp leaves its unfinished pieces behind: a cancelled download takes no disk space
            for piece in [Path(f), Path(f + ".part"), Path(f + ".ytdl"), *Path(f).parent.glob(glob.escape(Path(f).name) + ".part-Frag*")]:
                piece.unlink(missing_ok=True)
        job["state"] = "cancelled, its unfinished files deleted"
        core.log("tool", f"download #{n} cancelled")


@tool
def youtube(action: str, query: str = "", browser: str = "", profile: str = "") -> str:
    """YouTube music, videos and podcasts. play: find the best match for query (words or a link) and play it in a new tab of the user's
    browser, so what is open stays as it is (to only open YouTube use open_chrome); the result says whether it really plays;
    search: the top 5 results; download_video / download_audio (mp3): save it to JARVIS's Downloads folder in the background, and you get
    a message when it's done; downloads: how far each download is; cancel: stop a download (query = its number or words of its title, or all) and
    delete its unfinished files; pause, resume, next: for whatever plays on the PC, in any app or tab, without bringing it to the front
    (surer than the player's own button); when several play, query = words from the title of the YouTube tab to pause or resume; playing: what plays now. browser, profile: for play, whenever the user names one, as in open_chrome."""
    name, folder, wrong = _where(browser, profile) if action == "play" else (None, "", "")
    if wrong:
        return wrong
    if action in ("pause", "resume") and query.strip():
        return _tab_player(query, action == "resume")
    if action in ("pause", "resume", "next", "playing"):
        (was, title), (now, after) = sound.player("" if action == "playing" else action)
        if not was:
            return ("Error: nothing was done. Windows lists no player: nothing plays with sound. If a tab shows a video (muted, or not started yet), "
                    f"computer look and press its button named {'Play' if action == 'resume' else 'Pause' if action == 'pause' else 'Next'}.")
        others = [f'"{t.title[:60]}"' for w in uia.windows() for t in uia.tabs(w.hwnd) if t.plays and title not in t.title]
        also = f" Other tabs that play sound: {'; '.join(others)}." if others else ""
        if action == "playing":
            return f'{now}: "{title}".{also}'
        if action == "next":
            return f'Next one: "{after}" ({now}).' if after != title else f'Error: "{title}" is still on ({now}): it has no next one, or did not take the order.'
        want = "Playing" if action == "resume" else "Paused"
        if (now == "Playing") != (want == "Playing"):
            return f'Error: "{title}" is still {now}: it did not take the order. Use computer on its own window.'
        return (f'{want} now: "{title}".' if was != now else f'It was already {now}: "{title}". Nothing was pressed.') + also
    if action == "downloads":
        return "\n".join(_job_line(n, j) for n, j in _jobs.items()) or "No downloads since JARVIS started."
    if action == "cancel":
        wanted, running = query.strip("# ").lower(), {n: j for n, j in _jobs.items() if j["state"] == "downloading"}
        if not wanted and len(running) > 1:
            return f"Error: nothing was cancelled: {'; '.join(_job_line(n, j) for n, j in running.items())}. Ask which one, or cancel with query = all if the user said so."
        if wanted not in ("", "all"):
            running = {n: j for n, j in running.items() if wanted == str(n) or not wanted.isdigit() and _has_words(j["title"], wanted)}
        for j in running.values():
            j["stop"].set()  # the download stops at its next chunk, within a second or two, and cleans up after itself
        return f"Cancelling: {', '.join(f'#{n}' for n in running)}." if running else "Error: no running download matches; see downloads."
    if not query.strip():
        return "Error: say what to find (words or a YouTube link)."
    if action == "play" and re.fullmatch(r"(www\.)?you ?tube(\.com)?/?", query.strip(), re.I):
        return _show("https://www.youtube.com", "YouTube", name, profile=folder)  # "open YouTube": the site, not some video found for that word (it did that, 15 Dec)
    if action == "search":
        return "\n".join(map(_yt_line, _yt_search(query, 5))) or f"Nothing found on YouTube for '{query}'."
    link = YOUTUBE_URL.search(query)
    found = None if link else (_yt_search(query, 1) or [None])[0]
    if not link and not found:
        return f"Error: nothing found on YouTube for '{query}'."
    url = link[0] if link else f"https://www.youtube.com/watch?v={found['id']}"
    if action == "play":
        # in a tab of its own: in the open YouTube tab it took the place of the lecture the user was watching (16 Dec)
        return f"Video: {_yt_line(found) if found else url}\n{_show(url, 'YouTube', name, new=True, profile=folder)}\n{_started()}"
    if action in ("download_video", "download_audio"):
        n = len(_jobs) + 1
        _jobs[n] = {"title": found["title"] if found else url, "files": set(), "done": 0, "total": 0, "state": "downloading",
                    "stop": threading.Event()}
        threading.Thread(target=_yt_download, args=(url, action == "download_audio", n), daemon=True).start()
        return (f"Download #{n} started in the background to {core.DOWNLOADS}: {_yt_line(found) if found else url}. "
                "You'll get a message when it's done; downloads shows its progress, cancel stops it.")
    return "Error: action must be play, search, download_video, download_audio, downloads, cancel, pause, resume, next or playing."


def _tab_player(words, play):
    """Pause or resume the video of the one tab with these words in its title, by the player's own button; the tab that showed comes back.
    Windows knows only one player of each browser, so a second one is reached through its tab."""
    hits = _tabs_named(words)
    if len(hits) > 1:  # one of them plays: only that one can be meant to pause, only one that doesn't to go on (16 Dec: the same song in two windows)
        fit = [h for h in hits if h[1].plays != play]
        hits = fit[:1] if len(fit) == 1 or fit and len({t.title for _, t in fit}) == 1 else hits
    if len(hits) != 1:
        sounding = [_tab_line(t.title, t.selected, t.plays) for w in uia.windows() for t in uia.tabs(w.hwnd) if t.plays]
        return ("Error: nothing was done. " + (f"Several tabs fit '{words}': {'; '.join(t.title[:80] for _, t in hits)}." if hits else f"No open tab has '{words}' in its title.")
                + (f" Tabs that play sound: {'; '.join(sounding)}." if sounding else ""))
    (w, t), = hits
    showed, link = next((x for x in uia.tabs(w.hwnd) if x.selected), None), uia.address(w.hwnd)
    behind = showed and showed.title != t.title
    if not uia.choose(t):
        return f'Error: nothing was done. The tab "{t.title[:80]}" can\'t be shown.'
    try:
        button, end = lambda: uia.page_part(w.hwnd, "ytp-play-button"), time.time() + 5
        while not (here := uia.address(w.hwnd, 1, t.title)) or behind and here == link or not button():  # the page of the tab before is there a moment longer
            if time.time() > end:
                return f'Error: nothing was done. No YouTube player can be read in the tab "{t.title[:80]}". computer close closes that tab alone.'
            uia.activate(w.hwnd)  # a browser tells nothing of its page while another window covers it
        runs = lambda: button().lower().startswith("pause")  # the button is named after what it does
        if runs() == play:
            return f'It was already {"playing" if play else "paused"}: "{t.title[:80]}". Nothing was pressed.'
        uia.page_part(w.hwnd, "ytp-play-button", press=True)
        end = time.time() + 3
        while runs() != play:
            if time.time() > end:
                return f'Error: "{t.title[:80]}" did not take the order: its button still says {button()!r}.'
            time.sleep(0.2)
        others = [f'"{x.title[:60]}"' for v in uia.windows() for x in uia.tabs(v.hwnd) if x.plays and x.title != t.title]
        return f'{"Playing" if play else "Paused"} now: "{t.title[:80]}".' + (f" Still playing: {'; '.join(others)}." if others else "")
    finally:
        if behind:
            uia.choose(showed)


def _started():
    """Whether the video just opened really plays. Windows lists what plays with sound; a muted one is told by its own seek bar moving on.
    The big Play button is in the page only while a video hasn't started (a browser may wait for a click): it is pressed for the user."""
    end, at, moves, stopped = time.time() + START, "", 0, _request["stopped"]
    while time.time() < end and not stopped():
        if w := uia.front():
            try:
                if sound.player(title=w.title)[1][0] == "Playing":
                    return "It plays now."
            except (OSError, subprocess.SubprocessError):  # this Windows doesn't tell
                pass
            now = uia.page_part(w.hwnd, "ytp-progress-bar")
            moves, at = moves + bool(at and now and now != at), now or at
            if moves > 1:
                return "It plays now, but without sound: its own player is muted. Its Unmute button (computer look) turns the sound on."
            uia.page_part(w.hwnd, "ytp-large-play-button", press=True)
        time.sleep(0.3)
    return "It is open, but it does NOT play yet, as far as can be seen: computer look shows why. Don't tell the user it plays."


START = 8  # seconds an opened video gets to start


# Computer use: JARVIS reads the window in front through UI Automation (uia.py) and acts on its controls by number. For what that tree
# doesn't show it describes the target in words and Gemini finds it on a screenshot (0-1000 grid, what Gemini is trained on).
POINT = ('Find this on the screenshot: {target}\nAnswer with only JSON {{"point": [y, x]}}, numbers 0-1000 across the whole image '
         '(y from the top, x from the left), at the centre of it. If it is not on the screen, answer {{"point": null}}.')
LOOK = ("Describe the screen for someone who will operate it with the mouse: which app and window is in front, the main text, "
        "the buttons, fields and menus you see, and what is selected or has the focus.")
NUMBER = re.compile(r"\[?#?(\d+)\]?")
SEVERAL = re.compile(r"\[?#?\d+\]?(?:[\s,]+\[?#?\d+\]?)+")  # "5 5 12 7": numbers clicked one after another
NOT_TEXT = {"button", "checkbox", "link", "list item", "menu item", "radio button", "slider", "tab", uia.BROWSER_TAB, "tree item", "column header"}
overlay = screen.Overlay()
_hands = {"at": None, "last": 0.0}  # where JARVIS left the pointer, to notice the user moving it
# what the model knows of the screen: the window it read last, its controls by number, its texts, whether its page could be read, and the
# highest number given. A number stays with its control until the next full list, so an old number can never mean another control
_last = {"window": None, "items": {}, "texts": [], "page": True, "top": 0}
SETTLE = (0.5, 0.5, 0.8)  # seconds before each reading after an action: most buttons answer within half a second, a page takes longer
COMING = 4  # seconds a page gets to come up after what stood there went away (a lock screen, a sign-in)
LATE = 2.5  # and how much longer a window may take to open, when nothing else has changed
A_LOT = 20  # controls that appeared or went away: past this the screen is a new one, and gets a full list
NO_PAGE = "(The page itself can't be read yet, only the window's own buttons. Look again in a moment; if it stays so, look with a question.)"
STILL, PATIENCE = 1.5, 15  # seconds the user's mouse must rest before JARVIS goes on, and the longest JARVIS waits for that


def _wait_for_user():
    """The user speaks, or moved the mouse since JARVIS's last step: wait until they are done, so the two don't fight over it, then go on by
    itself (the user's wish, 2026-12-15: asking "shall I go on?" each time stopped the work). Returns a note for the result, or ''."""
    end = time.time() + PATIENCE
    while listening() and time.time() < end and not _request["stopped"]():
        time.sleep(0.05)
    if not (_hands["at"] and time.time() - _hands["last"] < 120):
        return ""
    (x0, y0), here = _hands["at"], screen.cursor()
    if abs(here[0] - x0) + abs(here[1] - y0) <= 40:
        return ""
    since = start = time.time()
    while time.time() - since < STILL and time.time() - start < PATIENCE and not _request["stopped"]():
        time.sleep(0.2)
        if (now := screen.cursor()) != here:
            here, since = now, time.time()
    core.log("tool", f"(mouse hila: {time.time() - start:.1f} s us ke rukne ka intezar)")
    return " (The user had moved the mouse; you waited until it rested and went on: look again if the screen may have changed.)"


def _sends(action, control, text, enter):
    """Whether this step may send something to somebody: Enter in a field that is no search box, with computer_ask = send."""
    if not (action == "type" and (enter or text.endswith("\n")) or action == "key" and re.search(r"\b(enter|return)\b", text, re.I)):
        return False
    w = _front()
    if not w or uia.dialog(w.hwnd):  # a file window takes a name there
        return False
    return not SEARCH_BOX.match(control.name if control else uia.focus(w.hwnd)[0].name)


def _wait_for(words, seconds):
    """Wait until these words show in the window in front, or without words until it stops changing. Never longer than WAIT."""
    most = min(max(int(seconds) if str(seconds).strip().isdigit() else 10, 1), WAIT)
    end, wanted, stopped = time.time() + most, _squash(words) if words.strip() else "", _request["stopped"]
    if not wanted:
        _calm(least=1, most=most)
    while wanted and not stopped():
        w = _front()
        acts, reads, _ = uia.controls(w.hwnd, wait=1) if w else ([], [], True)
        if wanted in _squash(" ".join([w.title if w else "", *(f"{c.name} {c.value}" for c in [*acts, *reads])])):
            return f"'{words}' shows now.\n" + (_look() or "")
        if time.time() > end:
            return f"Error: '{words}' did not show within {most} s. What is there now:\n" + (_look() or "no window whose controls can be read")
        time.sleep(0.5)
    return _look() or "Its controls can't be read: look with a question."


WAIT = 30  # seconds


def _no_window(target):
    return f"Error: no open window matches '{target}'. Open: " + "; ".join(map(_named, uia.windows()[:15]))


def _tabs_named(target):
    """[(window, tab)] of the browser tabs with these words in their titles, front window first; the one titled exactly so, if there is one."""
    words = " ".join(w for w in re.findall(r"\w+", target.lower()) if w not in ("tab", "window", "chrome", "beta", "edge", "brave", "browser", "in", "the"))
    found = [(w, t) for w in uia.windows() for t in uia.tabs(w.hwnd) if _has_words(t.title, words)]
    exact = [(w, t) for w, t in found if t.title.lower() in (words, target.strip().lower())]
    return exact if len(exact) == 1 else found


def _switch_tab(target):
    """The browser window in which a tab with these words in its title was brought up, or None."""
    w, t = next(iter(_tabs_named(target)), (None, None))
    return uia.Window(w.hwnd, t.title, w.app) if t and uia.choose(t) else None


def _close_tab(target):
    """Close the one browser tab with these words in its title and say what is still open; None when no tab has them."""
    hits = _tabs_named(target)
    if len(hits) > 1 and len({t.title for _, t in hits}) == 1:  # the same page twice: the one that plays is meant, else the one in the front window
        hits = [h for h in hits if h[1].plays][:1] or hits[:1]
    if not hits:
        return None
    if len(hits) > 1:
        return "Error: several tabs fit, none was closed: " + "; ".join(f'"{t.title[:80]}"' for _, t in hits) + ". Name one by more of its title, or ask which."
    (w, t), = hits
    if why := _barred(w):
        return f"Error: {why}."
    if not core.allowed(f'Screen: close the tab "{t.title[:80]}"'):
        return NO
    done = uia.close_tab(w.hwnd, t)
    left = "; ".join(_tab_line(x.title, x.selected, x.plays) for x in uia.tabs(w.hwnd)[:20])
    return (f'Closed the tab "{t.title[:80]}".' if done else f'The tab "{t.title[:80]}" is still open, perhaps asking about unsaved work: look at it.') + (
        f" Tabs open in that window now: {left}" if left else " It was the last one, so its window closed too.")


def _secret_call(name, args):
    """Whether this call types into a password field: the log, the overlay and the confirm question then show dots instead."""
    if args.get("action") != "type" or not args.get("text") or name not in ("computer", "browser"):
        return False
    target = args.get("target", "")
    if name == "browser":
        return bool(uia.SECRET_FIELD.search(target))
    try:
        c = _numbered(target) if target else None
    except LookupError:
        c = None
    return c.kind == "password field" or bool(uia.SECRET_FIELD.search(c.name)) if c else bool(uia.SECRET_FIELD.search(target)) or not target and (
        uia.typing_secret() or any(c.kind == "password field" for c in _last["items"].values()))  # the keyboard may still be in JARVIS's own window


def _front():
    """The window in front. Raises LookupError when the user keeps it from JARVIS: it is neither read nor worked in."""
    _own()
    w = uia.front()
    if w and (why := _barred(w)):
        raise LookupError(why)
    return w


def _own():
    uia.OWN = {overlay._proc.pid} if overlay._proc else set()  # the glow overlay is JARVIS too


def _barred(w):
    """Why JARVIS may not read or work in this window ('' = it may), by the user's list in Settings > Rokna."""
    scope = core.settings["computer_scope"]
    if scope == "all":
        return ""
    listed = {name.strip().lower().removesuffix(".exe") for name in core.settings["computer_apps"].split(",")} - {""}
    names = {w.app.lower(), presence.front(w.hwnd).removesuffix(".exe")}  # "Chrome Beta", and chrome for every edition of it
    if bool(names & listed) == (scope == "only"):
        return ""
    return f"the user does not allow computer use in {w.app or 'this app'} (Settings > Rokna). Don't do it another way: tell them so"


def _named(w):
    return f"{w.app} (kept from you by the user)" if _barred(w) else str(w)


def forget_numbers():
    """The model no longer has the list its numbers come from, so a number would be a guess (one hit Play for Pause, 15 Dec): look again."""
    _last["items"] = {}


def _know(window, items, reads, page):
    _last.update(window=window, items=items, texts=[*reads], page=page, top=max(items, default=_last["top"]))


def _look():
    """The window in front, its numbered controls and the text it shows; remembered for clicks by number. None when the app shows
    UI Automation next to nothing (a game, a canvas): then a screenshot has to do."""
    w = _front()
    if not w:
        return None
    acts, reads, page = uia.controls(w.hwnd)
    if len(acts) + len(reads) < 3:
        return None
    _know(w, dict(enumerate(acts, 1)), reads, page)
    texts = {part: [c.name for c in found] for part, found in _by_part(reads).items()}
    for part, said in texts.items():
        if len(said) > (most := TEXTS // len(texts)):  # the newest message of a chat is at the bottom
            texts[part] = said[:most // 3] + ["…"] + said[-most * 2 // 3:]
    head, *parts = _listing(_last["items"], texts)
    lines = [f"Window in front: {w}", *head[1]]
    for part, shown in parts:
        lines += [f"— In the {part}: —", *shown] + (["Text there: " + " | ".join(texts[part])] if part in texts else [])
    if uia.in_front(w.hwnd) and (at := _placed(uia.focus(w.hwnd)[0])).kind:
        lines.append(f"The keyboard is in: {at.there}" if at.kind in uia.TYPED else "The keyboard is in no text field.")
    lines += ["Text: " + " | ".join(texts[""])] if "" in texts else []
    return "\n".join(lines + ([_places(_last["items"])] if len(_boxes(_last["items"])) > 1 else []) + ([] if page else [NO_PAGE]))


def _placed(focused):
    """Where the keyboard is, with the part of the window that field is in."""
    focused.part = next((c.part for c in _last["items"].values() if c.kind in uia.TYPED and c.name == focused.name and abs(c.rect[0] - focused.rect[0]) <= 12), "")
    return focused


def _by_part(items):
    """{the part of the window: what of these is in it}, what is in none first, then from left to right."""
    parts = {}
    for c in items:
        parts.setdefault(c.part, []).append(c)
    return {p: parts[p] for p in sorted(parts, key=lambda p: (p != "", sum(c.center[0] for c in parts[p]) / len(parts[p])))}


def _boxes(items):
    """{part: the fields in it}, for the parts of the window where something can be written other than words to search for."""
    return _by_part([c for c in items.values() if c.part and c.kind == "field" and not SEARCH_BOX.match(c.name)])


def _places(items):
    """The parts of the window one can write in, each with what tells it from the others: what its field says, and the controls next to that."""
    number, told = {id(c): n for n, c in items.items()}, []
    for part, fields in _boxes(items).items():
        field = max(fields, key=lambda c: c.center[1])  # where a chat has its box
        elsewhere = {c.name for c in items.values() if c.part != part}
        gap = lambda c: max(c.rect[1] - field.rect[3], field.rect[1] - c.rect[3], 0) + max(c.rect[0] - field.rect[2], field.rect[0] - c.rect[2], 0)
        near = sorted((c for c in items.values() if c.part == part and c.kind in ("button", "dropdown", "tab") and c.name not in elsewhere), key=gap)[:4]
        told.append(f"{part}: " + ", ".join(f"[{number[id(c)]}] {c}" for c in fields[-3:]) + (f"; next to it: {', '.join(map(str, near))}" if near else ""))
    return "Several parts of this window can be written in. They are different things: " + " || ".join(told)


SHOWN, TEXTS = 120, 45  # controls and texts that a list names


def _listing(items, also=()):
    """[(part of the window, the lines that tell the model what it can act on there)], what is in no part first; also: parts that have only text.
    A browser's tabs take one line, not two numbers each (they filled 39 of 90, 15 Dec), and when a window has more than SHOWN controls, what
    says least goes first: icons, groups, then rows and links. Buttons and fields always stay; the rest keeps its number and is found by its name."""
    tabs = [_tab_line(c.name, c.state == "selected", c.value) for c in items.values() if c.kind == uia.BROWSER_TAB]
    shown = {n: c for n, c in items.items() if c.kind != uia.BROWSER_TAB}
    every = len(shown)
    for kind in ("image", "group", "item", "list item", "link"):
        if (over := len(shown) - SHOWN) > 0:
            same = [n for n, c in shown.items() if c.kind == kind]
            for n in same[:over] if kind == "group" else same[-over:]:  # of a chat's messages the newest, at the bottom, stay
                del shown[n]
    number, parts = {id(c): n for n, c in shown.items()}, _by_part(shown.values())
    lines = {p: [f"[{number[id(c)]}] {c}" for c in parts.get(p, ())] for p in ["", *parts, *also]}
    if tabs:
        lines[""].insert(0, "Tabs of this browser (switch or close one by its title): " + " | ".join(tabs))
    if every > len(shown):
        lines[""].append(f"({every - len(shown)} more icons, groups and rows are not listed: click one by its name.)")
    return [*lines.items()]


def _in_hand():
    """Bring the window being worked on in front, for keys and the wheel go to whichever window has the keyboard: JARVIS's own after the user
    pressed its mic (15 Dec: five messages were typed into it and reported as sent). Raises LookupError when it can't be that window: what is
    in front then is one the model hasn't read, and an action meant for the other would hit anything in it (15 Dec: "OK" of a question that
    had closed, pressed in a chat; "Hide" in the user's editor). When the other is gone, or a question or file window stands before it, the
    error holds the list of what is there now."""
    w, known = _front(), _last["window"]
    if not w:
        raise LookupError("no window is open to do that in")
    if known and known.hwnd != w.hwnd:
        closed = uia.gone(known.hwnd)
        if closed or uia.dialog(w.hwnd):
            _last["window"] = None
            uia.activate(w.hwnd)
            raise LookupError(f"nothing was typed or pressed: {known} " + ("has closed meanwhile" if closed else "now has another window before it")
                              + ". Go on from what is there now.\n" + (_look() or f"In front is {w}, whose controls can't be read: look with a question."))
        raise LookupError(f"nothing was typed or pressed: you last worked in {known}, and the window in front is now {w}. Use switch to bring up the one you mean")
    if not (uia.activate(w.hwnd) and uia.in_front(w.hwnd)):
        raise LookupError(f"nothing was typed or pressed: {w} can't be brought to the front")
    return w


def _squash(text):
    """Only the letters and digits: an editor may change spaces, quotes and smileys. For a text without any, the text itself."""
    return re.sub(r"[\W_]+", "", text).lower() or "".join(text.split())


SEARCH_BOX = re.compile(r"\W*(search|find|address and search|تلاش|खोज)", re.I)  # how the name of one starts


def _write(text, enter, secret, clear=False, name="", aimed=None, alone=False):
    """Type where the keyboard is, and read the field to see that the text got there; Enter is pressed only then. Returns the sentence that
    says so. Raises LookupError when it didn't, so that nothing is called sent that wasn't (the user, 15 Dec: "it lied three times").
    clear: what the field holds is selected first, so that the text replaces it. name: the saved secret in the text: the user is asked
    first when this is no place for it. alone: when the field turns out to hold words of the user's own as well, the text is taken out again."""
    hwnd = _last["window"].hwnd
    if text.endswith("\n"):
        text, enter = text.rstrip("\n"), True
    place, had = uia.focus(hwnd)
    _placed(place)
    if aimed and aimed.part and place.part and aimed.part != place.part:
        raise LookupError(f"nothing was typed: the keyboard is in {place.there}, not in the {aimed.part}. Look, and click the right field first")
    if place.kind in NOT_TEXT or place.kind == "page":
        raise LookupError("nothing was typed: the keyboard is in no text field. Look, and give the number of the field as target")
    if re.fullmatch(r"(\{\w+\}\s*)+", text):
        raise LookupError("nothing was typed: those are keys, not text. Use action key, or clear = True to replace what a field holds")
    if name:
        link = uia.address(hwnd)
        if not _fits(name, place.kind == "password field", link, "" if uia.tabs(hwnd) else str(_last["window"])):
            if not core.confirm(f"Aap ka saved secret '{name}' yahan likhun?\n{place.name or 'field'} · {link or _last['window']}"[:300], voice=True):
                raise LookupError("nothing was typed. " + NO)
            if not (uia.activate(hwnd) and uia.in_front(hwnd)) or uia.focus(hwnd)[0].name != place.name:  # the question took the keyboard
                raise LookupError("nothing was typed: the field lost the keyboard while the user was asked. Look, and type into the field again")
    message = (hwnd, place.name, place.part, _squash(text))  # with its part: to the other chat of the window it hasn't gone yet (16 Dec)
    if enter and time.time() - _sent.pop(message, 0) < TWICE:
        raise LookupError(f"nothing was typed: exactly this was sent from {place.there} moments ago, and it went. If the user only repeated themselves, "
                          "tell them it is sent. If they do want it there a second time, make the same call again")
    held, dialog, search = "", uia.dialog(hwnd), bool(SEARCH_BOX.match(place.name))
    if dialog and re.match(r"[A-Za-z]:[\\/]", text) and not Path(text).exists() and not any((c.kind, c.name) == ("button", "Save") for c in _last["items"].values()):  # "Saved Games" is a folder
        raise LookupError(f"nothing was typed: there is no file {text}. {_newest_files()} Give the path exactly as a tool told it, or use find_files")
    if clear or search or dialog and re.match(r"[A-Za-z]:[\\/]", text):  # a file's path stands alone in a file window, and so do words to search for
        screen.press("ctrl+a")
        had = had and ""
    elif had and had.strip() and not secret:
        held = f' It already held "{" ".join(had.split())[-60:]}"; clear = True would replace that.'
    want = _squash(text.split("\n")[-1])  # a chat may have sent the lines above it already
    inside = lambda now: _squash(now or "").count(want)
    before, sure = inside(had), had is not None and bool(want)
    screen.type_text(text)
    end = time.time() + 2 + len(text) / 200
    while sure:
        time.sleep(0.15)
        at, now = uia.focus(hwnd)
        if inside(now) > before:
            break
        if (at.kind, at.name) != (place.kind, place.name):  # boxes that pass the keyboard on, such as a code's: no telling
            sure = False
        elif time.time() > end:
            says = "" if secret else f' It says "{" ".join((now or "").split())[-80:]}".'
            raise LookupError(f"the text did NOT arrive in {place.there}.{says} " + ("Enter was not pressed: nothing was sent. " if enter else "") + "Look before you try again")
    if alone and sure and _squash(now) != _squash(text):
        for _ in text:
            screen.press("backspace")
        raise LookupError(f"nothing was sent: {place.there} holds words that the user began to write there")
    where = f" into {place.there}" if place.kind else ""
    unread = ("A password field doesn't give its text back; what the window shows next tells whether it was right." if place.kind == "password field" else
              "Whether it was taken can't be read: look with a question before you report it.")
    if not enter:
        return f"Typed {len(text)} characters{where}" + (f", and they are in it.{held}" if sure else f". {unread}")
    time.sleep(0.2)
    bar = uia.address_bar(hwnd)
    if bar != text and bar.startswith(text):  # a browser completed it to another page from its history: Enter would open that one
        screen.press("delete")
    screen.press("enter")
    end = time.time() + 2.5
    while dialog and time.time() < end:  # a dialog closes when it took the text, and stays or asks when it didn't: no message is sent there
        time.sleep(0.15)
        if uia.gone(hwnd):
            return f"Typed {len(text)} characters{where}, pressed Enter, and that window took it and closed."
        if not uia.enabled(hwnd):
            break
    if dialog:
        return f"Typed {len(text)} characters{where} and pressed Enter, but that window is still there: what it says now tells why."
    if not sure:
        return f"Typed {len(text)} characters{where} and pressed Enter. {unread}"
    if search:  # it keeps its words: waiting for them to go, as a message does, cost 2.5 s each time
        return f"Typed {len(text)} characters{where} and pressed Enter: a search, no message."
    while time.time() < end:
        time.sleep(0.15)
        at, now = uia.focus(hwnd)
        if inside(now) <= before:
            if not secret:
                _sent[message] = time.time()
            return f"Typed {len(text)} characters{where}, pressed Enter, and the field has let go of them.{held}"
    return (f"Typed {len(text)} characters{where} and pressed Enter, but the field still holds them. In a search or a document that is normal; "
            f"a message has NOT been sent.{held}")


def put(window, aim, text, stopped):
    """For a goal in the background (goal.py): write this into a field of the window and press Enter, by the same way and with the same checks as
    computer type, then give the user their own window and pointer back. aim: called when the window is in front; returns its controls, its texts,
    whether the page could be read, and the field. Raises LookupError when it isn't certain that the text went out."""
    with hands:
        last, request, pointer, theirs = dict(_last), dict(_request), screen.cursor(), uia.foreground()
        present = presence.idle() < AWAY
        _request.update(typed=set(), words="", stopped=stopped, spoke=lambda: False, computer=True, heard=True)
        overlay.show(f"Goal: {text}")
        try:
            if not (uia.activate(window.hwnd) and uia.in_front(window.hwnd)):
                raise LookupError(f"nothing was typed: {window} can't be brought to the front")
            acts, reads, page, field = aim()
            _know(window, dict(enumerate(acts, 1)), reads, page)
            screen.click(*_point(str(next(n for n, c in _last["items"].items() if c is field)))[:2])
            time.sleep(0.2)
            out = _write(text, True, False, aimed=field, alone=True)
            core.log("tool", f"goal: {out}")
            if "still holds them" in out:
                raise LookupError(f"Enter did not send it: the text still stands in {field.there}")
        finally:
            for mine, before in ((_last, last), (_request, request)):
                mine.clear()
                mine.update(before)
            overlay.hide()
            screen.put_pointer(pointer)
            if present and theirs and theirs != window.hwnd:
                uia.activate(theirs)


AWAY = 60  # seconds without mouse and keyboard after which nobody misses their window in front


def _newest_files():
    """The files that came last into the Downloads folders: when a path is wrong, the one that is meant is mostly among them."""
    files = [f for folder in (core.DOWNLOADS, core.HOME / "Downloads") if folder.is_dir() for f in folder.iterdir() if f.is_file() and not f.name.startswith(".")]
    return "The newest downloads: " + "; ".join(map(str, sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)[:6])) + "." if files else ""


def _calm(least=2, most=6):
    """Wait until the window in front stops changing: after a file window has closed the app takes a moment to show the file."""
    start, last = time.time(), None
    while time.time() - start < most:
        time.sleep(0.5)
        try:
            now = (w := _front()) and [re.sub(r"\d+", "#", c.name) for c in uia.controls(w.hwnd)[0]]
        except LookupError:  # it is closing
            now = None
        if now and now == last and time.time() - start >= least:
            return
        last = now


_sent, TWICE = {}, 120  # what was sent from which field and when; seconds in which the same again is more likely a repeated sentence than a wish


def _showing_text(text):
    """What the last reading of the window shows with this text in it, other than the fields."""
    want = _squash(text.strip().split("\n")[-1])[:40]
    return [c for c in [*_last["items"].values(), *_last["texts"]] if want and c.kind not in uia.TYPED and want in _squash(f"{c.name} {c.value}")]


def _unseen(now, before):
    """What of these wasn't there before. One more of the same counts: a message that goes to a second chat of a window stands in the first
    already, and "nothing changed" made the model press Send again and again (16 Dec). A part of the window may get another name meanwhile."""
    had, new = Counter((c.part, c.name) for c in before), []
    for c in now:
        new += [] if had[c.part, c.name] > 0 else [c]
        had[c.part, c.name] -= 1
    moved, fresh = Counter(name for (_, name), n in had.items() for _ in range(n)), []
    for c in new:
        fresh += [] if moved[c.name] > 0 else [c]
        moved[c.name] -= 1
    return fresh


def _arrived(text, before):
    """Whether a text that was just entered shows in the window now. before: where it showed already."""
    now, said = _showing_text(text), lambda c: (c.name if c.kind == "text" else str(c)) + f" (in the {c.part})" * bool(c.part)
    if fresh := _unseen(now, before):
        return f"\nThe text shows in the window: {said(fresh[0])}. So it has gone out: nothing more is to be pressed or looked up for it."
    return f"\nThe text shows in the window, but it did before too: {said(now[0])}." if now else (
        "\nThe text does not show in the window. If it was a message, it is not certain that it was sent: look before you report it.")


def _match(known, acts):
    """Find the controls the model knows by number in a new reading: {number: (the control now, whether it is still the same one)}.
    The same one: its name is unchanged, or only its digits are and no other is named like it (a clock, a counter). Several with one name
    ("More" on every row) are told apart by the nearest control with a name of its own: where that moved, they moved too.
    Another name in the same place: a changed control, so not the same one. A number that is missing is gone."""
    place = lambda c, x, y: abs(c.center[0] - x) <= 12 and abs(c.center[1] - y) <= 12
    exact, shape = lambda c: (c.kind, c.name), lambda c: (c.kind, re.sub(r"\d+", "#", c.name))
    left, pairs = dict(enumerate(acts)), {}

    def alone(key):
        """Controls that are the only one with their name, then and now."""
        then, now = {}, {}
        for n, c in known.items():
            then.setdefault(key(c), []).append(n)
        for i, c in enumerate(acts):
            now.setdefault(key(c), []).append(i)
        return [(then[k][0], now[k][0]) for k in then if len(then[k]) == 1 and len(now.get(k, [])) == 1]

    def pair(n, i, same):
        pairs[n] = left.pop(i), same
    for key in (exact, shape):
        for n, i in alone(key):
            if n not in pairs and i in left:
                pair(n, i, True)
    anchors = [(known[n], c) for n, (c, _) in pairs.items()] + [(known[n], None) for n in known if n not in pairs
                                                                and sum(exact(known[n]) == exact(c) for c in known.values()) == 1]
    for n, c in known.items():
        if n in pairs:
            continue
        (x, y), near = c.center, min(anchors, key=lambda a: abs(a[0].center[0] - c.center[0]) + abs(a[0].center[1] - c.center[1]), default=None)
        if near and not near[1]:
            continue  # its neighbour is gone: no telling which of them this is now
        if near:
            x, y = x + near[1].center[0] - near[0].center[0], y + near[1].center[1] - near[0].center[1]
        if (i := next((i for i, o in left.items() if exact(o) == exact(c) and place(o, x, y)), None)) is not None:
            pair(n, i, True)
    for n, c in known.items():
        if n not in pairs and (i := next((i for i, o in left.items() if o.kind == c.kind and exact(o) != exact(c) and place(o, *c.center)), None)) is not None:
            pair(n, i, False)
    return pairs


def _flipped(old, new):
    """A switch that went on or off, a menu that opened or closed: pressing it now would do the opposite of what the model meant."""
    return old.state != new.state and not {old.state, new.state} <= {"", "selected"}


def _before():
    """Ahead of an action on a window the model hasn't read: read it, so that what the action changes can be told. Its numbers go on from
    the last list, so none of them can be mistaken for one of those."""
    w = _front()
    if w and not (_last["window"] and _last["window"].hwnd == w.hwnd):
        acts, reads, page = uia.controls(w.hwnd)
        _know(w, dict(enumerate(acts, _last["top"] + 1)), reads, page)


def _outcome(action):
    """What an action changed, read back from the window: the model reports this instead of assuming that it worked (15 Dec: it pressed
    Mute and Pause twice, each undoing the last, and called both done)."""
    known, window, seen, pauses, end = _last["items"], _last["window"], None, list(SETTLE), time.time() + COMING
    while pauses:
        time.sleep(pauses.pop(0))
        w = _front()
        if not (w and window and w.hwnd == window.hwnd):
            break
        try:
            acts, reads, page = uia.controls(w.hwnd)
        except LookupError:  # it is closing
            continue
        if _last["page"] and not page:
            return "\n" + NO_PAGE
        pairs = _match(known, acts)
        taken = {id(c) for c, _ in pairs.values()}
        new = [c for c in acts if id(c) not in taken]
        said = lambda c: (c.name, c.state, "" if c.kind == "link" else c.value)  # a link's address changes by itself
        changed = [n for n in sorted(pairs) if said(known[n]) != said(pairs[n][0])]
        texts = _unseen(reads, _last["texts"])
        seen = (w, acts, reads, page, pairs, new, changed, texts, [n for n in known if n not in pairs])
        counter = lambda n: re.sub(r"\d+", "#", str(known[n])) == re.sub(r"\d+", "#", str(pairs[n][0]))
        left = any(c.kind == "menu item" and n not in pairs for n, c in known.items())
        if new or texts or not left and not all(map(counter, changed)):
            break  # more than a clock or a counter moved. A menu that went away may be opening something: what else changed is no answer yet
        if not pauses and action in ("type", "key") and len(pairs) < len(known) and not left and time.time() < end:
            pauses.append(0.4)  # what stood there went away and nothing has come yet: a page is loading (a lock screen, 16 Dec: one more look, 6 s)
    else:
        end = time.time() + LATE
        while (w := _front()) and w.hwnd == window.hwnd and action in ("click", "double_click") and time.time() < end:
            time.sleep(0.15)  # nothing so far: a file window may still be coming (15 Dec: it was missed, and JARVIS went looking elsewhere)
    if not w:
        return " No window is in front now."
    if not seen or w.hwnd != window.hwnd:
        for pause in SETTLE:  # a dialog is there before its buttons are
            if listed := _look():
                return "\n" + listed
            time.sleep(pause)
        return f"\nIn front now: {w}. Its controls can't be read: look with a question to see it."
    w, acts, reads, page, pairs, new, changed, texts, gone = seen
    if len(acts) + len(reads) < 3:
        return f" In front now: {w}. Its controls can't be read: look with a question to see the result before you report it."
    if len(new) + len(gone) + sum(not same for _, same in pairs.values()) > A_LOT:
        time.sleep(0.7)  # let it finish drawing
        return "\nThe screen is a different one now:\n" + (_look() or "its controls can't be read; look with a question.")
    numbers = dict(zip(range(_last["top"] + 1, _last["top"] + 1 + len(new)), new))

    def line(n):
        old, now = known[n], pairs[n][0]
        if now.part:
            return f"[{n}] in the {now.part}: {old} is now {now}" if str(old) != str(now) else f'[{n}] {now.kind} "{now.name}" now ends with "{now.value[-80:]}"'
        return f"[{n}] {old} is now {now}" if str(old) != str(now) else f'[{n}] {now.kind} "{now.name}" now ends with "{now.value[-80:]}"'
    matters = [n for n in changed if not pairs[n][1] or _flipped(known[n], pairs[n][0])]  # every renamed or switched one is told: its number stays in use
    parts = [*map(line, matters + [n for n in changed if n not in matters][:12])]
    if numbers:
        number = {id(c): n for n, c in numbers.items()}
        parts += [f"new{' in the ' * bool(p)}{p}: " + ", ".join(f"[{number[id(c)]}] {c}" for c in cs) for p, cs in _by_part(new).items()]
    if gone:
        parts.append("gone: " + ", ".join(f"[{n}] {known[n].kind} \"{known[n].name}\"" for n in gone))
    if texts:
        parts += [f"new text{' in the ' * bool(p)}{p}: " + " | ".join(c.name for c in cs[:8]) for p, cs in _by_part(texts).items()]
    top = _last["top"] + len(new)
    _know(w, {**{n: c for n, (c, _) in pairs.items()}, **numbers}, reads, page)
    _last["top"] = top
    return f" In front now: {w}.\n" + ("Changed: " + "; ".join(parts) + "." if parts else
                                       "Nothing on the screen changed" + ("." if action in ("move", "type") else  # what was typed has been read back already
                                       ", so it may have had no effect. Don't repeat it blindly: look first."))


def _covered():
    """What screen.grab needs to keep the windows out of a picture that the user keeps from JARVIS; () when there are none."""
    shown = [(uia.place(w.hwnd), bool(_barred(w))) for w in uia.windows()] if core.settings["computer_scope"] != "all" else []
    return shown if any(hidden for _, hidden in shown) else ()


def _shot():
    """(a screenshot of the monitor with the window being worked on, in front of JARVIS's own; that monitor's place on the desktop). With
    several monitors on one picture the small things on it could not be made out."""
    area = None
    if w := _front():
        uia.activate(w.hwnd)
        area = uia.monitor(w.hwnd)
    return screen.grab(area, _covered()), area


def _aim(target):
    picture, area = _shot()
    answer = vision(picture, POINT.format(target=target))
    m = re.search(r'"point"\s*:\s*\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\]', answer or "")
    if not m:
        raise LookupError(f"'{target}' is not on the screen; use look to see what is there, or describe it differently")
    y, x = (min(max(float(v) / 1000, 0.0), 1.0) for v in m.groups())
    return uia.fraction(area[0] + x * (area[2] - area[0]), area[1] + y * (area[3] - area[1])) if area else (x, y)


def _numbered(target):
    """The control a number from the last look stands for, or None when target isn't a number."""
    if not (m := NUMBER.fullmatch(target.strip())):
        return None
    if int(m[1]) not in _last["items"]:
        raise LookupError(f"there is no [{m[1]}] in the last look: look again")
    return _last["items"][int(m[1])]


def _point(target):
    """Desktop fractions to act at, and a note on what is there when that isn't sure. A number from the last look: its window is brought in
    front and read again, and only if that control is still there, unchanged and uncovered. Words: the control with that name in the window
    in front; several with it are told with their numbers, not guessed between. None: Gemini on a screenshot."""
    if c := _numbered(target):
        n, hwnd = int(NUMBER.fullmatch(target.strip())[1]), _last["window"].hwnd
        uia.activate(hwnd)
        acts, _, page = uia.controls(hwnd)
        now, same = _match(_last["items"], acts).get(n, (None, False))
        if not now:
            raise LookupError(f"[{n}] {c} was not pressed: " + ("it is no longer on the screen. Look again" if page else "it can't be found. " + NO_PAGE))
        if not same or _flipped(c, now):
            _last["items"][n] = now
            raise LookupError(f"[{n}] was not pressed: it was {c} when you read it and is now {now}. If that is already what the user wants, "
                              f"it is done; if not, use [{n}] again")
        if not uia.shows(hwnd, now):
            raise LookupError(f"[{n}] {c} was not pressed: something covers it. Look again")
        _spare_tabs(now, _last["window"])
        return *uia.fraction(*now.center), ""
    acts = []
    if w := _front():
        uia.activate(w.hwnd)
        acts = uia.controls(w.hwnd)[0]
        if hits := uia.find(acts, target):
            if len(hits) > 1:
                raise LookupError(f"nothing was pressed: {len(hits)} things here fit '{target}': {_with_numbers(hits, acts)}. Give the number of the one you mean")
            _spare_tabs(hits[0], w)
            return *uia.fraction(*hits[0].center), ""
    x, y = _aim(target)
    size = lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1])
    covers = lambda c: all(a <= b for a, b in zip(uia.fraction(*c.rect[:2]), (x, y))) and all(a >= b for a, b in zip(uia.fraction(*c.rect[2:]), (x, y)))
    there = min(filter(covers, acts), key=size, default=None)
    if there:
        _spare_tabs(there, w)
    return x, y, f" No control has that name; it was looked for on a picture, and what is at that spot is {there or 'not known'}."


def _spare_tabs(control, w):
    """Raises LookupError when this is the X of a browser window whose tabs should stay (_keeps_tabs)."""
    if control.name.endswith(uia.WHOLE) and (told := _keeps_tabs([w])):
        raise LookupError(told.removeprefix("Error: "))


def _with_numbers(hits, acts):
    """These controls of a fresh reading with the numbers the model knows them by, or new ones."""
    number = {id(c): n for n, (c, same) in _match(_last["items"], acts).items() if same}
    for c in hits:
        if id(c) not in number:
            _last["top"] += 1
            number[id(c)] = _last["top"]
            _last["items"][_last["top"]] = c
    return "; ".join(f"[{number[id(c)]}] {c.there}" for c in hits[:12]) + (f" and {len(hits) - 12} more" if len(hits) > 12 else "")


@tool
def computer(action: str, target: str = "", text: str = "", enter: bool = False, clear: bool = False) -> str:
    """Use the user's PC like a person, with the mouse and keyboard: desktop apps, sites where the user is signed in (in their own browser),
    dialogs and anything the other tools can't reach.
    windows: the open windows, with the tabs of each browser. switch: target = words from the title of a window or of a browser tab, or an
    app's name; brings it to the front and looks at it.
    close: target = words from a browser tab's title closes that tab alone; a window's title words, that window; an app's name, all its
    windows. Closes them the way their X button does; use this rather than clicking an X.
    look: the window in front, a numbered list of its buttons, fields, links and items, and the text it shows; target = a window's name
    looks at that window instead; target = a question makes it a screenshot, for pictures, colours or an app whose list comes out empty.
    click, double_click, right_click, move: target = a number from the last look (best), or the thing described in words. Several
    numbers (target = "5 5 12 7") click one after another in one step: for keypads and forms whose screen doesn't change in between.
    type: text = what to type into a field (a field's number as target clicks it first; no target types where the keyboard is). The field is
    read afterwards: if the text did not arrive, the result says so and Enter is not pressed. enter = True presses Enter after it;
    clear = True replaces what the field already holds (a search box with an old search). A link goes to open_chrome, not into the address bar. key: text = a key or combination, keys joined with + (modifiers first).
    scroll: target = up or down, text = notches (default 5). drag: target = from, text = to.
    wait: until something has loaded or finished: target = words that will show then (empty: until the window stops changing), text = seconds, at most 30.
    Each action's result says what changed on the screen, read from the window itself; that, and not the press, tells whether it worked.
    A number keeps its control until the next full list, and one whose control has changed is not pressed. (on), (off), (expanded) after
    a control is its state now: a button named Mute mutes, and is called Unmute once the sound is off."""
    if action in ("windows", "close"):
        _own()  # counts the glow overlay as JARVIS's own
    if action == "windows":
        tabs = lambda w: "" if _barred(w) else "; ".join(_tab_line(t.title, t.selected, t.plays) for t in uia.tabs(w.hwnd)[:20])
        return "\n".join(_named(w) + (f" · tabs: {open_}" if (open_ := tabs(w)) else "") for w in uia.windows()) or "No windows are open."
    if action == "wait":
        return _wait_for(target, text)
    if action == "close":
        app = _browser_named(target) or target.strip()  # "Chrome" is the user's own edition of it
        found = [w for w in uia.windows() if w.app.lower() == app.lower()]
        if not found and target.strip():
            w = uia.find_window(target, every=True)
            if (not w or uia.tabs(w.hwnd)) and (told := _close_tab(target)):  # a browser window is titled like the tab it shows: that tab is meant
                return told
            if w and not uia.tabs(w.hwnd) and BROWSER_TITLE.search(w.title):
                return f"Error: {w} is in full screen, where its tabs can't be told apart. Leave full screen (key esc, or f11) and close again."
            found = [w] if w else []
        if not found:
            return _no_window(target)
        if why := next(filter(None, map(_barred, found)), ""):
            return f"Error: {why}."
        if told := _keeps_tabs(found):
            return told
        if not core.allowed(f"Screen: close {'; '.join(map(str, found))}"):
            return NO
        left = [w for w in found if not uia.close(w.hwnd)]
        return f"Closed {'; '.join(str(w) for w in found if w not in left) or 'nothing'}." + (
            f" Still open, perhaps asking about unsaved work: {'; '.join(map(str, left))}. Look at it." if left else "")
    if action == "switch" or action == "look" and target and len(target.split()) <= 5:
        # "look at Notepad" means that window and its list, not a screenshot of whatever is in front (seen 15 Dec)
        _own()
        box = uia.front()  # a file window or a question isn't among the windows, but the one in front may be it: "Open"
        w = uia.find_window(target, every=True) or (box if box and uia.dialog(box.hwnd) and _has_words(box.title, target) else None) or (
            _switch_tab(target) or (uia.find_window(target) if action == "switch" else None))
        if w and (why := _barred(w)):
            return f"Error: {why}."
        if w:
            uia.activate(w.hwnd)
            return f"Switched to {w}.\n" + (_look() or vision(_shot()[0], LOOK))
        if action == "switch":
            return _no_window(target)
    if action == "look":
        if w := _front():
            uia.activate(w.hwnd)  # covered by another window, such as JARVIS's own, a browser shows nothing of its page
        return vision(_shot()[0], target) if target else _look() or vision(_shot()[0], LOOK)
    verbs = {"click": "Click", "double_click": "Double-click", "right_click": "Right-click", "move": "Pointer", "type": "Typing",
             "key": "Keys", "scroll": "Scroll", "drag": "Drag"}
    if action not in verbs:
        return "Error: action must be windows, switch, close, look, wait, click, double_click, right_click, move, type, key, scroll or drag."
    clicks = action in ("click", "double_click", "right_click")
    targets = NUMBER.findall(target) if clicks and SEVERAL.fullmatch(target.strip()) else [target]
    try:
        named = [_numbered(t) for t in targets] if action not in ("scroll", "key") else [None]
    except LookupError as e:
        return f"Error: {e}"
    what, plain = (", ".join(c.there for c in named), " ".join(map(str, named))) if all(named) else (target, target)
    if action == "type" and named[0] and named[0].kind in NOT_TEXT:  # seen 15 Dec: an old list's tab number, and the text went into a chat
        return f"Error: {named[0]} is a {named[0].kind}, not a place to type. Give a field from the last look, or look again."
    if action == "key" and text.replace(" ", "").lower() in ("alt+f4", "ctrl+shift+w") and (w := _front()) and (told := _keeps_tabs([w])):
        return told
    risky, secret, given, place = action in ("click", "double_click") and bool(RISKY_CLICK.search(plain)), "", False, ""
    if action == "type":
        w = _last["window"]
        place = f"{what or 'field'} · {w and (_place(uia.address(w.hwnd) or '')[0] or w) or ''}"[:200] if text.lstrip().startswith("{") else ""
        try:
            text, secret, given = _secret(text, place)
        except LookupError as e:
            return f"Error: {e}."
    typed = "•••" if secret or _secret_call("computer", {"action": action, "text": text, "target": target}) else text
    asks, question = core.settings["computer_ask"], f"Screen: {verbs[action].lower()} {what or ''} {typed or ''}".strip()
    if asks == "send" and not risky:
        risky = _sends(action, named[0], text, enter)
    if not (core.confirm(question, voice=True) if asks == "all" or asks == "send" and risky else core.allowed(question, risky=risky)):
        return NO
    waited, stopped = _wait_for_user(), ""
    if _request["spoke"]():
        return ("Not done yet: the user said something just as you were about to do this; their words come next. Take them into account, then do this step, "
                "another one, or none.")
    overlay.show(f"{verbs[action]}: {what or typed}")
    try:
        new = not any(named) and not _last["window"]
        if not any(named):
            _in_hand()
            _before()
        if clicks or action == "move":
            if not target:
                raise ValueError("say what to click: target = a number from the last look, or the thing in words")
            for i, t in enumerate(targets):
                if i:
                    time.sleep(0.15)  # the app takes each press before the next
                try:
                    x, y, there = _point(t)
                except LookupError as e:
                    if not i:
                        raise
                    what, stopped = ", ".join(c.there for c in named[:i]), f" Then stopped: {e}."  # what was pressed stays pressed: say so
                    break
                if action == "move":
                    screen.move(x, y)
                else:
                    screen.click(x, y, "right" if action == "right_click" else "left", 2 if action == "double_click" else 1)
            out = f"Did {action} on {what}.{there}{stopped}"
        elif action == "type":
            if target:
                screen.click(*_point(target)[:2])
                time.sleep(0.2)
            shown = _showing_text(text)
            out = _write(text, enter, typed != text, clear, "" if given else secret, named[0])
            _request["typed"].add((secret, place))
            if "took it and closed" in out:
                _calm()
        elif action == "key":
            screen.press(text)
            out = f"Pressed {text}."
        elif action == "scroll":
            notches = int(text or 5)
            if not uia.pointer_over(_last["window"].hwnd):
                screen.move(*uia.middle(_last["window"].hwnd))  # the wheel turns whatever is under the mouse
            screen.scroll(notches if target == "up" else -notches)
            out = f"Scrolled {target or 'down'} {notches}."
        else:
            (x1, y1, _), (x2, y2, _) = _point(target), _point(text)
            screen.drag(x1, y1, x2, y2)
            out = f"Dragged {what} to {text}."
    except (LookupError, ValueError, OSError) as e:
        overlay.result(False)
        return f"Error: {e}"
    _hands.update(at=screen.cursor(), last=time.time())
    overlay.result(not stopped)
    try:
        told = _outcome(action)
        if new and "Window in front:" not in told:  # the first action of all: the model hasn't seen this window, only what changed in it
            told = ("" if "Changed:" in told else " Nothing on the screen changed.") + "\n" + (_look() or "Its controls can't be read: look with a question.")
    except LookupError as e:  # the action happened; only its result can't be read
        told = f" Its result can't be read: {e}."
    if typed != text:
        told = told.replace(text, "•••")
    elif action == "type" and (enter or text.endswith("\n")) and "has let go" in out:
        told += _arrived(text, shown)
    core.log("tool", "screen: " + " ".join(told.split())[:400])
    return out + told + waited


@tool
def volume(to: str = "") -> str:
    """The PC's volume, exactly. to: empty reads it; a number sets that percentage; +10 or -10 changes it by that much; mute; unmute.
    The result is what Windows reports afterwards. A video or an app has its own volume besides this one: computer look shows its slider.
    Use this and not volume keys or commands. Muting the PC silences your voice too."""
    to, (before, muted) = to.lower().replace("%", "").replace(" ", ""), sound.read()
    if not to:
        return f"The PC volume is {before}%" + (" and muted." if muted else ", not muted.")
    if to in ("mute", "unmute"):
        sound.write(muted=to == "mute")
    elif re.fullmatch(r"[+-]?\d+", to):
        level = min(max(int(to) + (before if to[0] in "+-" else 0), 0), 100)
        sound.write(level, False if level and level >= before else None)  # asked for sound: muted would stay silent
    else:
        return "Error: to must be empty, a number from 0 to 100, +10, -10, mute or unmute."
    now, quiet = sound.read()
    if (now, quiet) == (before, muted):
        return (f"Nothing changed: the PC volume was already {now}%" + (" and muted." if quiet else ", not muted.")
                + (" That is the highest; if it still sounds quiet, the volume of the video or app itself, or of the speakers, is low." if now == 100 and not quiet else ""))
    return f"The PC volume was {before}%{' and muted' if muted else ''}; it is now {now}%{' and muted' if quiet else ''}."


SAY_GAP = 20  # seconds between spoken updates: one per click flooded the voice and used up its daily quota (2026-12-11)
_said = {"at": 0.0}


@tool
def say(message: str) -> str:
    """Say something to the user out loud right away while you keep working: your plan when a task starts, or a short update after a big step.
    Put it in the same response as your next tool call so it costs no time. Not for your final answer.
    Updates closer together than 20 seconds are not spoken."""
    if time.time() - _said["at"] < SAY_GAP:
        return "Not spoken: you gave an update moments ago. Speak again only after a real milestone; keep working."
    _said["at"] = time.time()
    core.speak(core.hide(message))
    return "Said. Keep working."


@tool
def quiet_time(minutes: int = 60) -> str:
    """The user doesn't want you to speak up by yourself for a while (answers and reminders go on). minutes: for how long; 0 = remarks are welcome again."""
    aware.pause(max(0, min(int(minutes), 7 * 24 * 60)))
    return f"No remarks of your own for {minutes} minutes." if minutes > 0 else "Remarks of your own are on again."


@tool
def worker(action: str, task: str = "", job: str = "", context: str = "", done_when: str = "", folder: str = "", effort: str = "",
           backend: str = "") -> str:
    """Your background worker (Google's Antigravity agent): hand it long work on files, code and the terminal, and stay free to talk.
    start: task = the outcome wanted, in one or two sentences; context = the facts it needs from this conversation (it can't see it);
    done_when = how the result will be checked; folder = where it works (a new name becomes a folder in the Work folder);
    effort = low (default), medium or high; backend = cli (Antigravity CLI, the user's Google sign-in) or sdk (Antigravity SDK, the API
    keys) only when the user names one, else empty: the application picks and switches by itself.
    message: job = its id; task = a new instruction (it joins the running work) or the answer to its question (finished work continues).
    message and cancel also take words of the job's goal, and no job at all when only one runs. cancel: ends that job alone.
    status: job = its id for details, or empty for the recent jobs.
    A message comes by itself when a job finishes, fails or needs an answer: don't check on it unless the user asks."""
    if action == "start":
        return background.start(task, context, done_when, folder, effort, backend)
    if action == "message":
        return background.message(job, task)
    if action == "cancel":
        return background.cancel(job)
    if action == "status":
        return background.report(job)
    return "Error: action must be start, message, cancel or status."


@tool
def goal(action: str, task: str = "", done_when: str = "", target: str = "", text: str = "", job: str = "") -> str:
    """Stay at something in rounds, in the background, until it is complete: the application writes, waits for the whole answer, judges it by the goal
    and writes the next thing, again and again, while you are free to talk. Use it when the user wants you to keep at something to the end, to go on
    asking and answering, or to stay in a loop with another AI or with your worker. A single message or a single job is no goal.
    start: task = the outcome the user wants, with every fact and wish they gave, in one to four sentences; done_when = what will show that it is
    complete (not said, and not clear from their words: first ask them in one question); target = the number of the field to write in, from your last
    look at that window, or the word worker for files, code and programs. Type nothing there yourself: the first message is made from the task.
    go_on: after it stopped, asked or reached its limit; text = the user's answer or new wish (one that runs takes it along); target = the field's
    new number, only if its window had to be opened again. stop: it halts, and can go on later. status: how far it is.
    job = its id or words of it; not needed while there is only one. You get a message when it is complete or needs the user: until then don't check
    on it, and leave its window alone."""
    from . import goal as goals  # it uses this module
    if action == "start":
        return goals.start(task, done_when, target)
    if action == "go_on":
        return goals.go_on(job, text, target)
    if action == "stop":
        return goals.stop(job)
    if action == "status":
        return goals.report(job)
    return "Error: action must be start, go_on, stop or status."


ALL = [list_folder, read_file, write_file, edit_file, find_files, open_item, open_chrome, web_search, download, youtube, browser, screenshot, computer,
       volume, run_command, memory, history, reminder, worker, goal, say, quiet_time]
FEATURES = {"memory": "memory", "web_search": "search", "reminder": "reminders", "youtube": "youtube", "computer": "computer",
            "worker": "worker", "goal": "goals", "quiet_time": "aware", "history": "history_search"}  # tool -> its switch


def active():
    """The tools the brain gets: a feature switched off in Settings takes its tool away."""
    return [f for f in ALL if core.settings.get(FEATURES.get(f.__name__, ""), True)]
