"""The windows on the user's desktop and the controls inside them, read through Windows UI Automation: the accessibility tree that screen
readers use. JARVIS learns each button, field, link and list item by name and position in a fraction of a second, without a screenshot or
a Gemini call; the open-source Windows agents (Windows-Use, Windows-MCP, Microsoft's UFO2) work the same way. A screenshot is left for
what the tree doesn't show (pictures, games, apps drawn by hand)."""
import contextlib, ctypes, os, re, sys, threading, time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from . import screen

user32, kernel32, dwmapi = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32"), ctypes.WinDLL("dwmapi")
user32.GetWindowTextW.argtypes = user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetWindowLongW.argtypes, user32.GetWindow.argtypes = (wintypes.HWND, ctypes.c_int), (wintypes.HWND, wintypes.UINT)
user32.GetWindow.restype = user32.GetForegroundWindow.restype = user32.GetTopWindow.restype = wintypes.HWND
for _fn in (user32.IsWindowVisible, user32.IsIconic, user32.BringWindowToTop, user32.SetForegroundWindow):
    _fn.argtypes = (wintypes.HWND,)
user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
user32.IsWindowEnabled.argtypes = (wintypes.HWND,)
user32.IsWindow.argtypes, user32.PostMessageW.argtypes = (wintypes.HWND,), (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = (wintypes.POINT,), wintypes.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = (wintypes.HWND, wintypes.UINT), wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
dwmapi.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
GW_HWNDNEXT, GW_OWNER, GW_ENABLEDPOPUP, GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 2, 4, 6, -20, 0x80, 0x40000, 0x8000000
# the kinds JARVIS can act on, and the ones it reads (UIA control type ids)
ACTS = {50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "field", 50005: "link", 50007: "list item", 50011: "menu item",
        50013: "radio button", 50015: "slider", 50019: "tab", 50024: "tree item", 50029: "item", 50031: "button", 50035: "column header"}
READS = {50020: "text", 50026: "group", 50006: "image"}  # shown only when they carry a name; groups and images can be clickable cards
NAME, KIND, RECT, OFFSCREEN, VALUE, ENABLED, PASSWORD = 30005, 30003, 30001, 30022, 30045, 30010, 30019
SLIDER, DOCUMENT, CLASS, READ_ONLY, HAS_VALUE, HAS_TEXT = 50015, 50030, 30012, 30046, 30043, 30040
CAN_TOGGLE, TOGGLE, CAN_EXPAND, EXPAND, CAN_SELECT, SELECTED, HAS_RANGE, RANGE = 30041, 30086, 30028, 30070, 30036, 30079, 30033, 30047
DROPDOWN, HOLDERS = 50003, (50026, DOCUMENT, 50033, 50008, 50023, 50028)  # what a part of a window is made of: groups, pages, panes, lists, trees, grids
BROWSERS = ("Chrome_WidgetWin_1", "MozillaWindowClass")  # window classes whose page joins the tree only a while after something asks for it
_pageless = set()  # such windows that showed no page in all the time given: not waited for at every step
_local = threading.local()  # one UI Automation object per thread: COM objects belong to the thread that made them


@dataclass
class Window:
    hwnd: int
    title: str
    app: str

    def __str__(self):
        return f"{self.title} ({self.app})"


@dataclass
class Control:
    kind: str
    name: str
    value: str
    rect: tuple  # left, top, right, bottom in screen pixels
    state: str = ""  # on/off for a switch or a pressed button, expanded/collapsed, selected
    part: str = ""  # the part of the window it is in, where the window has several side by side: 'right, narrow part "Agent"'

    @property
    def center(self):
        return (self.rect[0] + self.rect[2]) / 2, (self.rect[1] + self.rect[3]) / 2

    def __str__(self):
        return (f'{self.kind} "{self.name}"' + (f' = "{self.value[:80]}"' if self.value and self.value != self.name else "")
                + (f" ({self.state})" if self.state else ""))

    @property
    def there(self):
        """With the part of the window it is in: two parts may each have a control of that name."""
        return f"{self} in the {self.part}" if self.part else str(self)


@dataclass
class Tab:
    title: str
    selected: bool
    element: object
    plays: bool = False  # sound comes from it


def tab_name(name):
    """(the title, whether the tab plays sound): a browser adds the tab's state to its name. While its window is hidden the state may lag."""
    title = re.sub(r"(?: - (?:Audio (?:playing|muted)|(?:High )?memory usage - [\d.,]+ ?[KMG]?B))+$", "", name, flags=re.I)
    return title, "audio playing" in name[len(title):].lower()


def _text(fn, hwnd, size=512):
    buf = ctypes.create_unicode_buffer(size)
    fn(hwnd, buf, size)
    return buf.value


def _app(hwnd):
    """'Chrome Beta' for ...\\Google\\Chrome Beta\\Application\\chrome.exe, 'notepad' for notepad.exe: the name a person would use."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return "", pid.value
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
    finally:
        kernel32.CloseHandle(handle)
    exe = Path(buf.value)
    return (exe.parent.parent.name if exe.parent.name.lower() == "application" else exe.stem), pid.value


def _listed(hwnd, own):
    """A window the user would see in Alt+Tab, and not JARVIS's own (own: the process ids of JARVIS and its overlay)."""
    if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER) or not _text(user32.GetWindowTextW, hwnd).strip():
        return False
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
    if style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) and not style & WS_EX_APPWINDOW:
        return False
    cloaked = wintypes.DWORD()  # a store app parked in the background, or a window on another virtual desktop
    dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return not cloaked.value and pid.value not in own and _text(user32.GetClassNameW, hwnd) not in ("Progman", "WorkerW", "Shell_TrayWnd")


