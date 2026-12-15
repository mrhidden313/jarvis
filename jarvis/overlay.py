"""The glow JARVIS shows while it uses the mouse and keyboard: a breathing orange edge around every monitor and a card at the top
with the step it is on. Its own process; it reads lines on stdin: 'show <step>', 'ok', 'fail', 'hide'. Clicks pass through it, it never
takes the focus, and screen captures leave it out (so JARVIS's own screenshots don't see it). It quits when JARVIS closes."""
import ctypes, math, queue, sys, threading, time, tkinter as tk
from bar import never_active  # this file runs as a program of its own, so its folder is where it imports from

hook = never_active()
user32 = ctypes.windll.user32
ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels on every monitor
KEY = "#010203"  # this colour is see-through
ACCENT, OK, FAIL = (217, 119, 87), (90, 200, 120), (230, 80, 80)

root = tk.Tk()
root.withdraw()
root.overrideredirect(True)
root.attributes("-topmost", True)
root.config(bg=KEY)
root.attributes("-transparentcolor", KEY)
x, y, w, h = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))  # the virtual desktop: all monitors
root.geometry(f"{w}x{h}+{x}+{y}")
canvas = tk.Canvas(root, bg=KEY, highlightthickness=0, width=w, height=h)
canvas.pack()
EDGE = 5
edge = canvas.create_rectangle(EDGE // 2, EDGE // 2, w - EDGE // 2, h - EDGE // 2, outline="#d97757", width=EDGE)
card = canvas.create_rectangle(0, 0, 0, 0, fill="#10131a", outline="#d97757", width=2)
title = canvas.create_text(w // 2, 22, text="JARVIS · screen par kaam", fill="#d97757", font=("Segoe UI Semibold", 11))
step = canvas.create_text(w // 2, 46, text="", fill="#e7e9ee", font=("Segoe UI", 11))
hint = canvas.create_text(w // 2, 68, text="Rokne ke liye mouse hilayein ya \"Jarvis ruko\" bolein", fill="#8b93a7", font=("Segoe UI", 9))
state = {"colour": ACCENT, "until": 0.0}
inbox = queue.Queue()  # lines from stdin; only the Tk thread touches the window


def place_card():
    left, top, right, bottom = canvas.bbox(step)
    width = max(right - left, 330) + 40
    canvas.coords(card, w // 2 - width // 2, 8, w // 2 + width // 2, 84)


def make_click_through():
    hwnd = user32.GetParent(root.winfo_id())
    style = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x8000000)  # layered, transparent to clicks, no taskbar, no focus
    user32.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE: invisible to screenshots (Windows 10 2004+)


def breathe():
    while not inbox.empty():
        line = inbox.get()
        if line is None:  # JARVIS closed
            return root.destroy()
        apply(line)
    colour = state["colour"] if time.time() < state["until"] else ACCENT
    level = 0.55 + 0.45 * math.sin(time.time() * 3)  # a slow pulse
    hex_colour = "#%02x%02x%02x" % tuple(int(c * level) for c in colour)
    canvas.itemconfigure(edge, outline=hex_colour)
    canvas.itemconfigure(card, outline=hex_colour)
    root.after(50, breathe)


def apply(line):
    command, _, text = line.partition(" ")
    if command == "show":
        canvas.itemconfigure(step, text=text[:110])
        place_card()
        root.deiconify()
        root.attributes("-topmost", True)
        root.update_idletasks()
        make_click_through()  # again: Tk may build the window anew when it is first shown
    elif command in ("ok", "fail"):
        state.update(colour=OK if command == "ok" else FAIL, until=time.time() + 0.8)
    elif command == "hide":
        root.withdraw()


def read():
    for line in sys.stdin:  # ends when JARVIS closes the pipe
        inbox.put(line.strip())
    inbox.put(None)


root.update_idletasks()
make_click_through()
breathe()
threading.Thread(target=read, daemon=True).start()
root.mainloop()
