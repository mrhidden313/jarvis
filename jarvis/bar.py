"""The mini bar (Feature 07): while JARVIS's window is minimized a small bar stays on the desktop with its state, the last words, the running
job, mic or mute, Stop and a button back to the window; a question that needs a yes can be answered on it. It is drawn by a process of its own
(this file run as a program) that never takes the keyboard focus: one JSON line in for what to show, one line out for what was pressed."""
import atexit, ctypes, json, queue, subprocess, sys, threading, time
from ctypes import wintypes
from pathlib import Path

WIDTH, HEIGHT, QUESTION, LINES = 372, 64, 62, 112  # at 100 % display scale; a question adds QUESTION on top, and its text (up to LINES high)


def never_active():
    """No window of this thread ever becomes the active one, so none can take the keyboard from the app the user types in: Tk activates
    the first window it makes by itself, whatever its style says. Returns what must be kept for as long as that holds."""
    user32 = ctypes.WinDLL("user32")
    kind = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
    refuse = kind(lambda code, window, _: int(code == 5))  # HCBT_ACTIVATE
    user32.SetWindowsHookExW.argtypes, user32.SetWindowsHookExW.restype = [ctypes.c_int, kind, ctypes.c_void_p, wintypes.DWORD], ctypes.c_void_p
    hook = user32.SetWindowsHookExW(5, refuse, None, ctypes.windll.kernel32.GetCurrentThreadId())  # WH_CBT
    # taken back before Python ends: Windows would call a function that is gone, and the helper crashed at every close of JARVIS (16 Dec)
    atexit.register(user32.UnhookWindowsHookEx, ctypes.c_void_p(hook))
    return refuse