def windows(own=None):
    """The open windows, front to back."""
    own, found, hwnd = own if own is not None else {os.getpid()} | OWN, [], user32.GetTopWindow(None)
    while hwnd:
        if _listed(hwnd, own):
            found.append(Window(hwnd, _text(user32.GetWindowTextW, hwnd), _app(hwnd)[0]))
        hwnd = user32.GetWindow(hwnd, GW_HWNDNEXT)
    return found


OWN = set()  # process ids that count as JARVIS too (its overlay); JARVIS's own window is never "the window in front"


def front():
    """The window the user is working in: the top one that isn't JARVIS (JARVIS's window may be in front while they talk to it).
    While a dialog (a question, Save as) blocks that window, the dialog: only it takes clicks."""
    top = next(iter(windows()), None)
    if top and not user32.IsWindowEnabled(top.hwnd) and (box := user32.GetWindow(top.hwnd, GW_ENABLEDPOPUP)) and box != top.hwnd:
        return Window(box, _text(user32.GetWindowTextW, box) or top.title, top.app)
    return top


def find_window(words, every=False):
    """The open window whose title and app name contain the most of these words (all of them win over some); None if none does.
    every: only a window that has all of them, so a sentence that merely shares a word with a title doesn't count as its name."""
    wanted = [w for w in re.findall(r"\w+", words.lower()) if w not in ("window", "app", "the", "open", "browser", "in")]
    best, score = None, 0
    for w in windows():
        have = set(re.findall(r"\w+", f"{w.title} {w.app}".lower()))
        if every and not (wanted and all(word in have for word in wanted)):
            continue
        app = set(re.findall(r"\w+", w.app.lower()))
        hit = sum(word in have for word in wanted) + (2 if wanted and app and app <= set(wanted) else 0)  # "Chrome Beta" names the app exactly
        if hit > score:
            best, score = w, hit
    return best


def activate(hwnd):
    """Bring a window to the front, restored if it was minimized. Windows lets only the active program do this, so JARVIS joins the
    input of the window in front for a moment (the usual way; pressing Alt instead would open a menu in some apps)."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if user32.GetForegroundWindow() == hwnd:
        return True
    mine, theirs = kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    user32.AttachThreadInput(mine, theirs, True)
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        user32.AttachThreadInput(mine, theirs, False)
    time.sleep(0.15)  # let it repaint before anything looks at it
    return user32.GetForegroundWindow() == hwnd


def enabled(hwnd):
    """False while a question of its own blocks this window."""
    return bool(user32.IsWindowEnabled(hwnd))


def gone(hwnd):
    return not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd)


def dialog(hwnd):
    """Whether this is one of Windows' own dialogs: a file window (Open, Save as), a question."""
    return _text(user32.GetClassNameW, hwnd) == "#32770"


def title(hwnd):
    return _text(user32.GetWindowTextW, hwnd)


def app(hwnd):
    return _app(hwnd)[0]


def in_front(hwnd):
    return user32.GetForegroundWindow() == hwnd


def close(hwnd, wait=3):
    """Ask a window to close, as its X button does: the app may still ask about unsaved work first. True once it has gone."""
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    end = time.time() + wait
    while time.time() < end:
        if gone(hwnd):
            return True
        time.sleep(0.1)
    return False


def pid(hwnd):
    number = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(number))
    return number.value


