#!/usr/bin/env python3
"""ASCC 4-sensor touchscreen dashboard for Raspberry Pi 5.

Requires: python3-tk, python3-lgpio. Run from the Pi's graphical desktop.
All HC-SR04 ECHO pins MUST be voltage-divided to 3.3 V.
This is a monitoring UI, NOT a safety-rated emergency-stop controller.
"""
import argparse
import math
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox

SENSORS = {
    "Front": (17, 23),
    "Left": (27, 24),
    "Right": (22, 25),
    "Rear": (5, 6),
}
COLORS = {
    "bg": "#0B1220", "panel": "#152238", "panel2": "#1D2E49",
    "text": "#F1F5F9", "muted": "#9BAFC7", "line": "#2B3C55",
    "good": "#36D6A0", "warn": "#FFB85C", "bad": "#FF6B78", "blue": "#65B6FF",
}


def measure_cm(lgpio, chip, trig, echo, timeout=0.027):
    """Blocking HC-SR04 reading; None for timeout/out-of-range."""
    if lgpio.gpio_read(chip, echo):
        return None  # Echo stuck high from previous pulse or wiring problem
    lgpio.gpio_write(chip, trig, 0)
    time.sleep(0.000003)
    lgpio.gpio_write(chip, trig, 1)
    time.sleep(0.000012)
    lgpio.gpio_write(chip, trig, 0)

    deadline = time.perf_counter() + timeout
    while not lgpio.gpio_read(chip, echo):
        if time.perf_counter() >= deadline:
            return None
    start = time.perf_counter()
    deadline = start + timeout
    while lgpio.gpio_read(chip, echo):
        if time.perf_counter() >= deadline:
            return None
    cm = (time.perf_counter() - start) * 34300.0 / 2.0
    return round(cm, 1) if 2 <= cm <= 400 else None


class SensorWorker(threading.Thread):
    def __init__(self, events, stop_event, chip_number, demo=False):
        super().__init__(daemon=True)
        self.events = events
        self.stop_event = stop_event
        self.chip_number = chip_number
        self.demo = demo

    def run(self):
        lgpio = chip = None
        try:
            if not self.demo:
                import lgpio as gpio_lib
                lgpio = gpio_lib
                chip = lgpio.gpiochip_open(self.chip_number)
                for trig, echo in SENSORS.values():
                    lgpio.gpio_claim_output(chip, trig, 0)
                    lgpio.gpio_claim_input(chip, echo)
            self.events.put(("running", None))
            tick = 0
            while not self.stop_event.is_set():
                for i, (name, (trig, echo)) in enumerate(SENSORS.items()):
                    if self.stop_event.is_set():
                        break
                    if self.demo:
                        import math
                        cm = round(100 + 60 * math.sin(tick / 9 + i * 1.8), 1)
                    else:
                        cm = measure_cm(lgpio, chip, trig, echo)
                    self.events.put(("reading", (name, cm, time.monotonic())))
                    # Avoid ultrasonic crosstalk: do not trigger sensors simultaneously.
                    self.stop_event.wait(0.065)
                tick += 1
        except Exception as exc:
            self.events.put(("error", str(exc)))
        finally:
            if lgpio is not None and chip is not None:
                for trig, _ in SENSORS.values():
                    try:
                        lgpio.gpio_write(chip, trig, 0)
                    except Exception:
                        pass
                try:
                    lgpio.gpiochip_close(chip)
                except Exception:
                    pass
            self.events.put(("stopped", None))


