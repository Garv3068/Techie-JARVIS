"""
ui.py  –  J.A.R.V.I.S  Full-HUD Interface
Replaces the single-circle design with a complete JARVIS dashboard:
  • Left panel  : clock/date, storage, power, waste, uptime, network stats
  • Centre      : arc-reactor with concentric spinning rings + face/orb
  • Right panel : quick-link buttons (apps)
  • Top bar     : weather / temperature strip
  • Bottom      : waveform + log + text-input
  • Corners     : CPU / RAM / GPU meters
"""

import os, json, time, math, random, threading, platform
import tkinter as tk
from collections import deque
from PIL import Image, ImageTk, ImageDraw
import sys
from pathlib import Path

# ── optional psutil for real system stats ────────────────────────────────────
try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR   = get_base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE   = CONFIG_DIR / "api_keys.json"

SYSTEM_NAME = "J.A.R.V.I.S"
MODEL_BADGE = "Techie"

# ── colour palette ────────────────────────────────────────────────────────────
C_BG     = "#000000"
C_PRI    = "#00d4ff"
C_MID    = "#007a99"
C_DIM    = "#003344"
C_DIMMER = "#001520"
C_ACC    = "#ff6600"
C_ACC2   = "#ffcc00"
C_TEXT   = "#8ffcff"
C_PANEL  = "#010c10"
C_GREEN  = "#00ff88"
C_RED    = "#ff3333"
C_DARK   = "#00080d"


def _hex_alpha(r, g, b, a):
    """Blend colour onto black at given alpha 0-255."""
    f = a / 255.0
    return f"#{int(r*f):02x}{int(g*f):02x}{int(b*f):02x}"


# ── tiny bar-graph helper ─────────────────────────────────────────────────────
def _bar_color(pct):
    if pct > 80:
        return C_RED
    if pct > 55:
        return C_ACC2
    return C_GREEN