def _parts(hwnd):
    """Where to look for a window's elements: the window itself, but for a Chromium browser its frame (BrowserRootView: tabs, toolbar and the
    page that shows) and its open menus. Chromium also hangs one hidden child window per tab on it, and with those the tree can loop: the
    pages of tabs behind came back hundreds of times as if they showed, and the tab strip went missing (seen 15 Dec 2026)."""
    auto = _automation()
    root = auto.ElementFromHandle(hwnd)
    if _text(user32.GetClassNameW, hwnd) != BROWSERS[0]:
        return [root]
    parts, frame, walker = [], False, auto.RawViewWalker
    child = walker.GetLastChildElement(root)  # from the end: the frame comes after the hidden windows
    for _ in range(40):
        if not child:
            break
        name = child.CurrentClassName
        frame = frame or name == "BrowserRootView"
        if name not in ("Chrome_RenderWidgetHostHWND", "Intermediate D3D Window"):
            parts.insert(0, child)
        child = walker.GetPreviousSiblingElement(child)
    return parts if frame else [root]


def _page(part):
    """The page in a part of a browser window, None when there is none. It has a link: Chrome's own search icon calls itself a document too
    while the address bar has the keyboard, and the bar was then not found above "the page" (15 Dec)."""
    auto = _automation()
    return part.FindFirst(4, auto.CreateAndCondition(auto.CreatePropertyCondition(KIND, DOCUMENT), auto.CreatePropertyCondition(HAS_VALUE, True)))


def tabs(hwnd):
    """The tabs of a browser window, left to right, also when it is minimized or behind others; [] for any other window. They are known by
    their control type and by being outside the page, which may have tabs of its own. By Chrome's own class name for them they were lost
    the day a new Chrome called them TabView and no longer Tab: every site looked as if it weren't open (15 Dec)."""
    if _text(user32.GetClassNameW, hwnd) not in BROWSERS:
        return []
    auto, found, outside = _automation(), [], {}
    try:
        request, walker = auto.CreateCacheRequest(), auto.RawViewWalker
        for prop in (NAME, SELECTED):
            request.AddProperty(prop)

        def in_frame(e):
            """Whether this is a part of the browser itself: no page on the way up to its frame."""
            for _ in range(40):
                if not e or e.CurrentControlType == DOCUMENT:
                    return False
                if e.CurrentNativeWindowHandle == hwnd or e.CurrentClassName == "BrowserRootView":
                    return True
                e = walker.GetParentElement(e)
            return False
        for part in _parts(hwnd):
            items = part.FindAllBuildCache(4, auto.CreatePropertyCondition(KIND, 50019), request)
            for e in (items.GetElement(i) for i in range(items.Length)):
                try:
                    holder = walker.GetParentElement(e)
                    key = tuple(holder.GetRuntimeId())
                    if key not in outside:
                        outside[key] = in_frame(holder)  # once for all the tabs of a strip
                    if outside[key]:
                        title, plays = tab_name(" ".join((e.CachedName or "").split()))
                        found.append(Tab(title, bool(e.GetCachedPropertyValue(SELECTED)), e, plays))
                except Exception:  # it is closing right now: asking it anything raises
                    pass
    except Exception:  # COM's own error class: the window is closing
        pass
    return found


def choose(tab, wait=2):
    """Show a tab, without the mouse. True once the browser has."""
    try:
        tab.element.GetCurrentPattern(10010).QueryInterface(_local.uia.IUIAutomationSelectionItemPattern).Select()
        end = time.time() + wait
        while time.time() < end:
            if tab.element.GetCurrentPropertyValue(SELECTED):
                time.sleep(0.15)  # the page follows a moment later
                return True
            time.sleep(0.05)
    except Exception:  # the tab was closed meanwhile
        pass
    return False


def _press(element):
    """Press a button through its app, without the mouse. False when it went away meanwhile or isn't one."""
    try:
        element.GetCurrentPattern(10000).QueryInterface(_local.uia.IUIAutomationInvokePattern).Invoke()
        return True
    except Exception:
        return False


def page_part(hwnd, name, press=False):
    """What a part of the page in a browser window says (its value or label), found by the class name in the page's own code, which is the
    same in every language; '' when there is none. press: press it too."""
    auto = _automation()
    try:
        for part in _parts(hwnd):
            if e := part.FindFirst(4, auto.CreatePropertyConditionEx(CLASS, name, 2)):  # 2: one of its class names is enough
                said = str(e.GetCurrentPropertyValue(VALUE) or e.CurrentName or name)
                return said if not press or _press(e) else ""
    except Exception:  # the page is being swapped
        pass
    return ""