class Dashboard:
    def __init__(self, root, chip_number=4, demo=False):
        self.root = root
        self.chip_number = chip_number
        self.demo = demo
        self.events = queue.Queue()
        self.stop_event = None
        self.worker = None
        self.running = False
        self.readings = {name: (None, 0) for name in SENSORS}
        self.threshold = tk.IntVar(value=100)
        self.fullscreen = True

        root.title("ASCC | Ultrasonic Monitor")
        root.configure(bg=COLORS["bg"])
        root.attributes("-fullscreen", True)
        root.minsize(680, 420)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda e: self.toggle_fullscreen())
        root.bind("<F11>", lambda e: self.toggle_fullscreen())
        self.make_ui()
        self.root.after(80, self.process_events)
        self.root.after(200, self.refresh)
        self.start()

    def make_ui(self):
        C = COLORS
        header = tk.Frame(self.root, bg=C["bg"])
        header.pack(fill="x", padx=22, pady=(15, 8))
        tk.Label(header, text="ASCC", bg=C["bg"], fg=C["blue"],
                 font=("DejaVu Sans", 22, "bold")).pack(side="left")
        tk.Label(header, text="  /  ULTRASONIC MONITOR", bg=C["bg"], fg=C["muted"],
                 font=("DejaVu Sans", 11, "bold")).pack(side="left", pady=8)
        self.mode_label = tk.Label(header, text="● INITIALIZING", bg=C["bg"],
                                   fg=C["warn"], font=("DejaVu Sans", 11, "bold"))
        self.mode_label.pack(side="right")

        main = tk.Frame(self.root, bg=C["bg"])
        main.pack(fill="both", expand=True, padx=22, pady=4)
        main.grid_columnconfigure(0, weight=3)
        main.grid_columnconfigure(1, weight=2)
        main.grid_rowconfigure(0, weight=1)

        visual = tk.Frame(main, bg=C["panel"], highlightbackground=C["line"], highlightthickness=1)
        visual.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        tk.Label(visual, text="LIVE PROXIMITY RADAR", bg=C["panel"], fg=C["muted"],
                 font=("DejaVu Sans", 10, "bold")).pack(anchor="w", padx=18, pady=(12, 0))
        self.canvas = tk.Canvas(visual, bg=C["panel"], highlightthickness=0, height=250)
        self.canvas.pack(fill="both", expand=True, padx=6, pady=5)
        self.canvas.bind("<Configure>", lambda e: self.draw_cart())

        right = tk.Frame(main, bg=C["bg"])
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_columnconfigure(1, weight=1)
        right.grid_rowconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        self.cards = {}
        for i, name in enumerate(SENSORS):
            card = tk.Frame(right, bg=C["panel"], highlightbackground=C["line"], highlightthickness=1)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=4, pady=4)
            tk.Label(card, text=name.upper(), bg=C["panel"], fg=C["muted"],
                     font=("DejaVu Sans", 11, "bold")).pack(pady=(16, 5))
            number = tk.Label(card, text="--", bg=C["panel"], fg=C["text"],
                              font=("DejaVu Sans", 30, "bold"))
            number.pack()
            tk.Label(card, text="cm", bg=C["panel"], fg=C["muted"],
                     font=("DejaVu Sans", 10)).pack()
            status = tk.Label(card, text="WAITING", bg=C["panel"], fg=C["muted"],
                              font=("DejaVu Sans", 10, "bold"))
            status.pack(pady=(7, 12))
            self.cards[name] = (number, status)

        bottom = tk.Frame(self.root, bg=C["panel"], highlightbackground=C["line"], highlightthickness=1)
        bottom.pack(fill="x", padx=22, pady=(8, 16))
        left = tk.Frame(bottom, bg=C["panel"])
        left.pack(side="left", padx=14, pady=12)
        tk.Label(left, text="OBSTACLE WARNING BELOW", bg=C["panel"], fg=C["muted"],
                 font=("DejaVu Sans", 9, "bold")).pack(anchor="w")
        setting = tk.Frame(left, bg=C["panel"])
        setting.pack(anchor="w", pady=(6, 0))
        self.make_button(setting, "−", lambda: self.change_threshold(-10), 3).pack(side="left")
        self.threshold_label = tk.Label(setting, text="100 cm", bg=C["panel"], fg=C["text"],
                                        font=("DejaVu Sans", 15, "bold"), width=8)
        self.threshold_label.pack(side="left")
        self.make_button(setting, "+", lambda: self.change_threshold(10), 3).pack(side="left")

        controls = tk.Frame(bottom, bg=C["panel"])
        controls.pack(side="right", padx=14, pady=12)
        self.make_button(controls, "EXIT", self.close, 7, C["panel2"]).pack(side="right", padx=4)
        self.make_button(controls, "FULL SCREEN", self.toggle_fullscreen, 12, C["panel2"]).pack(side="right", padx=4)
        self.stop_button = self.make_button(controls, "STOP READINGS", self.stop, 14, C["bad"])
        self.stop_button.pack(side="right", padx=4)
        self.start_button = self.make_button(controls, "START", self.start, 8, C["good"])
        self.start_button.pack(side="right", padx=4)
        self.note = tk.Label(self.root, text="Monitoring only — NOT an emergency-stop system. Invalid or stale readings are shown as unavailable.",
                             bg=C["bg"], fg=C["muted"], font=("DejaVu Sans", 9))
        self.note.pack(pady=(0, 9))

    def make_button(self, parent, text, command, width, bg=None):
        return tk.Button(parent, text=text, command=command, width=width,
                         bg=bg or COLORS["panel2"], fg="#FFFFFF" if bg != COLORS["good"] else "#092219",
                         activebackground=COLORS["blue"], relief="flat", bd=0,
                         font=("DejaVu Sans", 10, "bold"), padx=7, pady=10,
                         cursor="hand2")

    def change_threshold(self, delta):
        self.threshold.set(max(20, min(350, self.threshold.get() + delta)))
        self.threshold_label.configure(text=f"{self.threshold.get()} cm")
        self.refresh_cards()

    def start(self):
        if self.worker is not None and self.worker.is_alive():
            return
        self.readings = {name: (None, 0) for name in SENSORS}
        self.stop_event = threading.Event()
        self.worker = SensorWorker(self.events, self.stop_event, self.chip_number, self.demo)
        self.mode_label.configure(text="● CONNECTING", fg=COLORS["warn"])
        self.worker.start()

    def stop(self):
        if self.stop_event:
            self.stop_event.set()
        self.running = False
        self.mode_label.configure(text="● STOPPING", fg=COLORS["warn"])

    def process_events(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "running":
                    self.running = True
                    self.mode_label.configure(text="● DEMO MODE" if self.demo else "● LIVE", fg=COLORS["good"])
                elif kind == "reading":
                    name, cm, timestamp = data
                    self.readings[name] = (cm, timestamp)
                elif kind == "error":
                    self.running = False
                    self.mode_label.configure(text="● GPIO ERROR", fg=COLORS["bad"])
                    self.note.configure(text=f"GPIO error: {data}")
                elif kind == "stopped":
                    self.running = False
                    if self.mode_label.cget("text") != "● GPIO ERROR":
                        self.mode_label.configure(text="● STOPPED", fg=COLORS["muted"])
        except queue.Empty:
            pass
        self.root.after(80, self.process_events)

    def get_status(self, name):
        cm, stamp = self.readings[name]
        if not self.running or cm is None or time.monotonic() - stamp > 1.5:
            return "NO READING", COLORS["muted"], None
        if cm < self.threshold.get():
            return "OBSTACLE", COLORS["bad"], cm
        if cm < self.threshold.get() + 40:
            return "NEARBY", COLORS["warn"], cm
        return "CLEAR", COLORS["good"], cm

    def refresh_cards(self):
        for name, (number, status) in self.cards.items():
            label, color, cm = self.get_status(name)
            number.configure(text=f"{cm:.0f}" if cm is not None else "--", fg=color)
            status.configure(text=label, fg=color)
        self.draw_cart()

    def draw_cart(self):
        """Top-down directional proximity radar using the four live HC-SR04 readings.

        Each sensor contributes one distance along its axis. The shaded cones are
        directional indicators, NOT a measured 2-D map or a scanning radar.
        """
        c = self.canvas
        c.delete("all")
        C = COLORS
        w, h = max(c.winfo_width(), 200), max(c.winfo_height(), 180)
        cx, cy = w / 2, h / 2 + 4
        radius = max(55, min(w * 0.34, h * 0.39, 190))
        max_cm = 300.0

        def circle(r, **kwargs):
            c.create_oval(cx-r, cy-r, cx+r, cy+r, **kwargs)

        # Concentric range rings, representing 50, 100, 200, 300 cm.
        for distance in (50, 100, 200, 300):
            r = radius * distance / max_cm
            circle(r, outline=C["line"], width=1.5)
            c.create_text(cx+6, cy-r-7, anchor="w", text=f"{distance}cm",
                          fill=C["muted"], font=("DejaVu Sans", 8))

        c.create_line(cx-radius-8, cy, cx+radius+8, cy,
                      fill=C["line"], dash=(3, 5))
        c.create_line(cx, cy-radius-8, cx, cy+radius+8,
                      fill=C["line"], dash=(3, 5))

        # Narrow cones emphasize that each sensor measures one direction only.
        directions = {
            "Front": (0, -1, 90),
            "Right": (1, 0, 0),
            "Rear": (0, 1, 270),
            "Left": (-1, 0, 180),
        }
        for name, (dx, dy, angle) in directions.items():
            status, color, cm = self.get_status(name)
            if cm is None:
                color = C["muted"]
                distance_px = radius
                marker = "--"
            else:
                distance_px = radius * min(cm, max_cm) / max_cm
                marker = f"{cm:.0f} cm"

            # Cone indicates sensor direction, not a full spatial sweep.
            c.create_arc(cx-radius, cy-radius, cx+radius, cy+radius,
                         start=angle-23, extent=46, style="arc",
                         outline=color, width=3)
            # Distance line from cart to detected range.
            start_r = min(radius * 0.21, 29)
            end_r = max(start_r + 3, distance_px)
            c.create_line(cx+dx*start_r, cy+dy*start_r,
                          cx+dx*end_r, cy+dy*end_r,
                          fill=color, width=4 if cm is not None else 2,
                          dash=() if cm is not None else (4, 5))
            if cm is not None:
                mx, my = cx+dx*end_r, cy+dy*end_r
                c.create_oval(mx-7, my-7, mx+7, my+7,
                              fill=color, outline=C["text"], width=1)

            label_r = radius + 23
            lx, ly = cx+dx*label_r, cy+dy*label_r
            if dx:
                lx += dx*5
            c.create_text(lx, ly, text=f"{name.upper()}  {marker}",
                          fill=color, font=("DejaVu Sans", 10, "bold"))

        # Stylized cart at the radar origin.
        unit = max(0.72, min(1.0, radius / 140))
        bw, bh = 22*unit, 38*unit
        c.create_rectangle(cx-bw, cy-bh, cx+bw, cy+bh,
                           fill=C["panel2"], outline=C["blue"], width=2)
        c.create_rectangle(cx-bw-9, cy-bh+7, cx-bw-3, cy-bh+23,
                           fill="#718096", outline="")
        c.create_rectangle(cx+bw+3, cy-bh+7, cx+bw+9, cy-bh+23,
                           fill="#718096", outline="")
        c.create_rectangle(cx-bw-9, cy+bh-23, cx-bw-3, cy+bh-7,
                           fill="#718096", outline="")
        c.create_rectangle(cx+bw+3, cy+bh-23, cx+bw+9, cy+bh-7,
                           fill="#718096", outline="")
        c.create_text(cx, cy, text="ASCC", fill=C["text"],
                      font=("DejaVu Sans", 10, "bold"))

        # Important: the visualization is not a 360-degree obstacle map.
        c.create_text(w/2, h-8, text="Directional range readings  •  Not a scanning radar",
                      fill=C["muted"], font=("DejaVu Sans", 8))

    def refresh(self):
        self.refresh_cards()
        self.root.after(200, self.refresh)

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)

    def close(self):
        if self.stop_event:
            self.stop_event.set()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="ASCC 4-sensor touchscreen dashboard")
    parser.add_argument("--chip", type=int, default=4, help="GPIO chip number (Pi 5 commonly uses 4)")
    parser.add_argument("--demo", action="store_true", help="Animated UI without GPIO hardware")
    args = parser.parse_args()
    root = tk.Tk()
    Dashboard(root, chip_number=args.chip, demo=args.demo)
    root.mainloop()


if __name__ == "__main__":
    main()
