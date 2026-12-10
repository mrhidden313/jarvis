"""The 7 tools. Gemini reads each docstring and the type hints as the tool's description."""
import fnmatch, functools, io, os, re, subprocess, time
from pathlib import Path
from urllib.parse import quote_plus
from PIL import ImageGrab
from . import core

vision = None  # set by Agent: vision(jpeg_bytes, question) -> answer
SKIP_DIRS = {"AppData", "node_modules", "__pycache__", "site-packages", "venv"}
RUNS_CODE = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".com", ".scr", ".lnk", ".reg", ".hta", ".jar", ".py"}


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
        core.log("tool", f"{fn.__name__}({', '.join(f'{k}={v!r}' for k, v in kwargs.items())})")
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
    if Path(item).suffix.lower() in RUNS_CODE and not core.confirm(f"Open {item}"):
        return "The user said no. Don't open it another way; ask what they want instead."
    os.startfile(item)
    return f"Opened {item}"


@tool
def open_chrome(url_or_search: str) -> str:
    """Open Google Chrome on a website or a Google search. Give a URL like 'youtube.com' or the words to search."""
    text = url_or_search.strip()
    if text.startswith(("http://", "https://")) or re.fullmatch(r"[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?", text):
        url = text if text.startswith("http") else "https://" + text
    else:
        url = "https://www.google.com/search?q=" + quote_plus(text)
    url = url.replace('"', "%22")  # a raw quote would break out of the argument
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


@tool
def run_command(command: str) -> str:
    """Run a PowerShell command on the user's Windows PC. Use it only when the other tools can't do the job (system info, processes, network, moving or deleting files, installing); the user approves every command first."""
    if not core.confirm(command):
        return "The user said no. Don't run it another way; ask what they want instead."
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'\n" + command
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],  # not -EncodedCommand: that turns errors into CLIXML
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=core.HOME,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return clip((p.stdout + p.stderr).strip() or f"(no output, exit code {p.returncode})")


ALL = [list_folder, read_file, find_files, open_item, open_chrome, screenshot, run_command]