def close_tab(hwnd, tab, wait=3):
    """Close one tab with its own X, without bringing it to the front, or where the browser tells no X (the Chrome of Dec 2026), with the
    browser's own key while that tab shows; then the tab that showed before comes back. True once it is gone: the page may ask about
    unsaved work first."""
    before, showed = len(tabs(hwnd)), next((t for t in tabs(hwnd) if t.selected), None)
    try:
        button = tab.element.FindFirst(4, _automation().CreatePropertyCondition(KIND, 50000))
    except Exception:  # it went away meanwhile
        return False
    by_key = not button
    if by_key:
        if not (choose(tab) and activate(hwnd) and in_front(hwnd) and tab.element.GetCurrentPropertyValue(SELECTED)):
            return False  # the key would close another tab
        screen.press("ctrl+w")
    elif not _press(button):
        return False
    end = time.time() + wait
    while time.time() < end:
        if len(tabs(hwnd)) < before:
            if by_key and showed and not tab.selected:
                choose(showed)
            return True
        time.sleep(0.1)
    return False


def address(hwnd, wait=0.0, title=""):
    """The link of the page a browser window shows, '' if it can't be read within `wait` seconds. The page itself tells it: the address
    bar is missing from the tree in some sessions of Chrome (seen 15 Dec 2026). title: the tab just chosen, whose page may take a moment
    to replace the one before."""
    end, link = time.time() + wait, ""
    while True:
        try:
            page = next(filter(None, map(_page, _parts(hwnd))), None)
            link = str(page.GetCurrentPropertyValue(VALUE) or "") if page else ""
            if link and (not title or " ".join(page.CurrentName.split())[:30] in title):
                return link
        except Exception:  # the window is closing, or the page is being swapped
            pass
        if time.time() >= end:
            return link
        time.sleep(0.15)


def address_bar(hwnd, put=None):
    """What a browser's address bar says, the field above the page; '' while it can't be found (some sessions of Chrome show it only once
    the keyboard is in it). put: a link to place in it first. It goes into that field itself: typed keys would go into the page whenever
    the page takes the keyboard."""
    auto = _automation()
    field = auto.CreateOrCondition(auto.CreatePropertyCondition(KIND, 50004), auto.CreatePropertyCondition(KIND, 50003))
    try:
        for part in _parts(hwnd):
            page, found = _page(part), part.FindAll(4, field)
            for bar in (found.GetElement(i) for i in range(found.Length)) if page else ():
                if bar.CurrentBoundingRectangle.bottom <= page.CurrentBoundingRectangle.top + 5:
                    if put:
                        bar.SetFocus()
                        bar.GetCurrentPattern(10002).QueryInterface(_local.uia.IUIAutomationValuePattern).SetValue(put)
                        time.sleep(0.2)
                    return str(bar.GetCurrentPropertyValue(VALUE) or "") if bar.CurrentHasKeyboardFocus else ""
    except Exception:  # the window is closing, or the page is being swapped
        pass
    return ""


def account(hwnd):
    """The name on a browser window's profile button, '' when it shows none."""
    try:
        for part in _parts(hwnd):
            if button := part.FindFirst(4, _automation().CreatePropertyCondition(CLASS, "AvatarToolbarButton")):
                return button.CurrentName or ""
    except Exception:  # the window is closing
        pass
    return ""


# a field for a secret by its name: once the user presses Show, the app calls it an ordinary field and tells its text (15 Dec: into the log)
SECRET_FIELD = re.compile(r"pass\s?(word|code|phrase|wort)(?!s\b)|\bpass\b|\bpwd\b|\bpin\b|\botp\b|\bsecret\b|پاس\s?ورڈ|पास\s?वर्ड", re.I)


def focus(hwnd):
    """(where the keyboard is, the text there) for the window in front. The kind is "field" or "password field" where text can be typed,
    "page" for a page outside its fields, "" when an app doesn't tell; the text is None when it can't or mustn't be read."""
    try:
        e = _automation().GetFocusedElement()
        kind, get, name = e.CurrentControlType, e.GetCurrentPropertyValue, " ".join((e.CurrentName or "").split())[:80]
        r = e.CurrentBoundingRectangle
        rect = r.left, r.top, r.right, r.bottom
        if kind == 50004 and (e.CurrentIsPassword or SECRET_FIELD.search(name)):
            return Control("password field", name, "", rect), None
        has_value = get(HAS_VALUE)
        if kind in (50003, 50004, DOCUMENT) and not (has_value and get(READ_ONLY)):
            if has_value:
                text = str(get(VALUE) or "")
            else:
                text = e.GetCurrentPattern(10014).QueryInterface(_local.uia.IUIAutomationTextPattern).DocumentRange.GetText(TEXT_MAX) if get(HAS_TEXT) else None
            return Control("field", name, "", rect), text if text is not None and len(text) < TEXT_MAX else None
        if kind == DOCUMENT or _text(user32.GetClassNameW, hwnd) in BROWSERS and kind not in ACTS:
            return Control("page", name, "", rect), None
        return Control(ACTS.get(kind, ""), name, "", rect), None
    except Exception:  # no focus, or an app that doesn't answer
        return Control("", "", "", (0, 0, 0, 0)), None