class Bar:
    """JARVIS's side of it. act: what each button does, {"mute": ..., "stop": ..., ...}."""

    def __init__(self, settings, act):
        self.settings, self.act = settings, act
        self.minimized = self.working = False  # JARVIS's window is down; JARVIS uses the mouse, so nothing may lie over what it clicks
        self.call = ""  # the program that uses the mic
        self._proc, self._lock, self._up, self._now = None, threading.Lock(), False, {}

    def _send(self, **data):
        """Keep what the bar shows up to date, and pass it on while it is up."""
        with self._lock:
            self._now |= data
            if not self._up:
                return
            try:
                if self._proc is None or self._proc.poll() is not None:
                    self._proc = subprocess.Popen([sys.executable, str(Path(__file__))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                                  encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
                    threading.Thread(target=self._read, args=(self._proc,), daemon=True).start()
                    data = self._now
                self._proc.stdin.write(json.dumps(data) + "\n")
                self._proc.stdin.flush()
            except OSError:  # the bar is gone; the next change starts it again
                self._proc = None

    def _read(self, proc):
        for line in proc.stdout:
            word, _, rest = line.strip().partition(" ")
            if word in self.act:  # on a thread of its own: holding the mic button lasts until it is let go, which is the next line
                threading.Thread(target=self.act[word], args=(rest,) if rest else (), daemon=True).start()

    def refresh(self):
        """Show or hide it as things are now."""
        s = self.settings
        up = bool(s["bar"] and self.minimized and not self.working and not (self.call and s["bar_call"] != "show"))
        if up:
            news = {} if self._up else self._now  # it was told nothing while it was away: all of it, as it is now
            self._up = True
            self._send(**news | {"up": True, "top": s["bar_top"], "at": s["bar_at"]})
        elif self._up:
            self._send(up=False)
            self._up = False
        if not s["bar"] and self._proc:  # switched off: no process stays behind
            with self._lock:
                proc, self._proc = self._proc, None
                proc.stdin.close()

    def window(self, minimized):
        self.minimized = minimized
        self.refresh()

    def step_aside(self, working):
        """JARVIS starts or ends using the mouse."""
        if working != self.working:
            self.working = working
            was = self._up
            self.refresh()
            if was and working:
                time.sleep(0.15)  # off the screen before the first click

    def heard(self, event, data):
        """core.emit's events, the same that the page gets."""
        if event == "state":
            self._send(state=data["value"])
        elif event == "message" and data["role"] != "note" or event == "hearing":
            self._send(text=data["text"][:200])
        elif event == "confirm":
            self._send(ask=data["command"][:2000], id=data["id"])
        elif event == "password":
            self._send(text=f"🔒 {data['name']} JARVIS ki window mein type karein")
        elif event == "confirmed":
            self._send(ask="")

    def tell(self, **data):
        """mic (is hands-free on, is it on mute), job (the running background job, in words), woman (the voice), key (the global key)."""
        if any(self._now.get(k) != v for k, v in data.items()):
            self._send(**data)

    def pid(self):
        return self._proc.pid if self._proc else None


def main():
    import tkinter as tk
    user32 = ctypes.windll.user32
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels on every monitor
    hook = never_active()  # kept in a name: Windows calls it until the process ends
    KEY, PANEL, LINE, FG, MUTED, ACCENT, HEAR, RED = "#010203", "#10131a", "#2a2f3c", "#e7e9ee", "#8b93a7", "#d97757", "#4cc9f0", "#e65050"
    COLOURS = {"listening": HEAR, "thinking": ACCENT, "speaking": ACCENT}
    MIC, MIC_OFF, STOP, OPEN = "", "", "", ""  # Segoe MDL2 Assets, Windows' own icons
    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.config(bg=KEY)
    root.attributes("-transparentcolor", KEY)
    canvas = tk.Canvas(root, bg=KEY, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    inbox, now = queue.Queue(), {"state": "idle", "text": "", "ask": "", "job": "", "top": True, "at": None, "up": False, "hands": False, "muted": False,
                                 "woman": True, "key": "", "id": 0}
    ui = {"scale": 1.0, "hover": None, "down": None, "drag": None, "box": None, "picture": {}, "whole": True}
    say = lambda *words: print(*words, flush=True)
    px = lambda n: int(round(n * ui["scale"]))

    def style():
        hwnd = user32.GetParent(root.winfo_id())
        user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x80 | 0x8000000)  # no taskbar button, never the focus

    def area(x, y, w, h):
        """The free part (without the taskbar) and scale of the monitor nearest to a place; one that was unplugged is nobody's nearest."""
        class Info(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("all", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
        info, dpi = Info(ctypes.sizeof(Info)), ctypes.c_uint(96)
        user32.MonitorFromRect.restype = wintypes.HANDLE
        monitor = wintypes.HANDLE(user32.MonitorFromRect(ctypes.byref(wintypes.RECT(x, y, x + w, y + h)), 2))
        user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        ctypes.windll.shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(dpi), ctypes.byref(ctypes.c_uint()))
        return info.work, dpi.value / 96

    def place():
        """At the remembered spot (its lower left corner, so a question grows upwards), moved onto a monitor that is there. The spot itself
        stays remembered: the monitor may come back."""
        if ui["drag"]:
            return
        x, y = now["at"] or (10 ** 6, 10 ** 6)  # never moved yet: lower right of the main screen's end
        work, ui["scale"] = area(x if now["at"] else 0, y - 10 if now["at"] else 0, 10, 10)
        w, h = px(WIDTH), px(HEIGHT) + question()
        gap = 0 if now["at"] else px(16)
        x, y = max(work.left, min(x, work.right - w - gap)), max(work.top + h, min(y, work.bottom - gap))
        box = (w, h, x, y - h, ui["scale"])
        if box != ui["box"]:
            ui["box"] = box
            root.geometry(f"{w}x{h}+{x}+{y - h}")
            root.update_idletasks()  # at once: any other change to the window before that makes Tk forget the new place
            draw()

    def asked():
        """The question as it stands on the bar."""
        return canvas.create_text(px(16), px(32), text=now["ask"], anchor="nw", width=px(WIDTH - 32), fill=FG, font=("Segoe UI", -px(12)), tags="asked")

    def question():
        """How high the question is. One too long for the bar shows its beginning, and can't be agreed to there (buttons below)."""
        if not now["ask"]:
            return 0
        high = lambda: (lambda box: box[3] - box[1])(canvas.bbox("asked"))
        canvas.delete("asked")
        asked()
        ui["whole"] = high() <= px(LINES) and not now["ask"].endswith(" …")
        while high() > px(LINES):
            now["ask"] = now["ask"][:-20].rstrip(" …") + " …"
            canvas.itemconfigure("asked", text=now["ask"])
        return px(QUESTION) + high()

    def rounded(x0, y0, x1, y1, r, **look):
        return canvas.create_polygon(x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
                                     smooth=True, **look)

    def fit(text, font, room, end=True):
        """As much of a text as goes in one line: the end of what is being said, the beginning of anything else."""
        text = " ".join(text.split())
        if canvas.tk.call("font", "measure", font, text) <= room:
            return text
        while text and canvas.tk.call("font", "measure", font, "…" + text) > room:
            cut = max(1, len(text) // 12)
            text = text[cut:] if end else text[:-cut]
        return "…" + text if end else text + "…"

    def buttons():
        mic = ("mute", MIC_OFF if now["muted"] else MIC, "Mic kholein" if now["muted"] else "Mic band karein") if now["hands"] else ("mic", MIC, "Daba kar rakhein aur bolein")
        return [mic, ("stop", STOP, "Rukein: baat aur kaam band"), ("open", OPEN, "JARVIS ki window kholein")]

    def draw():
        canvas.delete("all")
        w, h = px(WIDTH), ui["box"][1]
        top = h - px(HEIGHT)
        rounded(1, 1, w - 2, h - 2, px(14), fill=PANEL, outline=COLOURS.get(now["state"], LINE), width=max(1, px(1.5)))
        size = lambda n: -px(n)
        if picture := face():
            canvas.create_image(px(34), top + px(32), image=picture)
        r = "rahi" if now["woman"] else "raha"
        idle = ("Mute · mic band" if now["muted"] else "Hands-free · seedha bolein") if now["hands"] else f"Ready · {now['key'] or 'mic'} daba kar bolein"
        title = {"listening": f"Sun {r} hoon…", "thinking": f"Kaam kar {r} hoon…", "speaking": f"Bol {r} hoon…"}.get(now["state"], idle)
        hint = next((b[2] for b in buttons() if b[0] == ui["hover"]), "")
        job = now["job"] if now["state"] == "idle" else ""
        second = hint or job or now["text"]
        room = px(WIDTH - 62 - 3 * 40 - 14)
        canvas.create_text(px(62), top + px(23), text=fit(title, ("Segoe UI Semibold", size(13)), room), anchor="w", fill=COLOURS.get(now["state"], FG), font=("Segoe UI Semibold", size(13)))
        canvas.create_text(px(62), top + px(43), text=fit(second, ("Segoe UI", size(12)), room, end=not job), anchor="w", fill=FG if hint else MUTED, font=("Segoe UI", size(12)))
        for i, (name, icon, _) in enumerate(buttons()):
            x = px(WIDTH - 14 - 40 * (3 - i))
            rounded(x, top + px(14), x + px(36), top + px(50), px(10), fill=LINE if name in (ui["hover"], ui["down"]) else PANEL, outline=LINE, tags=name)
            colour = RED if name == "mute" and now["muted"] else HEAR if name == "mic" and ui["down"] == "mic" else FG
            canvas.create_text(x + px(18), top + px(32), text=icon, fill=colour, font=("Segoe MDL2 Assets", size(15)), tags=name)
        if now["ask"]:
            canvas.create_text(px(16), px(12), text="Ye karun?", anchor="nw", fill=ACCENT, font=("Segoe UI Semibold", size(13)))
            asked()
            yes = ("yes", "Haan", ACCENT, "#10131a") if ui["whole"] else ("open", "Poora dekhein", ACCENT, "#10131a")  # no yes to what can't be read
            for i, (name, label, fill, ink) in enumerate((("no", "Nahi", PANEL, FG), yes)):
                x = px(WIDTH - 16 - 112 * (2 - i) + 8)
                rounded(x, top - px(26), x + px(104), top, px(8), fill=LINE if ui["hover"] == name and name == "no" else fill, outline=LINE, tags=name)
                canvas.create_text(x + px(52), top - px(13), text=label, fill=ink, font=("Segoe UI Semibold", size(12)), tags=name)

    def face():
        """JARVIS's robot at this size."""
        height = px(40)
        if height not in ui["picture"]:
            try:
                from PIL import Image, ImageTk
                image = Image.open(Path(__file__).parent / "ui" / "avatar.png").convert("RGBA")
                image = image.crop(image.getbbox())
                image = image.resize((max(1, image.width * height // image.height), height), Image.LANCZOS)
                under = Image.new("RGBA", image.size, PANEL)
                under.alpha_composite(image)
                ui["picture"] = {height: ImageTk.PhotoImage(under)}
            except Exception:  # no picture is no reason to have no bar
                ui["picture"] = {height: None}
        return ui["picture"][height]

    def at(event):
        """The button under the mouse."""
        tags = [t for i in canvas.find_overlapping(event.x, event.y, event.x, event.y) for t in canvas.gettags(i) if t != "current"]
        return tags[-1] if tags else None

    def move(event):
        if at(event) != ui["hover"]:
            ui["hover"] = at(event)
            draw()

    def press(event):
        ui["down"] = at(event)
        if not ui["down"]:
            ui["drag"] = (event.x_root - root.winfo_x(), event.y_root - root.winfo_y())
        elif ui["down"] == "mic":
            say("mic", "down")
        draw()

    def drag(event):
        if ui["drag"]:
            root.geometry(f"+{event.x_root - ui['drag'][0]}+{event.y_root - ui['drag'][1]}")

    def release(event):
        down, ui["down"] = ui["down"], None
        if ui["drag"]:
            ui["drag"] = None
            now["at"] = [root.winfo_x(), root.winfo_y() + root.winfo_height()]
            place()
            now["at"] = [ui["box"][2], ui["box"][3] + ui["box"][1]]
            say("moved", *now["at"])
        elif down == "mic":
            say("mic", "up")
        elif down and at(event) == down:
            if down == "open":
                user32.AllowSetForegroundWindow(-1)  # this click lets JARVIS's window come to the front
            say(*(("answer", now["id"], down) if down in ("yes", "no") else (down,)))
        draw()

    def leave(_):
        ui["hover"] = None
        draw()

    def tick():
        changed = False
        while not inbox.empty():
            data = inbox.get()
            if data is None:  # JARVIS closed
                return root.destroy()
            changed = True
            now.update(data)
            if "up" in data:
                if data["up"]:
                    ui["box"] = None
                    place()
                    root.attributes("-topmost", bool(now["top"]))
                    style()
                    root.deiconify()  # Tk gives a window without a frame no focus here
                    style()  # again: Tk may build the window anew when it is first shown
                else:
                    root.withdraw()
                    if ui["down"] == "mic":  # held as the bar went away: the release would never come
                        say("mic", "up")
                    ui["down"] = ui["drag"] = ui["hover"] = None
        if now["up"]:
            place()  # also when a monitor came, went or changed its scale
            if changed:
                draw()
        root.after(40, tick)

    def read():
        for line in sys.stdin:
            inbox.put(json.loads(line))
        inbox.put(None)

    for name, act in (("<Motion>", move), ("<Button-1>", press), ("<B1-Motion>", drag), ("<ButtonRelease-1>", release), ("<Leave>", leave)):
        canvas.bind(name, act)
    root.update_idletasks()
    style()
    threading.Thread(target=read, daemon=True).start()
    tick()
    root.mainloop()


if __name__ == "__main__":
    main()
