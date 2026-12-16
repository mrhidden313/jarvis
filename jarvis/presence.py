"""What Windows itself tells about this moment, read on this PC and never kept: whether another program uses the mic (a call), whether a
presentation or a game fills the screen, how long the user has been away, which program is in front. No window titles, no contents."""
import ctypes, functools, sys, time, winreg
from ctypes import wintypes
from pathlib import Path

MIC = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
kernel32.GetTickCount64.restype = ctypes.c_ulonglong
kernel32.OpenProcess.restype = wintypes.HANDLE
user32.GetForegroundWindow.restype = wintypes.HWND


def _users(key, boot):
    """(program, when it opened the mic, when it closed it or 0) for all that Windows has down as having used the mic since the last boot."""
    for i in range(winreg.QueryInfoKey(key)[0]):
        name = winreg.EnumKey(key, i)
        with winreg.OpenKey(key, name) as app:
            if name == "NonPackaged":
                yield from _users(app, boot)
                continue
            try:
                start, stop = (winreg.QueryValueEx(app, f"LastUsedTime{w}")[0] for w in ("Start", "Stop"))
            except OSError:
                continue
            start, stop = (t / 1e7 - 11_644_473_600 if t else 0 for t in (start, stop))  # Windows counts 0.1 µs steps from 1601
            if start > boot:
                yield name, start, stop


@functools.lru_cache(8)
def _runs(name, when):
    """Whether this program (as Windows' list of mic users names it) runs: one that crashed in a call stays on that list until the next boot,
    and JARVIS would be deaf so long. when: the same value gives the same answer, for looking through all the programs takes 20 ms."""
    pids, size = (wintypes.DWORD * 4096)(), wintypes.DWORD()
    kernel32.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(size))
    paths = (_path(pid).lower() for pid in pids[:size.value // 4])
    if "#" in name:
        return name.replace("#", "\\").lower() in paths
    app, _, publisher = name.lower().rpartition("_")  # a Store app: "Name_publisher" in the list, ...\WindowsApps\Name_1.2_x64__publisher\ on the disk
    return any(f"\\{app}_" in p and f"__{publisher}\\" in p for p in paths)


def mic_user(since=None):
    """(program, when it opened the mic) of the one that uses the mic besides JARVIS, or has used it after the time `since`: a call, voice typing,
    a recorder. ('', 0) when there is none."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MIC) as key:
            own = Path(getattr(sys, "_base_executable", sys.executable)).name.lower()
            for name, start, stop in _users(key, time.time() - kernel32.GetTickCount64() / 1000):
                app = name.split("#")[-1] if "#" in name else name.rpartition("_")[0]
                if app.lower() not in (own, "python.exe", "pythonw.exe") and (_runs(name, time.time() // 10) if not stop else since and stop > since):
                    return app, start
    except OSError:  # a Windows that doesn't keep this list
        pass
    return "", 0


def in_call():
    """The program that uses the mic now, besides JARVIS; '' when none does."""
    return mic_user()[0]


def presenting():
    """Whether a presentation, a game or a full-screen video has the screen: Windows holds its own notifications back then too."""
    state = ctypes.c_int()
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return state.value in (2, 3, 4)  # busy (something full screen), a full-screen game, presentation mode


def idle():
    """Seconds since the mouse or keyboard was last touched."""
    class Last(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]
    last = Last(ctypes.sizeof(Last))
    user32.GetLastInputInfo(ctypes.byref(last))
    return ((kernel32.GetTickCount64() - last.time) & 0xFFFFFFFF) / 1000


def _path(pid):
    """The file a process runs from; '' when Windows won't say."""
    name, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    if not pid or not (process := kernel32.OpenProcess(0x1000, False, pid)):  # PROCESS_QUERY_LIMITED_INFORMATION
        return ""
    try:
        return name.value if kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, name, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(process))


def front(hwnd=None):
    """The program whose window is in front (or that a given window belongs to), as its file name ("chrome.exe"); '' when there is none or
    Windows won't say."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd or user32.GetForegroundWindow(), ctypes.byref(pid))
    return Path(_path(pid.value)).name.lower()