TEXT_MAX = 200_000  # characters: a longer document is not read back


def place(hwnd):
    """Where a window is on the desktop, in pixels."""
    r = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def monitor(hwnd):
    """Where the monitor is that shows (most of) this window, in pixels of the desktop."""
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("whole", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
    info = Info(ctypes.sizeof(Info))
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW(wintypes.HMONITOR(user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)), ctypes.byref(info))  # 2: the nearest one
    return info.whole.left, info.whole.top, info.whole.right, info.whole.bottom


def foreground():
    """The window that has the keyboard, whosever it is."""
    return user32.GetForegroundWindow()


def covered(hwnd):
    """Whether other windows lie over all of this one, as far as 81 points of it tell."""
    left, top, right, bottom = place(hwnd)
    return all(user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(left + (right - left) * x // 10, top + (bottom - top) * y // 10)), 2) != hwnd
               for x in range(1, 10) for y in range(1, 10))


SLIVER, WAKES = 2, 0.6  # pixels of a window that show while it is looked into; seconds its page gets to be drawn anew (0.3 was enough, 16 Dec)


@contextlib.contextmanager
def glimpse(hwnd):
    """Within this the window can be read as it is now; tells whether it lay hidden. A browser stops drawing a page that other windows cover: its
    tree then keeps saying what was there before (25 s old text, 16 Dec). For it to go on, two pixels of the window are enough: so many show at the
    edge of the screen for that moment, and the keyboard stays where it is. Then the window is back in its place, behind the same one as before.
    A minimized window is put behind all others first: nothing of it can be read."""
    _automation()  # this thread then counts in real pixels
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x13)  # HWND_BOTTOM; no size, no move, no activate
        time.sleep(0.3)
    hidden = covered(hwnd)
    if not hidden or _text(user32.GetClassNameW, hwnd) not in BROWSERS:
        yield hidden
        return
    left, top, *_ = place(hwnd)
    above = user32.GetWindow(hwnd, 3)  # GW_HWNDPREV; of those that aren't always on top
    while above and (user32.GetWindowLongW(above, GWL_EXSTYLE) & 8 or not user32.IsWindowVisible(above)):
        above = user32.GetWindow(above, 3)
    x, _, wide, _ = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))  # the virtual screen: every monitor
    user32.SetWindowPos(hwnd, -1, x + wide - SLIVER, top, 0, 0, 0x11)  # HWND_TOPMOST; no size, no activate
    try:
        time.sleep(WAKES)
        yield hidden
    finally:
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x13)  # HWND_NOTOPMOST
        # in front it stays when the user has turned to it meanwhile, or when only windows that are always on top lay over it
        if foreground() == hwnd or not above or not user32.SetWindowPos(hwnd, above, left, top, 0, 0, 0x11):
            user32.SetWindowPos(hwnd, 0, left, top, 0, 0, 0x15)  # 4: the order stays


def said(hwnd, span=None):
    """(all texts of a window in the order of the page, with what is scrolled out of sight; the names of its buttons). span: only what lies
    between these two distances from the window's left edge, which is one part of it."""
    auto, texts, buttons = _automation(), [], []
    request = auto.CreateCacheRequest()
    for prop in (NAME, KIND, RECT):
        request.AddProperty(prop)
    wanted = auto.CreateOrCondition(auto.CreatePropertyCondition(KIND, 50020), auto.CreatePropertyCondition(KIND, 50000))
    try:
        left = auto.ElementFromHandle(hwnd).CurrentBoundingRectangle.left
        for part in _parts(hwnd):
            found = part.FindAllBuildCache(4, wanted, request)
            for e in (found.GetElement(i) for i in range(found.Length)):
                r, name = e.CachedBoundingRectangle, " ".join((e.CachedName or "").split())
                if name and (not span or span[0] <= (r.left + r.right) / 2 - left <= span[1]):
                    (texts if e.CachedControlType == 50020 else buttons).append(name)
    except Exception as e:  # COM's own error class: the window closed, or its tree changed under the reading
        raise LookupError("that window has closed or does not answer") from e
    return texts, buttons


