"""Local display and controller for the lab guest. All state lives in ARM Linux."""
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]


class State(NamedTuple):
    menu: int
    page: int
    phone: int
    play: int
    volume: int
    ignition: int
    speed: int
    rpm: int
    position: int


class Guest:
    def __init__(self):
        self.events = queue.Queue()
        self.process = subprocess.Popen(
            [ROOT / "scripts/guest-run.sh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1)
        self.log = []
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            self.events.put(line.strip())
        self.events.put(None)

    def send(self, key):
        self.process.stdin.write(key + "\n")
        self.process.stdin.flush()

    def next_state(self, timeout=60):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.events.get(timeout=max(0, end - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                break
            self.log.append(line)
            if line.startswith("STATE "):
                return State(*map(int, line.split()[1:]))
        raise RuntimeError("ARM guest unavailable\n" + "\n".join(self.log[-20:]))

    def close(self):
        if self.process.poll() is None:
            try:
                self.send("quit")
                self.process.wait(timeout=3)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                self.process.terminate()
                self.process.wait(timeout=5)
        self.process.stdin.close()
        self.process.stdout.close()


def check():
    guest = Guest()
    try:
        s = guest.next_state()
        print("\n".join(guest.log))
        boot = next(row for row in guest.log if row.startswith("BOOT ")).split()
        assert boot[1] == "armv7l" and boot[3] == "2" and 900000 < int(boot[4]) <= 1048576
        assert "GLIBC 2.36" in guest.log
        assert s == State(0, 0, 0, 0, 5, 1, 0, 800, 0)
        def exercise(keys, **expected):
            for key in keys.split():
                guest.send(key)
                state = guest.next_state(5)
            print(keys, state)
            assert all(getattr(state, k) == v for k, v in expected.items())

        exercise("enter enter", page=1, play=0)
        exercise("back right right enter enter", phone=1)
        exercise("back left left enter enter right", volume=6, play=1)
        exercise("tick tick", position=2)
        exercise("enter tick", play=0, position=2)
        exercise("left " * 7, volume=0)
        exercise("right " * 11, volume=10)
        exercise("enter tick", play=1, position=3)
        exercise("back right right enter enter", phone=0, play=0, position=0)
        exercise("back right right right enter enter", speed=30, rpm=1800)
        exercise("power right enter", ignition=0, menu=0, page=0, speed=0, rpm=0)
        exercise("power left", ignition=1, menu=6, rpm=800)
    finally:
        guest.close()


def display(smoke=False):
    import tkinter as tk
    from id4 import render
    root = tk.Tk()
    root.title("EntryNavLab   /   ARM Linux")
    root.resizable(False, False)
    def ensure_visible():
        if not root.winfo_viewable():
            root.withdraw()
            root.overrideredirect(True)
            root.geometry("800x554+30+30")
            root.deiconify()
            root.bind("<Control-q>", lambda event: root.quit())
            tk.Button(root, text="×", command=root.quit, relief="flat",
                      bg="#24272e", fg="white").place(x=763, y=4, width=32, height=28)

    root.after(1000, ensure_visible)
    c = tk.Canvas(root, width=800, height=480, bg="#0b141f", highlightthickness=0)
    c.pack()
    root.geometry("800x554")
    root.configure(bg="#101115")
    guest = Guest()
    current = None
    pending = True
    ready = queue.Queue()
    smoke_steps = iter(["right", "right", "enter", "enter", "back", "left", "left", "enter", "enter"])
    passed = False

    def receive():
        try:
            ready.put(guest.next_state())
        except Exception as exc:
            ready.put(exc)

    def send(key):
        nonlocal pending
        if not pending and current is not None:
            pending = True
            guest.send(key)
            threading.Thread(target=receive, daemon=True).start()

    def label(x, y, value, size=15, color="#eaf3fb", bold=False):
        c.create_text(x, y, text=value, anchor="w", fill=color,
                      font=("DejaVu Sans", -round(size*1.25), "bold" if bold else "normal"))

    def draw(s):
        c.delete("all")
        image = render(s)
        c.frame = tk.PhotoImage(data=b"P6\n800 480\n255\n" + image.tobytes(), format="PPM")
        c.create_image(0, 0, image=c.frame, anchor="nw")

    buttons = {}
    for i, (key, name) in enumerate((("left", "← Links"), ("enter", "Drücken"),
                                     ("right", "Rechts →"), ("back", "Zurück"),
                                     ("power", "Zündung"))):
        button = tk.Button(root, text=name, font=("DejaVu Sans", -18),
                           fg="#edf6ff", bg="#24272e", activebackground="#bb230e",
                           relief="flat", borderwidth=0, command=lambda k=key: send(k))
        button.place(x=20+154*i, y=492, width=144, height=50)
        buttons[key] = button

    def click(key):
        button = buttons[key]
        if button.winfo_viewable():
            button.event_generate("<Enter>", x=50, y=30)
            button.event_generate("<ButtonPress-1>", x=50, y=30)
            button.event_generate("<ButtonRelease-1>", x=50, y=30)
        else:
            print("Window not mapped", flush=True)
            root.quit()

    def poll():
        nonlocal current, pending, passed
        if not ready.empty():
            result = ready.get()
            if isinstance(result, Exception):
                print(result, file=sys.stderr)
                c.delete("all")
                label(40, 210, "Gast nicht erreichbar. Startprotokoll im Terminal prüfen.", 17)
                if smoke:
                    root.quit()
                return
            current, pending = result, False
            draw(current)
            if smoke:
                print("GUI", current, flush=True)
                for item in c.find_all():
                    x0, y0, x1, y1 = c.bbox(item)
                    if x0 < 0 or y0 < 0 or x1 > 800 or y1 > 480:
                        print("Out of bounds", item, c.bbox(item))
                        root.quit()
                        return
                key = next(smoke_steps, None)
                if key:
                    root.after(100, lambda: click(key))
                else:
                    passed = current.play == 1 and current.phone == 1
                    root.after(200, root.quit)
        root.after(25, poll)

    for event, key in (("Left","left"),("Right","right"),("Return","enter"),
                       ("Escape","back"),("p","power")):
        root.bind("<" + event + ">", lambda event, k=key: send(k))
    root.bind("<Button-4>", lambda event: send("left"))
    root.bind("<Button-5>", lambda event: send("right"))
    label(45, 240, "ARM Linux startet …", 22)
    root.protocol("WM_DELETE_WINDOW", root.quit)
    threading.Thread(target=receive, daemon=True).start()
    def clock():
        if current and current.play and not smoke:
            send("tick")
        root.after(1000, clock)

    root.after(1000, clock)
    root.after(25, poll)
    if smoke:
        root.after(25000, root.quit)
    try:
        root.mainloop()
    finally:
        guest.close()
        root.destroy()
    if smoke and not passed:
        raise RuntimeError("Display interaction failed")


if __name__ == "__main__":
    if "--check" in sys.argv:
        check()
    else:
        display("--smoke" in sys.argv)
