"""JARVIS's tools. Gemini (and the local model) read each docstring and the type hints as the tool's description."""
import fnmatch, functools, io, json, mimetypes, os, re, shutil, subprocess, threading, time, urllib.error, urllib.request, zipfile
from pathlib import Path
from urllib.parse import quote_plus, unquote, urlparse
from xml.etree import ElementTree
from . import core, reminders, screen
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


URL = re.compile(r"https?://[^\s<>\"'`)\]]+")
_seen_urls = {}  # every URL in a tool result or a user message, oldest first


def note_urls(text):
    """Remember the URLs in text, so download can tell a real link from one the model made up (seen 2026-12-11: invented image links)."""
    for url in URL.findall(text or ""):
        _seen_urls[url.rstrip(".,;:'")] = None
    while len(_seen_urls) > 5000:
        del _seen_urls[next(iter(_seen_urls))]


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
        note_urls(out)
        core.log("err" if out.startswith("Error") else "tool", f"→ {out.splitlines()[0][:120] if out else '(empty)'}  ({time.time() - start:.2f}s)")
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
    """Read a file: text (notes, code, logs, csv, README) or a document: PDF (scanned ones too), Word .docx or Excel .xlsx.
    Also a web page by its URL (documentation, an article, a release page), read in the background as clean text.
    Returns up to 150 lines from start_line; call again with a later start_line to read more."""
    start = max(start_line, 1)
    if re.match(r"https?://", file.strip()):
        if not core.settings.get("search", True):
            return "Error: web search is switched off in Settings, so web pages can't be read."
        lines = _webpage(file.strip(), int(time.time() // 600)).splitlines()
        part = lines[start - 1:start + 149]
        return clip("\n".join(part)) + f"\n[lines {start}-{start + len(part) - 1} of {len(lines)}]"
    path = resolve(file)
    if path.stat().st_size > 20_000_000:
        return "Error: the file is over 20 MB, too big to read."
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
    path = resolve(target)
    item = str(path) if path.exists() else target
    if Path(item).suffix.lower() in RUNS_CODE and not core.allowed(f"Open {item}"):
        return NO
    os.startfile(item)
    return f"Opened {item}"


@tool
def open_chrome(url_or_search: str) -> str:
    """Show a website or a Google search to the user in their own Chrome. Give a URL, a domain or search words. To read or operate a page yourself, use browser."""
    url = web_address(url_or_search).replace('"', "%22")  # a raw quote would break out of the argument
    os.startfile("chrome", arguments=f'"{url}"')
    return f"Opened Chrome: {url}"


@tool
def screenshot(question: str = "What is on the screen?") -> str:
    """Look at the user's screen (all monitors) and answer a question about what is shown on it."""
    return vision(screen.grab(), question)


COMMAND_WAIT = 120  # seconds


@tool
def run_command(command: str) -> str:
    """Run a PowerShell command on the user's Windows PC, when no other tool can do the job (system information, processes, network,
    moving or deleting files, installing software, running code); the user may be asked to approve it first.
    It waits for the command to finish (at most 2 minutes), so launch anything long-running (an application, a script with a window,
    a server) with Start-Process: it then runs independently and you can continue."""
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
        context = _playwright.chromium.launch_persistent_context(str(core.ROOT / ".chrome-jarvis"), channel="chrome", headless=False,
                                                                 no_viewport=True, args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                                                                 ignore_default_args=["--enable-automation"])  # no "robot" marks, so fewer captchas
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


# Memory: passwords, keys and card numbers never reach memory.md, even if the model tries to save them
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----|\b(?:AIza[\w-]{30,}|AQ\.[\w-]{20,}|sk-[\w-]{16,}|"
                    r"gsk_\w{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16})", re.S)
PASSWORD = re.compile(r"\b(password|passcode|passwd|pwd)\b(\W*(?:is|hai|=|:)?\W*)(\S+)", re.I)
PIN = re.compile(r"\b(pin|otp|cvv)\b(\D{0,12}?)(\d{3,8})\b", re.I)
CARD = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")


def _luhn(digits):
    total = sum(int(d) if i % 2 == 0 else (int(d) * 2 - 9 if int(d) > 4 else int(d) * 2) for i, d in enumerate(reversed(digits)))
    return total % 10 == 0


def redact(text):
    text = SECRET.sub("[hidden key]", text)
    text = PASSWORD.sub(lambda m: m[1] + m[2] + "[hidden]", text)
    text = PIN.sub(lambda m: m[1] + m[2] + "[hidden]", text)
    # card numbers pass the Luhn check; a CNIC (12345-1234567-1) or a phone number is left as it is
    return CARD.sub(lambda m: "[hidden card]" if _luhn(re.sub(r"\D", "", m[0])) and not re.fullmatch(r"\d{5}-\d{7}-\d", m[0]) else m[0], text)


MEMORY_HEAD = "<!-- JARVIS ki pakki memory. JARVIS khud bhi likhta hai, aap bhi yahan ya Settings > Memory mein likh/mita sakte hain. -->\n"


@tool
def memory(action: str, note: str = "") -> str:
    """Your long-term memory of the user, in memory.md; what is in it comes with every message, and the user can edit it in Settings.
    add: save one lasting fact, habit or preference as one concise line. remove: delete the lines that contain note.
    Save only what will still matter in later conversations, without asking: not one-off details, not what is already there.
    Passwords, keys and card numbers are hidden automatically."""
    note, path = " ".join(note.split()), core.MEMORY
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else MEMORY_HEAD.splitlines()
    if action == "add":
        if not note:
            return "Error: note is empty."
        clean = redact(note).lstrip("-• ")
        if any(line[2:].strip().lower() == clean.lower() for line in lines if line.startswith("- ")):
            return "Already in memory."
        core.save(path, "\n".join(lines + [f"- {clean}"]) + "\n")
        core.emit("message", role="note", text=f"🧠 Yaad kar liya: {clean}")
        core.emit("memory")
        return "Saved to memory." + (" A secret in it was hidden." if clean != note.lstrip("-• ") else "")
    if action == "remove":
        keep = [line for line in lines if not (note and line.startswith("- ") and note.lower() in line.lower())]
        if len(keep) == len(lines):
            return f"Error: no line in memory contains '{note}'."
        core.save(path, "\n".join(keep) + "\n")
        core.emit("message", role="note", text=f"🧠 Memory se hata diya: {note}")
        core.emit("memory")
        return f"Removed {len(lines) - len(keep)} line(s) from memory."
    return "Error: action must be add or remove."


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


def _yt_download(url, audio):
    """Runs in the background; the brain hears how it went through core.event, and tells the user."""
    from yt_dlp import YoutubeDL
    has_ffmpeg, said = bool(shutil.which("ffmpeg")), set()

    def progress(d):
        if d.get("status") == "downloading" and d.get("total_bytes"):
            step = int(d["downloaded_bytes"] * 4 / d["total_bytes"]) * 25
            if step and step < 100 and step not in said:
                said.add(step)
                core.log("tool", f"youtube download {step}%")
    options = {"quiet": True, "no_warnings": True, "noplaylist": True, "windowsfilenames": True, "progress_hooks": [progress],
               "outtmpl": str(core.DOWNLOADS / "%(title).120B.%(ext)s")}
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
        core.event(f"Download finished: '{info.get('title')}' is saved as {path}")
    except Exception as e:
        core.event(f"Download failed ({url}): {e}")


@tool
def youtube(action: str, query: str = "") -> str:
    """YouTube music, videos and podcasts. play: find the best match for query (words or a link) and play it in the user's Chrome;
    search: the top 5 results; download_video / download_audio (mp3): save it to JARVIS's Downloads folder in the background, and you get
    a message when it's done; pause: pause or resume whatever is playing; next: skip to the next track."""
    if action in ("pause", "next"):
        screen.press("playpause" if action == "pause" else "nexttrack")  # the media keys: work for YouTube in Chrome and other players
        return "Done."
    if not query.strip():
        return "Error: say what to find (words or a YouTube link)."
    if action == "search":
        return "\n".join(map(_yt_line, _yt_search(query, 5))) or f"Nothing found on YouTube for '{query}'."
    link = YOUTUBE_URL.search(query)
    found = None if link else (_yt_search(query, 1) or [None])[0]
    if not link and not found:
        return f"Error: nothing found on YouTube for '{query}'."
    url = link[0] if link else f"https://www.youtube.com/watch?v={found['id']}"
    if action == "play":
        try:
            os.startfile("chrome", arguments=f'"{url}"')
        except OSError:  # no Chrome: the default browser
            os.startfile(url)
        return f"Playing: {_yt_line(found) if found else url}"
    if action in ("download_video", "download_audio"):
        threading.Thread(target=_yt_download, args=(url, action == "download_audio"), daemon=True).start()
        return f"Downloading in the background to {core.DOWNLOADS}: {_yt_line(found) if found else url}. You'll get a message when it's done."
    return "Error: action must be play, search, download_video, download_audio, pause or next."


# Computer use: JARVIS aims by describing the target in words; Gemini finds it on a screenshot (0-1000 grid, what Gemini is trained on)
POINT = ('Find this on the screenshot: {target}\nAnswer with only JSON {{"point": [y, x]}}, numbers 0-1000 across the whole image '
         '(y from the top, x from the left), at the centre of it. If it is not on the screen, answer {{"point": null}}.')
LOOK = ("Describe the screen for someone who will operate it with the mouse: which app and window is in front, the main text, "
        "the buttons, fields and menus you see, and what is selected or has the focus.")
overlay = screen.Overlay()
_hands = {"at": None, "last": 0.0}  # where JARVIS left the pointer: if the user moves it, they have taken over


def _aim(target):
    answer = vision(screen.grab(), POINT.format(target=target))
    m = re.search(r'"point"\s*:\s*\[\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\]', answer or "")
    if not m:
        raise LookupError(f"'{target}' is not on the screen; use look to see what is there, or describe it differently")
    y, x = (min(max(float(v) / 1000, 0.0), 1.0) for v in m.groups())
    return x, y


@tool
def computer(action: str, target: str = "", text: str = "") -> str:
    """Use the user's screen like a person, with the mouse and keyboard: for desktop apps, dialogs and anything the other tools can't reach.
    look: see the screen (target = a question, or empty for an overview). click, double_click, right_click, move: target = the element,
    described by what is visible: its label or text, its kind (button, field, link, icon, list item) and, if needed, its position or colour.
    type: text = what to type where the cursor is. key: text = a key or combination, keys joined with + (modifiers first). scroll: target = up or down,
    text = how many notches (default 5). drag: target = from where, text = to where.
    Look first, act, and look again after a step that matters. If the user moves the mouse, you are stopped: ask before going on."""
    if action == "look":
        return vision(screen.grab(), target or LOOK)
    if _hands["at"] and time.time() - _hands["last"] < 120:
        (x0, y0), (x1, y1) = _hands["at"], screen.cursor()
        if abs(x1 - x0) + abs(y1 - y0) > 40:
            _hands["at"] = None
            overlay.hide()
            return "Stopped: the user moved the mouse, so they are using the PC now. Ask before you go on."
    verbs = {"click": "Click", "double_click": "Double-click", "right_click": "Right-click", "move": "Pointer", "type": "Typing",
             "key": "Keys", "scroll": "Scroll", "drag": "Drag"}
    if action not in verbs:
        return "Error: action must be look, click, double_click, right_click, move, type, key, scroll or drag."
    risky = action in ("click", "double_click") and bool(RISKY_CLICK.search(target))
    if not core.allowed(f"Screen: {verbs[action].lower()} {target or ''} {text or ''}".strip(), risky=risky):
        return NO
    overlay.show(f"{verbs[action]}: {target or text}")
    try:
        if action in ("click", "double_click", "right_click", "move"):
            if not target:
                raise ValueError("say what to click: target = the thing, in words")
            x, y = _aim(target)
            if action == "move":
                screen.move(x, y)
            else:
                screen.click(x, y, "right" if action == "right_click" else "left", 2 if action == "double_click" else 1)
            out = f"Did {action} on '{target}'."
        elif action == "type":
            screen.type_text(text)
            out = f"Typed {len(text)} characters."
        elif action == "key":
            screen.press(text)
            out = f"Pressed {text}."
        elif action == "scroll":
            notches = int(text or 5)
            screen.scroll(notches if target == "up" else -notches)
            out = f"Scrolled {target or 'down'} {notches}."
        else:
            (x1, y1), (x2, y2) = _aim(target), _aim(text)
            screen.drag(x1, y1, x2, y2)
            out = f"Dragged '{target}' to '{text}'."
    except (LookupError, ValueError, OSError) as e:
        overlay.result(False)
        return f"Error: {e}"
    time.sleep(0.6)  # let the app react before the next look
    _hands.update(at=screen.cursor(), last=time.time())
    overlay.result(True)
    return out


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
    core.speak(message)
    return "Said. Keep working."


@tool
def worker(action: str, task: str = "", job: str = "", context: str = "", done_when: str = "", folder: str = "", effort: str = "",
           backend: str = "") -> str:
    """Your background worker (Google's Antigravity agent): hand it long work on files, code and the terminal, and stay free to talk.
    start: task = the outcome wanted, in one or two sentences; context = the facts it needs from this conversation (it can't see it);
    done_when = how the result will be checked; folder = where it works (a new name becomes a folder in the Work folder);
    effort = low (default), medium or high; backend = cli (Antigravity CLI, the user's Google sign-in) or sdk (Antigravity SDK, the API
    keys) only when the user names one, else empty: the application picks and switches by itself.
    message: job = its id; task = a new instruction (it joins the running work) or the answer to its question (finished work continues).
    cancel: job = its id. status: job = its id for details, or empty for the recent jobs.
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


ALL = [list_folder, read_file, write_file, find_files, open_item, open_chrome, web_search, download, youtube, browser, screenshot, computer,
       run_command, memory, reminder, worker, say]
FEATURES = {"memory": "memory", "web_search": "search", "reminder": "reminders", "youtube": "youtube", "computer": "computer",
            "worker": "worker"}  # tool -> its switch


def active():
    """The tools the brain gets: a feature switched off in Settings takes its tool away."""
    return [f for f in ALL if core.settings.get(FEATURES.get(f.__name__, ""), True)]