def pointer_over(hwnd):
    """Whether the mouse is over this window, so that its wheel turns there."""
    at = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(at))
    return user32.GetAncestor(user32.WindowFromPoint(at), 2) == hwnd


def middle(hwnd):
    left, top, right, bottom = place(hwnd)
    return fraction((left + right) / 2, (top + bottom) / 2)


def typing_secret():
    """Whether the keyboard focus is in a password field, where what is typed must never be written down."""
    try:
        e = _automation().GetFocusedElement()
        return bool(e.CurrentIsPassword or e.CurrentControlType == 50004 and SECRET_FIELD.search(e.CurrentName or ""))
    except Exception:  # no focus, or an app that doesn't answer
        return False


def com():
    """comtypes, with COM running on this thread."""
    # real pixels on every monitor, whatever its scaling: the window's own library only asks for those of the main one
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    sys.coinit_flags = 0  # comtypes starts COM on import; multithreaded suits UI Automation
    try:
        import comtypes
    except OSError:  # something else on this thread already runs COM the other way (apartment-threaded): that works too
        sys.coinit_flags = 2
        import comtypes
    import comtypes.client
    try:
        comtypes.CoInitializeEx(0)
    except OSError:  # this thread already has COM
        pass
    return comtypes


def _automation():
    auto = getattr(_local, "auto", None)
    if auto is None:
        comtypes = com()
        _local.uia = comtypes.client.GetModule("UIAutomationCore.dll")
        _local.auto = auto = comtypes.client.CreateObject(_local.uia.CUIAutomation, interface=_local.uia.IUIAutomation)
    return auto


def _facts(e):
    """(kind, name, value, place, state, usable) of a fetched element; None when it went away while the window was being read (a player
    swaps its buttons under the pointer): asking it anything raises then."""
    try:
        r, kind, get = e.CachedBoundingRectangle, e.CachedControlType, e.GetCachedPropertyValue
        if secret := kind == 50004 and (get(PASSWORD) or SECRET_FIELD.search(e.CachedName or "")):
            value = ""
        else:
            value = " ".join(str(get(VALUE) or "").split())[:20000] or (f"{get(RANGE):g}" if get(HAS_RANGE) else "")
        # a field that also suggests things (a chat box with its / and @ menus, a search box) calls itself a dropdown; it takes text, and a real one doesn't.
        # So of two chats in one window only the other's box was known as a place to write, and five messages went to the wrong one (16 Dec)
        if writes := kind == DROPDOWN and get(HAS_TEXT) and not get(READ_ONLY):
            kind = 50004
        return ("password field" if secret else kind, " ".join((e.CachedName or "").split())[:80], value, (r.left, r.top, r.right, r.bottom),
                "" if writes else _state(get), bool(e.CachedIsEnabled), bool(e.CachedIsOffscreen))
    except Exception:
        return None


def _state(get):
    """What the app itself says about a control: switched on or off, open or closed, selected."""
    if get(CAN_TOGGLE):
        return {0: "off", 1: "on"}.get(get(TOGGLE), "partly on")
    if get(CAN_EXPAND):
        return {0: "collapsed", 1: "expanded"}.get(get(EXPAND), "")
    return "selected" if get(CAN_SELECT) and get(SELECTED) else ""


def _split(area, boxes, least):
    """The columns a window is divided into (a sidebar, an editor, a chat beside it), left to right: the largest things in it that are at least half
    as high as it and stand side by side, each divided further in the same way, and what is left between them."""
    wide, high, found = area[2] - area[0], area[3] - area[1], []
    for r in sorted(boxes, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), reverse=True):
        if (least <= r[2] - r[0] <= wide * 0.88 and r[3] - r[1] >= high / 2 and r[0] >= area[0] - 4 and r[2] <= area[2] + 4 and r[1] >= area[1] - 4
                and r[3] <= area[3] + 4 and not any(min(r[2], f[2]) - max(r[0], f[0]) > 8 for f in found)):
            found.append(r)
    if not found:
        return [area]
    edges, parts = [area[0], *(x for r in sorted(found) for x in (r[0], r[2])), area[2]], []
    for left, right in zip(edges[::2], edges[1::2]):
        parts += [(left, area[1], right, area[3])] if right - left >= least else []
    return sorted(parts + [p for r in found for p in _split(r, boxes, least)])


