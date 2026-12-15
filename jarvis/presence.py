"""What Windows itself tells about this moment, read on this PC and never kept: whether another program uses the mic (a call), whether a
presentation or a game fills the screen, how long the user has been away, which program is in front. No window titles, no contents."""
import ctypes, sys, time, winreg
from ctypes import wintypes
from pathlib import Path

MIC = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
kernel32.GetTickCount64.restype = ctypes.c_ulonglong
kernel32.OpenProcess.restype = wintypes.HANDLE
user32.GetForegroundWindow.restype = wintypes.HWND


def _users(key, boot):
    """The programs Windows has down as using the mic now: started after the last boot, not stopped yet."""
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
            if stop == 0 and start / 1e7 - 11_644_473_600 > boot:  # Windows counts 0.1 µs steps from 1601
                yield name.split("#")[-1] if "#" in name else name.split("_")[0]


def in_call():
    """The program that uses the mic, besides JARVIS: the sign of a call; '' when none does.
    shortcut: a program that crashed in a call stays listed until the next boot, and a recorder counts as a call; Settings can switch the rule off."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MIC) as key:
            own = Path(getattr(sys, "_base_executable", sys.executable)).name.lower()
            return next((u for u in _users(key, time.time() - kernel32.GetTickCount64() / 1000) if u.lower() not in (own, "python.exe", "pythonw.exe")), "")
    except OSError:  # a Windows that doesn't keep this list
        return ""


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


def front(hwnd=None):
    """The program whose window is in front (or that a given window belongs to), as its file name ("chrome.exe"); '' when there is none or
    Windows won't say."""
    pid, name, size = wintypes.DWORD(), ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    user32.GetWindowThreadProcessId(hwnd or user32.GetForegroundWindow(), ctypes.byref(pid))
    if not pid.value or not (process := kernel32.OpenProcess(0x1000, False, pid.value)):  # PROCESS_QUERY_LIMITED_INFORMATION
        return ""
    try:
        ok = kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, name, ctypes.byref(size))
        return Path(name.value).name.lower() if ok else ""
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(process))