class JarvisUI:
    # ─────────────────────────────────────────────────────────────────────────
    #  Init
    # ─────────────────────────────────────────────────────────────────────────
    def __init__(self, face_path, size=None):
        self.root = tk.Tk()
        self.root.title("J.A.R.V.I.S — Techie")
        self.root.resizable(False, False)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        W  = min(sw, 1280)
        H  = min(sh, 800)
        self.root.geometry(f"{W}x{H}+{(sw-W)//2}+{(sh-H)//2}")
        self.root.configure(bg=C_BG)
        self.W, self.H = W, H

        # ── central reactor geometry ──────────────────────────────────────
        self.FACE_SZ = min(int(H * 0.42), 320)
        self.FCX     = W // 2
        self.FCY     = int(H * 0.10) + self.FACE_SZ // 2 + 30   # push down from header

        # ── animation state ───────────────────────────────────────────────
        self.speaking      = False
        self.scale         = 1.0
        self.target_scale  = 1.0
        self.halo_a        = 60.0
        self.target_halo   = 60.0
        self.last_t        = time.time()
        self.tick          = 0
        self.scan_angle    = 0.0
        self.scan2_angle   = 180.0
        self.rings_spin    = [0.0, 120.0, 240.0]
        self.pulse_r       = [0.0, self.FACE_SZ * 0.26, self.FACE_SZ * 0.52]
        self.status_text   = "INITIALISING"
        self.status_blink  = True

        # ── waveform history ──────────────────────────────────────────────
        self.wave_hist     = [0] * 48

        # ── system-stat history for sparkline ────────────────────────────
        self.cpu_hist      = [0.0] * 30
        self.ram_hist      = [0.0] * 30
        self._stat_tick    = 0

        # ── typing / log ──────────────────────────────────────────────────
        self.typing_queue  = deque()
        self.is_typing     = False
        self._text_command_callback = None

        # ── face / video image ────────────────────────────────────────────
        self._face_pil         = None
        self._has_face         = False
        self._face_scale_cache = None
        self._video_cap        = None
        self._video_fps        = 25.0
        self._video_total      = 0
        self._video_last       = 0.0
        self._video_mask       = None
        self._load_face(face_path)

        # ── canvas ───────────────────────────────────────────────────────
        self.bg = tk.Canvas(self.root, width=W, height=H,
                            bg=C_BG, highlightthickness=0)
        self.bg.place(x=0, y=0)

        # ── log panel ────────────────────────────────────────────────────
        LW   = int(W * 0.50)
        LH   = 90
        LOG_Y = H - LH - 60
        self.log_frame = tk.Frame(self.root, bg=C_PANEL,
                                  highlightbackground=C_MID,
                                  highlightthickness=1)
        self.log_frame.place(x=(W - LW) // 2, y=LOG_Y, width=LW, height=LH)
        self.log_text = tk.Text(self.log_frame, fg=C_TEXT, bg=C_PANEL,
                                insertbackground=C_TEXT, borderwidth=0,
                                wrap="word", font=("Courier", 9), padx=8, pady=4)
        self.log_text.pack(fill="both", expand=True)
        self.log_text.configure(state="disabled")
        self.log_text.tag_config("you", foreground="#e8e8e8")
        self.log_text.tag_config("ai",  foreground=C_PRI)
        self.log_text.tag_config("sys", foreground=C_ACC2)

        # ── text-input bar ───────────────────────────────────────────────
        INPUT_Y = LOG_Y + LH + 4
        self.input_frame = tk.Frame(self.root, bg=C_PANEL,
                                    highlightbackground=C_PRI,
                                    highlightthickness=1)
        self.input_frame.place(x=(W - LW) // 2, y=INPUT_Y, width=LW, height=40)
        self.text_entry = tk.Entry(self.input_frame, fg=C_TEXT, bg="#000d12",
                                   insertbackground=C_PRI, borderwidth=0,
                                   font=("Courier", 10))
        self.text_entry.pack(side="left", fill="both", expand=True, padx=(8, 4), pady=6)
        self.text_entry.bind("<Return>",   self._on_text_submit)
        self.text_entry.bind("<FocusIn>",  self._on_entry_focus_in)
        self.text_entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.send_btn = tk.Button(self.input_frame, text="▸ SEND",
                                  command=self._on_text_submit,
                                  bg=C_DIM, fg=C_PRI, activebackground=C_MID,
                                  font=("Courier", 9, "bold"), borderwidth=0, padx=10)
        self.send_btn.pack(side="right", padx=(4, 6), pady=5)

        hint_y = INPUT_Y + 42
        self.hint_label = tk.Label(self.root,
                                   text="Type a command  ·  Press Enter or ▸ SEND",
                                   fg=C_DIM, bg=C_BG, font=("Courier", 7))
        self.hint_label.place(x=(W - LW) // 2, y=hint_y, width=LW)

        # ── API key setup ─────────────────────────────────────────────────
        self._api_key_ready = self._api_keys_exist()
        if not self._api_key_ready:
            self._show_setup_ui()

        self._animate()
        self.root.protocol("WM_DELETE_WINDOW", lambda: os._exit(0))

    # ─────────────────────────────────────────────────────────────────────────
    #  Text-input helpers
    # ─────────────────────────────────────────────────────────────────────────
    def set_text_command_callback(self, cb):
        self._text_command_callback = cb

    def _on_entry_focus_in(self, _=None):
        self.text_entry.configure(highlightbackground=C_PRI)

    def _on_entry_focus_out(self, _=None):
        self.text_entry.configure(highlightbackground=C_MID)

    def _on_text_submit(self, _=None):
        text = self.text_entry.get().strip()
        if not text:
            return
        self.text_entry.delete(0, tk.END)
        self.write_log(f"You: {text}")
        if self._text_command_callback:
            threading.Thread(target=self._text_command_callback,
                             args=(text,), daemon=True).start()

    # ─────────────────────────────────────────────────────────────────────────
    #  Face / Video loader
    # ─────────────────────────────────────────────────────────────────────────
    def _load_face(self, path):
        """Try to open path as a video first; fall back to static image."""
        import cv2 as _cv2
        self._video_cap   = None
        self._video_frame = 0
        FW = self.FACE_SZ

        # ── try video ────────────────────────────────────────────────────
        try:
            cap = _cv2.VideoCapture(str(path))
            if cap.isOpened():
                self._video_cap   = cap
                self._video_fps   = cap.get(_cv2.CAP_PROP_FPS) or 25.0
                self._video_total = int(cap.get(_cv2.CAP_PROP_FRAME_COUNT))
                self._video_last  = time.time()
                # build circular mask once
                self._video_mask = Image.new("L", (FW, FW), 0)
                ImageDraw.Draw(self._video_mask).ellipse((2, 2, FW-2, FW-2), fill=255)
                self._has_face = True
                self._face_pil = None          # will be filled per-frame
                return
        except Exception:
            pass

        # ── fall back to static image ─────────────────────────────────────
        try:
            img  = Image.open(path).convert("RGBA").resize((FW, FW), Image.LANCZOS)
            mask = Image.new("L", (FW, FW), 0)
            ImageDraw.Draw(mask).ellipse((2, 2, FW-2, FW-2), fill=255)
            img.putalpha(mask)
            self._face_pil = img
            self._has_face = True
        except Exception:
            self._has_face = False

    def _next_video_frame(self):
        """Advance video to the next frame only while speaking; freeze when idle."""
        import cv2 as _cv2
        FW  = self.FACE_SZ
        now = time.time()
        dt  = 1.0 / self._video_fps

        # Only advance frames when JARVIS is speaking
        if self.speaking and now - self._video_last >= dt:
            ret, frame = self._video_cap.read()
            if not ret:
                # loop back
                self._video_cap.set(_cv2.CAP_PROP_POS_FRAMES, 0)
                ret, frame = self._video_cap.read()
            if ret:
                # Convert BGR → RGB, resize, apply circular mask
                frame = _cv2.cvtColor(frame, _cv2.COLOR_BGR2RGB)
                img   = Image.fromarray(frame).resize((FW, FW), Image.BILINEAR).convert("RGBA")
                img.putalpha(self._video_mask)
                self._face_pil   = img
                self._video_last = now
        elif not self.speaking and self._face_pil is None:
            # Load the very first frame as the still image when idle
            self._video_cap.set(_cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame = self._video_cap.read()
            if ret:
                frame = _cv2.cvtColor(frame, _cv2.COLOR_BGR2RGB)
                img   = Image.fromarray(frame).resize((FW, FW), Image.BILINEAR).convert("RGBA")
                img.putalpha(self._video_mask)
                self._face_pil = img
                # Rewind so next speak starts from frame 0
                self._video_cap.set(_cv2.CAP_PROP_POS_FRAMES, 0)

        return self._face_pil

    # ─────────────────────────────────────────────────────────────────────────
    #  Colour util
    # ─────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _ac(r, g, b, a):
        f = a / 255.0
        return f"#{int(r*f):02x}{int(g*f):02x}{int(b*f):02x}"

    # ─────────────────────────────────────────────────────────────────────────
    #  Animation loop
    # ─────────────────────────────────────────────────────────────────────────
    def _animate(self):
        self.tick += 1
        t   = self.tick
        now = time.time()

        # speaking / idle scale & halo targets
        if now - self.last_t > (0.12 if self.speaking else 0.50):
            if self.speaking:
                self.target_scale = random.uniform(1.04, 1.10)
                self.target_halo  = random.uniform(140, 185)
            else:
                self.target_scale = random.uniform(1.001, 1.006)
                self.target_halo  = random.uniform(48, 68)
            self.last_t = now

        sp = 0.35 if self.speaking else 0.16
        self.scale  += (self.target_scale - self.scale)  * sp
        self.halo_a += (self.target_halo  - self.halo_a) * sp

        speeds = [1.2, -0.8, 1.9] if self.speaking else [0.5, -0.3, 0.82]
        for i, spd in enumerate(speeds):
            self.rings_spin[i] = (self.rings_spin[i] + spd) % 360

        self.scan_angle  = (self.scan_angle  + (2.8  if self.speaking else 1.2))  % 360
        self.scan2_angle = (self.scan2_angle + (-1.7 if self.speaking else -0.68)) % 360

        pspd  = 3.8 if self.speaking else 1.8
        limit = self.FACE_SZ * 0.72
        new_p = [r + pspd for r in self.pulse_r if r + pspd < limit]
        if len(new_p) < 3 and random.random() < (0.06 if self.speaking else 0.022):
            new_p.append(0.0)
        self.pulse_r = new_p

        if t % 40 == 0:
            self.status_blink = not self.status_blink

        # waveform update
        if self.speaking:
            self.wave_hist.append(random.randint(4, 22))
        else:
            self.wave_hist.append(int(3 + 2 * math.sin(t * 0.09 + random.uniform(-0.3, 0.3))))
        if len(self.wave_hist) > 48:
            self.wave_hist.pop(0)

        # system stats every ~60 frames
        self._stat_tick += 1
        if self._stat_tick % 60 == 0:
            self._refresh_sys_stats()

        self._draw()
        self.root.after(16, self._animate)

    def _refresh_sys_stats(self):
        if _HAS_PSUTIL:
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
        else:
            # fake gentle drift if psutil absent
            prev_cpu = self.cpu_hist[-1] if self.cpu_hist else 25.0
            prev_ram = self.ram_hist[-1] if self.ram_hist else 40.0
            cpu = max(5, min(95, prev_cpu + random.uniform(-4, 5)))
            ram = max(20, min(85, prev_ram + random.uniform(-1, 1.5)))
        self.cpu_hist.append(cpu)
        if len(self.cpu_hist) > 30:
            self.cpu_hist.pop(0)
        self.ram_hist.append(ram)
        if len(self.ram_hist) > 30:
            self.ram_hist.pop(0)

    # ─────────────────────────────────────────────────────────────────────────
    #  Master draw
    # ─────────────────────────────────────────────────────────────────────────
    def _draw(self):
        c       = self.bg
        W, H    = self.W, self.H
        t       = self.tick

        c.delete("all")

        # ── background grid ───────────────────────────────────────────────
        for x in range(0, W, 44):
            for y in range(0, H, 44):
                c.create_rectangle(x, y, x+1, y+1, fill=C_DIMMER, outline="")

        # ── horizontal scan-line (slow sweep) ────────────────────────────
        scan_y = int((H * 0.85) * ((math.sin(t * 0.005) + 1) / 2)) + 30
        c.create_line(0, scan_y, W, scan_y,
                      fill=self._ac(0, 212, 255, 18), width=2)

        # ── panels ───────────────────────────────────────────────────────
        self._draw_header(c, W, H, t)
        self._draw_left_panel(c, W, H, t)
        self._draw_right_panel(c, W, H, t)
        self._draw_reactor(c, W, H, t)
        self._draw_bottom_strip(c, W, H, t)
        self._draw_corner_stats(c, W, H, t)
        self._draw_footer(c, W, H)

    # ─────────────────────────────────────────────────────────────────────────
    #  Header bar
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_header(self, c, W, H, t):
        HDR = 58
        c.create_rectangle(0, 0, W, HDR, fill=C_DARK, outline="")
        c.create_line(0, HDR, W, HDR, fill=C_MID, width=1)

        # title
        c.create_text(W // 2, 20, text=SYSTEM_NAME,
                      fill=C_PRI, font=("Courier", 17, "bold"))
        c.create_text(W // 2, 40, text="Just A Rather Very Intelligent System",
                      fill=C_MID, font=("Courier", 8))

        # left badge
        c.create_text(14, 28, text=MODEL_BADGE,
                      fill=C_DIM, font=("Courier", 8), anchor="w")

        # right clock
        c.create_text(W - 14, 18, text=time.strftime("%H:%M:%S"),
                      fill=C_PRI, font=("Courier", 15, "bold"), anchor="e")
        c.create_text(W - 14, 38, text=time.strftime("%A  %d %b %Y").upper(),
                      fill=C_MID, font=("Courier", 8), anchor="e")

        # weather strip (static placeholder — replace with real data if desired)
        wx_txt = "◈ ATMOSPHERIC ANALYSIS  ·  FAIR  ·  6°C  ·  HUMIDITY 62%"
        c.create_text(W // 2, HDR + 12, text=wx_txt,
                      fill=self._ac(0, 212, 255, 120), font=("Courier", 7))

    # ─────────────────────────────────────────────────────────────────────────
    #  Left panel
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_left_panel(self, c, W, H, t):
        PW   = int(W * 0.185)
        PH   = int(H * 0.68)
        PX   = 10
        PY   = 70
        pad  = 10

        # panel background
        c.create_rectangle(PX, PY, PX+PW, PY+PH,
                           fill=self._ac(0, 8, 16, 210), outline=C_DIM, width=1)
        c.create_line(PX, PY, PX+PW, PY, fill=C_MID, width=1)

        # section label
        def lbl(text, y, col=C_DIM, fnt=("Courier", 7)):
            c.create_text(PX+pad, y, text=text, fill=col, font=fnt, anchor="w")

        def val(text, y, col=C_TEXT, fnt=("Courier", 9, "bold")):
            c.create_text(PX+PW-pad, y, text=text, fill=col, font=fnt, anchor="e")

        def hbar(x, y, w, h, pct, col=None):
            col = col or _bar_color(pct)
            c.create_rectangle(x, y, x+w, y+h, fill=C_DIMMER, outline=C_DIM)
            filled = max(2, int(w * pct / 100))
            c.create_rectangle(x, y, x+filled, y+h, fill=col, outline="")

        cy = PY + 14

        # ── Clock / date ──────────────────────────────────────────────────
        lbl("◈ SYSTEM TIME", cy, C_MID)
        cy += 14
        c.create_text(PX + PW//2, cy+4,
                      text=time.strftime("%H:%M"),
                      fill=C_PRI, font=("Courier", 20, "bold"), anchor="center")
        cy += 22
        c.create_text(PX + PW//2, cy,
                      text=time.strftime("%A").upper(),
                      fill=C_MID, font=("Courier", 8), anchor="center")
        cy += 13
        c.create_text(PX + PW//2, cy,
                      text=time.strftime("%d %b %Y").upper(),
                      fill=C_DIM, font=("Courier", 7), anchor="center")
        cy += 16

        # separator
        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1)
        cy += 8

        # ── Primary storage ───────────────────────────────────────────────
        lbl("◈ PRIMARY STORAGE", cy, C_MID); cy += 12
        try:
            disk = psutil.disk_usage('/') if _HAS_PSUTIL else None
            if disk:
                total_gb = disk.total / 1e9
                free_gb  = disk.free  / 1e9
                used_pct = disk.percent
            else:
                raise RuntimeError
        except Exception:
            total_gb, free_gb, used_pct = 698, 588, 15

        lbl(f"Full Capacity: {total_gb:.0f} G", cy); cy += 11
        lbl(f"Free Capacity: {free_gb:.0f} G", cy, C_GREEN); cy += 11
        hbar(PX+pad, cy, PW-pad*2, 6, used_pct, C_MID); cy += 14

        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1); cy += 8

        # ── Power ─────────────────────────────────────────────────────────
        lbl("◈ POWER STATUS", cy, C_MID); cy += 12
        try:
            batt = psutil.sensors_battery() if _HAS_PSUTIL else None
            pwr_pct = int(batt.percent) if batt else 100
            ac      = batt.power_plugged if batt else True
            pwr_lbl = "AC LINE" if ac else "BATTERY"
            pwr_col = C_GREEN if ac else C_ACC2
        except Exception:
            pwr_pct, pwr_lbl, pwr_col = 100, "AC LINE", C_GREEN

        c.create_text(PX + PW//2, cy+8,
                      text=f"{pwr_pct}%",
                      fill=pwr_col, font=("Courier", 16, "bold"), anchor="center")
        cy += 18
        lbl(pwr_lbl, cy, pwr_col); cy += 12
        hbar(PX+pad, cy, PW-pad*2, 6, pwr_pct, pwr_col); cy += 14

        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1); cy += 8

        # ── Waste status ──────────────────────────────────────────────────
        lbl("◈ WASTE STATUS", cy, C_MID); cy += 12
        lbl("▸ 0 Files(s)", cy, C_GREEN); cy += 14

        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1); cy += 8

        # ── Uptime ───────────────────────────────────────────────────────
        lbl("◈ UPTIME", cy, C_MID); cy += 12
        try:
            boot  = psutil.boot_time() if _HAS_PSUTIL else time.time() - 3600
            secs  = int(time.time() - boot)
            h, r  = divmod(secs, 3600)
            m, s  = divmod(r, 60)
            upstr = f"{h}h {m}m {s}s"
        except Exception:
            upstr = "N/A"
        lbl(upstr, cy, C_TEXT); cy += 14

        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1); cy += 8

        # ── Network ───────────────────────────────────────────────────────
        lbl("◈ NETWORK", cy, C_MID); cy += 12
        try:
            net  = psutil.net_io_counters() if _HAS_PSUTIL else None
            tx   = f"{net.bytes_sent/1e6:.1f} MB" if net else "-- MB"
            rx   = f"{net.bytes_recv/1e6:.1f} MB" if net else "-- MB"
        except Exception:
            tx, rx = "-- MB", "-- MB"
        lbl(f"↑ TX: {tx}", cy); cy += 11
        lbl(f"↓ RX: {rx}", cy, C_GREEN); cy += 14

        # panel border corners
        for bx, by, dx, dy in [(PX, PY, 1, 1), (PX+PW, PY, -1, 1),
                                (PX, PY+PH, 1, -1), (PX+PW, PY+PH, -1, -1)]:
            c.create_line(bx, by, bx+dx*14, by, fill=C_PRI, width=2)
            c.create_line(bx, by, bx, by+dy*14, fill=C_PRI, width=2)

    # ─────────────────────────────────────────────────────────────────────────
    #  Right panel  (quick links / apps)
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_right_panel(self, c, W, H, t):
        PW  = int(W * 0.165)
        PH  = int(H * 0.68)
        PX  = W - PW - 10
        PY  = 70
        pad = 10

        c.create_rectangle(PX, PY, PX+PW, PY+PH,
                           fill=self._ac(0, 8, 16, 210), outline=C_DIM, width=1)
        c.create_line(PX, PY, PX+PW, PY, fill=C_MID, width=1)

        cy = PY + 12

        def lbl(text, y, col=C_MID, fnt=("Courier", 7)):
            c.create_text(PX+pad, y, text=text, fill=col, font=fnt, anchor="w")

        # ── folder links ─────────────────────────────────────────────────
        lbl("◈ FOLDER LINKS", cy, C_MID); cy += 14
        folders = ["Images", "Documents", "Downloads", "Videos", "Music", "Desktop"]
        for f in folders:
            blink = (self.tick // 30) % 2 == 0
            dot   = self._ac(0, 212, 255, 200 if blink else 130)
            c.create_oval(PX+pad, cy-4, PX+pad+8, cy+4, fill=dot, outline="")
            c.create_text(PX+pad+14, cy, text=f,
                          fill=C_TEXT, font=("Courier", 9), anchor="w")
            cy += 16

        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1); cy += 10

        # ── primary apps ─────────────────────────────────────────────────
        lbl("◈ PRIMARY APPS", cy, C_MID); cy += 14
        apps = ["Chrome", "Spotify", "VS Code", "Telegram",
                "WhatsApp", "Discord", "Notion", "Terminal"]
        for app in apps:
            blink = (self.tick // 45) % 2 == 0
            dot   = self._ac(255, 100, 0, 200 if blink else 110)
            c.create_oval(PX+pad, cy-4, PX+pad+8, cy+4, fill=dot, outline="")
            c.create_text(PX+pad+14, cy, text=app,
                          fill=C_TEXT, font=("Courier", 9), anchor="w")
            cy += 16

        c.create_line(PX+pad, cy, PX+PW-pad, cy, fill=C_DIM, width=1); cy += 10

        # ── status indicators ────────────────────────────────────────────
        lbl("◈ SYSTEMS", cy, C_MID); cy += 14
        systems = [
            ("VOICE ENGINE",  C_GREEN),
            ("MEMORY CORE",   C_GREEN),
            ("TOOL AGENT",    C_GREEN),
            ("NET UPLINK",    C_GREEN if _HAS_PSUTIL else C_ACC2),
        ]
        for name, col in systems:
            pulse = math.sin(t * 0.05) > 0
            dot   = col if pulse else self._ac(0, 200, 100, 80)
            c.create_oval(PX+pad, cy-4, PX+pad+8, cy+4, fill=dot, outline="")
            c.create_text(PX+pad+14, cy, text=name,
                          fill=col, font=("Courier", 7), anchor="w")
            cy += 14

        # panel corners
        for bx, by, dx, dy in [(PX, PY, 1, 1), (PX+PW, PY, -1, 1),
                                (PX, PY+PH, 1, -1), (PX+PW, PY+PH, -1, -1)]:
            c.create_line(bx, by, bx+dx*14, by, fill=C_PRI, width=2)
            c.create_line(bx, by, bx, by+dy*14, fill=C_PRI, width=2)

    # ─────────────────────────────────────────────────────────────────────────
    #  Central arc reactor
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_reactor(self, c, W, H, t):
        FCX  = self.FCX
        FCY  = self.FCY
        FW   = self.FACE_SZ

        # ── halo glow rings ───────────────────────────────────────────────
        for r in range(int(FW * 0.58), int(FW * 0.30), -20):
            frac = 1.0 - (r - FW*0.30) / (FW*0.28)
            ga   = max(0, min(255, int(self.halo_a * 0.08 * frac)))
            c.create_oval(FCX-r, FCY-r, FCX+r, FCY+r,
                          outline=self._ac(0, 212, 255, ga), width=2)

        # ── pulse rings ───────────────────────────────────────────────────
        for pr in self.pulse_r:
            pa = max(0, int(210 * (1.0 - pr / (FW * 0.72))))
            r  = int(pr)
            c.create_oval(FCX-r, FCY-r, FCX+r, FCY+r,
                          outline=self._ac(0, 212, 255, pa), width=2)

        # ── spinning segmented rings ──────────────────────────────────────
        ring_defs = [
            (0.50, 3, 120, 80),
            (0.41, 2,  80, 58),
            (0.33, 1,  55, 42),
        ]
        for idx, (r_frac, w_ring, arc_l, gap) in enumerate(ring_defs):
            rr     = int(FW * r_frac)
            base_a = self.rings_spin[idx]
            a_val  = max(0, min(255, int(self.halo_a * (1.0 - idx * 0.18))))
            col    = self._ac(0, 212, 255, a_val)
            segs   = 360 // (arc_l + gap)
            for s in range(segs):
                start = (base_a + s * (arc_l + gap)) % 360
                c.create_arc(FCX-rr, FCY-rr, FCX+rr, FCY+rr,
                             start=start, extent=arc_l,
                             outline=col, width=w_ring, style="arc")

        # ── scan arcs ─────────────────────────────────────────────────────
        sr      = int(FW * 0.52)
        scan_a  = min(255, int(self.halo_a * 1.4))
        arc_ext = 72 if self.speaking else 44
        c.create_arc(FCX-sr, FCY-sr, FCX+sr, FCY+sr,
                     start=self.scan_angle, extent=arc_ext,
                     outline=self._ac(0, 212, 255, scan_a), width=3, style="arc")
        c.create_arc(FCX-sr, FCY-sr, FCX+sr, FCY+sr,
                     start=self.scan2_angle, extent=arc_ext,
                     outline=self._ac(255, 100, 0, scan_a // 2), width=2, style="arc")

        # ── outer tick marks ─────────────────────────────────────────────
        t_out = int(FW * 0.530)
        t_in  = int(FW * 0.505)
        a_mk  = self._ac(0, 212, 255, 150)
        for deg in range(0, 360, 6):
            rad = math.radians(deg)
            inn = t_in if deg % 30 == 0 else t_in + 6
            c.create_line(FCX + t_out * math.cos(rad), FCY - t_out * math.sin(rad),
                          FCX + inn  * math.cos(rad), FCY - inn  * math.sin(rad),
                          fill=a_mk, width=1)

        # ── crosshair ────────────────────────────────────────────────────
        ch_r = int(FW * 0.55)
        gap  = int(FW * 0.17)
        ch_a = self._ac(0, 212, 255, int(self.halo_a * 0.50))
        for x1, y1, x2, y2 in [
                (FCX-ch_r, FCY, FCX-gap, FCY), (FCX+gap, FCY, FCX+ch_r, FCY),
                (FCX, FCY-ch_r, FCX, FCY-gap), (FCX, FCY+gap, FCX, FCY+ch_r)]:
            c.create_line(x1, y1, x2, y2, fill=ch_a, width=1)

        # ── corner brackets ───────────────────────────────────────────────
        blen = 24
        bc   = self._ac(0, 212, 255, 200)
        hl = FCX - int(FW*0.56); hr = FCX + int(FW*0.56)
        ht = FCY - int(FW*0.56); hb = FCY + int(FW*0.56)
        for bx, by, sdx, sdy in [(hl, ht, 1, 1), (hr, ht, -1, 1),
                                   (hl, hb, 1, -1), (hr, hb, -1, -1)]:
            c.create_line(bx, by, bx+sdx*blen, by, fill=bc, width=2)
            c.create_line(bx, by, bx, by+sdy*blen, fill=bc, width=2)

        # ── inner decorative circles ──────────────────────────────────────
        for frac, a_mul in [(0.22, 1.0), (0.16, 0.6), (0.10, 0.35)]:
            r2 = int(FW * frac)
            ga = max(0, min(255, int(self.halo_a * a_mul)))
            c.create_oval(FCX-r2, FCY-r2, FCX+r2, FCY+r2,
                          outline=self._ac(0, 212, 255, ga), width=2)

        # ── face / orb ───────────────────────────────────────────────────
        if self._has_face:
            # advance video (no-op if path was a static image)
            if self._video_cap is not None:
                pil_frame = self._next_video_frame()
            else:
                pil_frame = self._face_pil

            if pil_frame is not None:
                fw = int(FW * self.scale * 0.82)
                # For video we always resize every frame; for static use cache
                if self._video_cap is not None:
                    scaled = pil_frame.resize((fw, fw), Image.BILINEAR)
                    tk_img = ImageTk.PhotoImage(scaled)
                    self._face_scale_cache = (self.scale, tk_img)
                elif (self._face_scale_cache is None or
                        abs(self._face_scale_cache[0] - self.scale) > 0.004):
                    scaled = pil_frame.resize((fw, fw), Image.BILINEAR)
                    tk_img = ImageTk.PhotoImage(scaled)
                    self._face_scale_cache = (self.scale, tk_img)
                c.create_image(FCX, FCY, image=self._face_scale_cache[1])
        else:
            orb_r = int(FW * 0.24 * self.scale)
            for i in range(7, 0, -1):
                r2   = int(orb_r * i / 7)
                frac = i / 7
                ga   = max(0, min(255, int(self.halo_a * 1.1 * frac)))
                c.create_oval(FCX-r2, FCY-r2, FCX+r2, FCY+r2,
                              fill=self._ac(0, int(65*frac), int(120*frac), ga),
                              outline="")
            c.create_text(FCX, FCY, text=SYSTEM_NAME,
                          fill=self._ac(0, 212, 255, min(255, int(self.halo_a*2))),
                          font=("Courier", 12, "bold"))

        # ── radial data lines (JARVIS-style outward spokes) ───────────────
        spoke_angles = [45, 135, 225, 315]
        for ang in spoke_angles:
            rad   = math.radians(ang)
            r1    = int(FW * 0.56)
            r2    = int(FW * 0.80)
            sa    = self._ac(0, 212, 255, 60)
            c.create_line(FCX + r1*math.cos(rad), FCY - r1*math.sin(rad),
                          FCX + r2*math.cos(rad), FCY - r2*math.sin(rad),
                          fill=sa, width=1, dash=(4, 4))

        # ── status text + waveform below reactor ─────────────────────────
        sy = FCY + int(FW * 0.56) + 18
        if self.speaking:
            stat, sc = "● SPEAKING", C_ACC
        else:
            sym  = "●" if self.status_blink else "○"
            stat, sc = f"{sym} {self.status_text}", C_PRI
        c.create_text(W // 2, sy, text=stat,
                      fill=sc, font=("Courier", 10, "bold"))

    # ─────────────────────────────────────────────────────────────────────────
    #  Bottom strip  (waveform + connecting lines)
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_bottom_strip(self, c, W, H, t):
        # waveform above log
        LW   = int(W * 0.50)
        LH   = 90
        LOG_Y = H - LH - 60
        WY   = LOG_Y - 30

        N    = len(self.wave_hist)
        bw   = LW // N
        BH   = 22
        wx0  = (W - LW) // 2
        for i, h in enumerate(self.wave_hist):
            col = C_PRI if h > BH * 0.6 else C_MID
            bx  = wx0 + i * bw
            c.create_rectangle(bx, WY+BH-h, bx+bw-1, WY+BH,
                               fill=col if self.speaking else C_DIM, outline="")

        # horizontal connector lines from reactor bottom to log
        line_col = self._ac(0, 212, 255, 40)
        cy_r   = self.FCY + int(self.FACE_SZ * 0.56) + 36
        c.create_line(W//2, cy_r, W//2, WY, fill=line_col, width=1, dash=(6, 6))

    # ─────────────────────────────────────────────────────────────────────────
    #  Corner CPU/RAM meters
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_corner_stats(self, c, W, H, t):
        cpu  = self.cpu_hist[-1] if self.cpu_hist else 0
        ram  = self.ram_hist[-1] if self.ram_hist else 0

        # top-right corner box
        BX, BY = W - 200, 65
        BW, BH_box = 190, 100

        c.create_rectangle(BX, BY, BX+BW, BY+BH_box,
                           fill=self._ac(0, 8, 16, 200), outline=C_DIM)
        c.create_text(BX+8, BY+10, text="SYSTEM METRICS",
                      fill=C_DIM, font=("Courier", 7), anchor="w")

        # CPU bar
        c.create_text(BX+8, BY+24, text=f"CPU  {cpu:.0f}%",
                      fill=_bar_color(cpu), font=("Courier", 8), anchor="w")
        bw = BW - 16
        c.create_rectangle(BX+8, BY+34, BX+8+bw, BY+42, fill=C_DIMMER, outline=C_DIM)
        c.create_rectangle(BX+8, BY+34, BX+8+int(bw*cpu/100), BY+42,
                           fill=_bar_color(cpu), outline="")

        # RAM bar
        c.create_text(BX+8, BY+50, text=f"RAM  {ram:.0f}%",
                      fill=_bar_color(ram), font=("Courier", 8), anchor="w")
        c.create_rectangle(BX+8, BY+60, BX+8+bw, BY+68, fill=C_DIMMER, outline=C_DIM)
        c.create_rectangle(BX+8, BY+60, BX+8+int(bw*ram/100), BY+68,
                           fill=_bar_color(ram), outline="")

        # sparkline CPU
        sh = 20; sw = bw
        pts = self.cpu_hist
        if len(pts) > 1:
            step = sw / (len(pts)-1)
            coords = []
            for i, v in enumerate(pts):
                coords.extend([BX+8 + i*step,
                               BY+90 - sh * v/100])
            if len(coords) >= 4:
                c.create_line(*coords, fill=self._ac(0, 212, 255, 120),
                              width=1, smooth=True)

    # ─────────────────────────────────────────────────────────────────────────
    #  Footer
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_footer(self, c, W, H):
        c.create_rectangle(0, H-24, W, H, fill=C_DARK, outline="")
        c.create_line(0, H-24, W, H-24, fill=C_DIM, width=1)
        c.create_text(W//2, H-12, fill=C_DIM, font=("Courier", 7),
                      text="FatihMakes Industries  ·  CLASSIFIED  ·  Techie  ·  JARVIS DISPLAY SYSTEM")

    # ─────────────────────────────────────────────────────────────────────────
    #  Log writer
    # ─────────────────────────────────────────────────────────────────────────
    def write_log(self, text: str):
        self.typing_queue.append(text)
        tl = text.lower()
        self.status_text = ("PROCESSING" if tl.startswith("you:")
                            else "RESPONDING" if tl.startswith("ai:")
                            else self.status_text)
        if not self.is_typing:
            self._start_typing()

    def _start_typing(self):
        if not self.typing_queue:
            self.is_typing = False
            if not self.speaking:
                self.status_text = "ONLINE"
            return
        self.is_typing = True
        text = self.typing_queue.popleft()
        tl   = text.lower()
        tag  = "you" if tl.startswith("you:") else "ai" if tl.startswith("ai:") else "sys"
        self.log_text.configure(state="normal")
        self._type_char(text, 0, tag)

    def _type_char(self, text, i, tag):
        if i < len(text):
            self.log_text.insert(tk.END, text[i], tag)
            self.log_text.see(tk.END)
            self.root.after(8, self._type_char, text, i+1, tag)
        else:
            self.log_text.insert(tk.END, "\n")
            self.log_text.configure(state="disabled")
            self.root.after(25, self._start_typing)

    # ─────────────────────────────────────────────────────────────────────────
    #  Speaking state
    # ─────────────────────────────────────────────────────────────────────────
    def start_speaking(self):
        self.speaking    = True
        self.status_text = "SPEAKING"

    def stop_speaking(self):
        self.speaking    = False
        self.status_text = "ONLINE"
        # Rewind video so next reply starts from the beginning
        if self._video_cap is not None:
            import cv2 as _cv2
            self._video_cap.set(_cv2.CAP_PROP_POS_FRAMES, 0)
            self._face_pil = None   # force still-frame refresh on next draw

    # ─────────────────────────────────────────────────────────────────────────
    #  API key setup
    # ─────────────────────────────────────────────────────────────────────────
    def _api_keys_exist(self):
        return API_FILE.exists()

    def wait_for_api_key(self):
        while not self._api_key_ready:
            time.sleep(0.1)

    def _show_setup_ui(self):
        self.setup_frame = tk.Frame(self.root, bg="#00080d",
                                    highlightbackground=C_PRI,
                                    highlightthickness=1)
        self.setup_frame.place(relx=0.5, rely=0.5, anchor="center")
        tk.Label(self.setup_frame, text="◈ INITIALISATION REQUIRED",
                 fg=C_PRI, bg="#00080d", font=("Courier", 13, "bold")).pack(pady=(18, 4))
        tk.Label(self.setup_frame,
                 text="Enter your Gemini API key to boot J.A.R.V.I.S.",
                 fg=C_MID, bg="#00080d", font=("Courier", 9)).pack(pady=(0, 10))
        tk.Label(self.setup_frame, text="GEMINI API KEY",
                 fg=C_DIM, bg="#00080d", font=("Courier", 9)).pack(pady=(8, 2))
        self.gemini_entry = tk.Entry(self.setup_frame, width=52,
                                     fg=C_TEXT, bg="#000d12",
                                     insertbackground=C_TEXT, borderwidth=0,
                                     font=("Courier", 10), show="*")
        self.gemini_entry.pack(pady=(0, 4))
        tk.Button(self.setup_frame, text="▸ INITIALISE SYSTEMS",
                  command=self._save_api_keys, bg=C_BG, fg=C_PRI,
                  activebackground="#003344", font=("Courier", 10),
                  borderwidth=0, pady=8).pack(pady=14)

    def _save_api_keys(self):
        gemini = self.gemini_entry.get().strip()
        if not gemini:
            return
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(API_FILE, "w", encoding="utf-8") as f:
            json.dump({"gemini_api_key": gemini}, f, indent=4)
        self.setup_frame.destroy()
        self._api_key_ready = True
        self.status_text    = "ONLINE"
        self.write_log("SYS: Systems initialised. JARVIS online.")