def _parted(window, holders, items):
    """Tell each control and text which part of the window it is in, when there are several with something in them: left or right, wide or narrow,
    and the name the app gives that part. Without it a list of two chats looked like one, with two boxes of the same name (16 Dec)."""
    within = lambda p, c: p[0] <= c.center[0] <= p[2] and p[1] <= c.center[1] <= p[3]
    parts = [p for p in _split(window, {rect for rect, _ in holders}, max((window[2] - window[0]) * 0.12, 60)) if any(within(p, c) for c in items)]
    if len(parts) < 2:
        return
    widths, sides = [p[2] - p[0] for p in parts], {2: ("left", "right"), 3: ("left", "middle", "right")}.get(len(parts))
    for i, p in enumerate(parts):
        inner = [((r[2] - r[0]) * (r[3] - r[1]), -n, name) for n, (r, name) in enumerate(holders) if name and r[0] >= p[0] - 4 and r[2] <= p[2] + 4
                 and r[2] - r[0] >= widths[i] * 0.8 and r[3] - r[1] >= (p[3] - p[1]) * 0.6 and r[1] >= p[1] - 4]
        size = "" if max(widths) < min(widths) * 1.5 else ", wide" if widths[i] == max(widths) else ", narrow" if widths[i] == min(widths) else ""
        words = (sides[i] if sides else f"{i + 1}. (from the left)") + size + " part" + (f' "{min(inner)[2][:60]}"' if inner else "")
        for c in items:
            if within(p, c):
                c.part = words


def controls(hwnd, limit=600, wait=4):
    """(what can be acted on, text shown, whether the page could be read) in a window, top to bottom: everything on the screen, without
    repeats. Nothing is left out for the sake of a short list: with 90 at most, a chat's Attach button was what fell off (15 Dec); what
    the model gets to see of it is tools._listing's matter. One cached request fetches every element with its name, place and state: a walk element by element would take seconds in a
    browser. A browser gives only its own toolbar until the page's tree is there (a Document element): it gets up to `wait` seconds."""
    auto = _automation()
    request = auto.CreateCacheRequest()
    for prop in (NAME, KIND, RECT, VALUE, ENABLED, PASSWORD, OFFSCREEN, READ_ONLY, HAS_TEXT, CAN_TOGGLE, TOGGLE, CAN_EXPAND, EXPAND, CAN_SELECT, SELECTED, HAS_RANGE, RANGE):
        request.AddProperty(prop)
    kinds = None
    for kind in {*ACTS, *READS, *HOLDERS}:
        c = auto.CreatePropertyCondition(KIND, kind)
        kinds = c if kinds is None else auto.CreateOrCondition(kinds, c)
    condition = auto.CreateAndCondition(auto.CreatePropertyCondition(OFFSCREEN, False), kinds)
    for kind in (DOCUMENT, SLIDER):  # these wherever they are: a player hides its volume slider, yet still tells its value
        condition = auto.CreateOrCondition(condition, auto.CreatePropertyCondition(KIND, kind))
    browser = _text(user32.GetClassNameW, hwnd) in BROWSERS and not user32.GetWindow(hwnd, GW_OWNER)  # its menus have an owner, and no page
    end = time.time() + (wait if browser and hwnd not in _pageless else 0.4)
    while True:
        late, elements = time.time() > end, []
        try:
            top = auto.ElementFromHandle(hwnd).CurrentBoundingRectangle
            elements = [f for part in _parts(hwnd) for found in [part.FindAllBuildCache(4, condition, request)]  # 4: everything below it
                        for i in range(found.Length) if (f := _facts(found.GetElement(i)))]
        except Exception as e:  # COM's own error class: the window closed, its app hangs, or the tree changed under the reading
            if late or not user32.IsWindow(hwnd):
                raise LookupError("that window has closed or does not answer; look again") from e
        else:
            page = next((f[3] for f in elements if f[0] == DOCUMENT and (f[2] or not browser)), None)  # its place; see _page
            if page or not browser and len(elements) > 8 or late and (len(elements) > 2 or time.time() > end + 1.2):  # a file window is there before its parts are
                break
        time.sleep(0.4)
    if browser:
        (_pageless.discard if page else _pageless.add)(hwnd)
    acts, reads, seen, holders = [], [], set(), []
    for kind, name, value, rect, state, enabled, offscreen in elements:
        left, upper, right, lower = rect
        if kind in HOLDERS and not offscreen:
            holders.append((rect, name))
        if kind == SLIDER and name and value and right - left < 3:
            reads.append(Control("text", f"{name}: {value[:80]} (a slider, hidden until the mouse is near it)", "", rect))
            continue
        if kind in HOLDERS and kind not in READS or offscreen or right - left < 3 or lower - upper < 3 or right <= top.left or left >= top.right or lower <= top.top or upper >= top.bottom:
            continue  # the page itself, no size, or scrolled outside the window
        if kind in READS and not name or (name, rect) in seen or kind not in READS and (not enabled or not (name or value or kind in (50004, "password field"))):
            continue  # a nameless group or text, a repeat, or a control that is greyed out or has nothing to call it by
        seen.add((name, rect))
        (reads if kind == 50020 else acts).append(Control(ACTS.get(kind) or READS.get(kind) or kind, name, value, rect, "" if kind in READS else state))
    # every tab has an X named Close, and so has the window: told apart, or the wrong one gets pressed (it did, 15 Dec)
    strip, crosses = [c for c in acts if c.kind == "tab"], []
    for c in acts:
        if c.kind == "button" and c.name:
            on = next((t for t in strip if t.rect[0] <= c.center[0] <= t.rect[2] and t.rect[1] <= c.center[1] <= t.rect[3]), None)
            if on:
                c.name += f" (tab {on.name[:40]})"
                crosses.append(c)
            elif abs(c.rect[1] - top.top) < 12 and abs(c.rect[2] - top.right) < 12:
                c.name += WHOLE
    if browser:
        acts = [c for c in acts if not any(c is x for x in crosses)]  # a browser's tab is closed by its name
        for c in strip:
            if page and not (page[0] <= c.center[0] <= page[2] and page[1] <= c.center[1] <= page[3]):  # its own tabs, not some the page has
                c.kind, (c.name, plays) = BROWSER_TAB, tab_name(c.name)
                c.value = "plays sound" if plays else ""
    order = lambda c: (round(c.rect[1] / 8), c.rect[0])  # reading order: rows top to bottom, left to right
    acts, reads = sorted(_distinct(acts), key=order)[:limit], sorted(reads, key=order)[:limit // 4]
    if not dialog(hwnd):
        _parted((top.left, top.top, top.right, top.bottom), holders, [*acts, *reads])
    return acts, reads, bool(page) or not browser


def _distinct(items):
    """Without the copies a page makes of one thing: a row, its cell and the group in it, one inside the other under the same name. The
    outermost stays; but a button, link or field says more than the plain group of its name around it, and stays instead."""
    kept, drops = {}, [c for c in items if c.kind == "dropdown"]
    holds = lambda o, c: all(a <= b + 2 for a, b in zip(o.rect[:2], c.rect[:2])) and all(a >= b - 2 for a, b in zip(o.rect[2:], c.rect[2:]))
    for c in items:  # in tree order: what holds another comes first
        same = kept.setdefault(c.name, [])
        around = [o for o in same if c.name and holds(o, c)]
        if around and c.kind in PLAIN or c.kind == "button" and any(holds(o, c) for o in drops) or (
                c.kind == "field" and any(o.kind == "list item" and holds(o, c) for o in kept.get(c.value, ()))):
            continue  # a copy; the little arrow of a dropdown (a file window has two named Open, beside the real one); a file's name in its own row
        same[:] = [o for o in same if not (o.kind in PLAIN or o.kind == "dropdown" and c.kind == "field") or not any(o is a for a in around)] + [c]
    return [c for same in kept.values() for c in same]


BROWSER_TAB = "browser tab"
WHOLE = " (the whole window)"  # added to the name of a window's own X
PLAIN = ("item", "list item", "group", "image")  # kinds that a page nests in one another under one name


TYPED = ("field", "password field")


def find(items, words):
    """The controls these words fit: those with just that name, or else those with the words at the start of a word in theirs ("mute"
    isn't "Unmute", its opposite)."""
    wanted = " ".join(words.strip().strip("\"'“”‘’").lower().split())  # the model sometimes quotes the name it read
    return [c for c in items if wanted and c.name.lower() == wanted] or [
        c for c in items if wanted and re.search(r"(?<!\w)" + re.escape(wanted), c.name.lower())]


def shows(hwnd, c):
    """Whether a click at this control's centre reaches it: its window is what the user sees there, or a menu of that window that has
    the control; not a closed window, and nothing (a popup, another window) covering it."""
    at = user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(*map(round, c.center))), 2)  # GA_ROOT
    if at == hwnd:
        return True
    return user32.GetAncestor(at, 3) == user32.GetAncestor(hwnd, 3) and any((c.name, c.rect) == (x.name, x.rect) for x in controls(at)[0])  # GA_ROOTOWNER


def fraction(x, y):
    """Screen pixels -> 0-1 fractions of the whole desktop, what screen.click takes."""
    left, top, width, height = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))  # the virtual screen: every monitor
    return (x - left) / max(width, 1), (y - top) / max(height, 1)
