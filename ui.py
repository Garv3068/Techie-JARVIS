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

import os, json, time, math, random, threading
import tkinter as tk
from collections import deque
from datetime import datetime, timedelta
from PIL import Image, ImageTk, ImageDraw, ImageGrab
import io
import sys
from pathlib import Path
from tkinter import filedialog

from vision.engine import prepare_image, VisionError as _VisionError

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    _DND_OK = True
except Exception:
    _DND_OK = False

# ── Techie Vision — upload / paste / drop configuration ─────────────────────
VISION_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}

VISION_QUICK_ACTIONS = (
    ("🔍 Explain More", "Explain your analysis of the image in more detail."),
    ("📝 Extract Text", "Extract and transcribe all text visible in the image."),
    ("🧠 Solve This",   "Solve the problem shown in the image, step by step."),
    ("📋 Summarize",    "Summarize the image content concisely."),
)

from memory.conversation_manager import (
    new_conversation,
    get_active,
    set_active,
    record_turn as store_conversation_turn,
    list_conversations,
    search_conversations,
    load_conversation,
    rename_conversation,
    delete_conversation,
    load_ui_state,
    save_ui_state,
)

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

# ── conversation sidebar palette ────────────────────────────────────────────
C_SB_BG     = "#020a10"      # near-black glass panel
C_SB_ROW    = "#021219"      # conversation row
C_SB_HOVER  = "#03202a"      # row hover
C_SB_ACTIVE = "#062734"      # active conversation
C_SB_TEXT   = "#9fe9f5"      # row text
C_SB_DIM    = "#0d5468"      # section headers / timestamps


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


# ── conversation-sidebar helpers ────────────────────────────────────────────
def _blend_hex(c1, c2, f):
    """Blend two #rrggbb colours (f=0 → c1, f=1 → c2)."""
    a = [int(c1[i:i+2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i+2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(x + (y - x) * f):02x}" for x, y in zip(a, b))


def _time_group(updated_at: str) -> str:
    """ChatGPT-style time grouping for conversation list sections."""
    try:
        dt = datetime.fromisoformat(updated_at)
    except Exception:
        return "OLDER"
    today = datetime.now()
    if dt.date() == today.date():
        return "TODAY"
    if dt.date() == (today.date() - timedelta(days=1)):
        return "YESTERDAY"
    days = (today - dt).days
    if days <= 7:
        return "PREVIOUS 7 DAYS"
    if days <= 30:
        return "PREVIOUS 30 DAYS"
    return "OLDER"


def _row_time(updated_at: str) -> str:
    """Small per-row timestamp: clock time today, short date otherwise."""
    try:
        dt = datetime.fromisoformat(updated_at)
    except Exception:
        return ""
    if dt.date() == datetime.now().date():
        return dt.strftime("%I:%M %p").lstrip("0").lower()
    return dt.strftime("%d %b")


# ─────────────────────────────────────────────────────────────────────────────
#  Conversation sidebar — “JARVIS memory console”
# ─────────────────────────────────────────────────────────────────────────────
Conv = None   # forward ref (set below) — kept so the class reads top-down


class ConversationSidebar(tk.Frame):
    """
    Left rail of conversations: search, grouped list, per-row ⋮ menu,
    inline rename, delete confirmation, empty state. Animated collapse
    down to a narrow icon rail. A tk.Frame (real widgets) so rows can
    hover, scroll and animate cheaply even with hundreds of chats.
    """

    def __init__(self, master, ui: "JarvisUI", **kw):
        super().__init__(master, bg=C_SB_BG, highlightthickness=0, **kw)
        self.ui    = ui
        self._rows = []                    # [(cid, row_frame, title_lbl, time_lbl)]
        self._anim_job = None
        self._build()

    # ── construction ──────────────────────────────────────────────────
    def _build(self):
        # This frame's children are laid out with pack(), not grid(), so
        # grid_propagate(False) here had no effect — the frame kept
        # auto-resizing to fit its packed children's requested width
        # (e.g. the search box's placeholder text), overriding the width=
        # set on it later and desyncing every layout calculation that
        # assumes the sidebar is SB_W/RAIL_W pixels wide (including
        # _position_chat_frame). pack_propagate(False) is the one that
        # actually locks the frame to its configured width/height.
        self.pack_propagate(False)

        # header: ⚡ TECHIE-JARVIS + toggle
        head = tk.Frame(self, bg=C_SB_BG)
        head.pack(fill="x", padx=12, pady=(12, 6))
        self.title_lbl = tk.Label(head, text="⚡ TECHIE-JARVIS", fg=C_PRI,
                                  bg=C_SB_BG, font=("Courier", 10, "bold"))
        self.title_lbl.pack(side="left")
        self.toggle_btn = tk.Label(head, text="«", fg=C_SB_DIM, bg=C_SB_BG,
                                   font=("Courier", 11, "bold"), cursor="hand2")
        self.toggle_btn.pack(side="right")
        self.toggle_btn.bind("<Button-1>", lambda e: self.ui.toggle_sidebar())

        # + New Conversation
        self.new_btn = tk.Label(
            self, text="＋  New Conversation", anchor="w",
            fg=C_PRI, bg=C_SB_ROW, font=("Courier", 10, "bold"),
            padx=10, pady=7, cursor="hand2")
        self.new_btn.pack(fill="x", padx=10, pady=(4, 6))
        self.new_btn.bind("<Button-1>", lambda e: self.ui._on_new_conversation())
        self.new_btn.bind("<Enter>", lambda e: self.new_btn.configure(
            bg=C_SB_HOVER, highlightbackground=C_PRI, highlightthickness=1))
        self.new_btn.bind("<Leave>", lambda e: self.new_btn.configure(
            bg=C_SB_ROW, highlightthickness=0))

        # search
        sbox = tk.Frame(self, bg=C_SB_ROW,
                        highlightbackground=C_SB_DIM, highlightthickness=1)
        sbox.pack(fill="x", padx=10, pady=(0, 8))
        tk.Label(sbox, text="🔍", fg=C_SB_DIM, bg=C_SB_ROW,
                 font=("Courier", 9)).pack(side="left", padx=(7, 3))
        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(
            sbox, textvariable=self.search_var,
            fg=C_SB_TEXT, bg=C_SB_ROW, insertbackground=C_PRI,
            borderwidth=0, font=("Courier", 9))
        self.search_entry.pack(side="left", fill="x", expand=True, pady=5, padx=(0, 6))
        self.search_entry.insert(0, "Search conversations")
        self.search_entry.configure(fg=C_SB_DIM)
        self.search_clear = tk.Label(sbox, text="✕", fg=C_SB_DIM, bg=C_SB_ROW,
                                     font=("Courier", 9), cursor="hand2")
        self.search_entry.bind("<FocusIn>",  self._search_focus_in)
        self.search_entry.bind("<FocusOut>", self._search_focus_out)
        self.search_entry.bind("<Escape>",   lambda e: self._clear_search())
        self.search_clear.bind("<Button-1>", lambda e: self._clear_search())
        # register the trace LAST — it fires on every insert(), incl. the
        # placeholder above, and _on_search_changed touches self.search_clear
        self.search_var.trace_add("write", self._on_search_changed)

        # scrollable conversation list
        outer = tk.Frame(self, bg=C_SB_BG)
        outer.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 4))
        self.list_canvas = tk.Canvas(outer, bg=C_SB_BG, highlightthickness=0,
                                     bd=0)
        self.scrollbar = tk.Scrollbar(outer, orient="vertical",
                                      command=self.list_canvas.yview,
                                      width=8)
        self.list_inner = tk.Frame(self.list_canvas, bg=C_SB_BG)
        self.list_inner.bind("<Configure>", lambda e: self.list_canvas.configure(
            scrollregion=self.list_canvas.bbox("all")))
        self._list_win = self.list_canvas.create_window(
            (0, 0), window=self.list_inner, anchor="nw")
        self.list_canvas.bind("<Configure>", lambda e: self.list_canvas.itemconfigure(
            self._list_win, width=e.width))
        self.list_canvas.configure(yscrollcommand=self._on_scrollbar)
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.list_canvas.bind_all("<Button-4>", self._on_mousewheel)
        self.list_canvas.bind_all("<Button-5>", self._on_mousewheel)

        # footer: status + collapse (visible when expanded)
        self.footer = tk.Frame(self, bg=C_SB_BG)
        self.footer.pack(fill="x", side="bottom")
        tk.Frame(self.footer, bg=C_SB_DIM, height=1).pack(fill="x", padx=12, pady=4)
        frow = tk.Frame(self.footer, bg=C_SB_BG)
        frow.pack(fill="x", padx=12, pady=(0, 10))
        tk.Label(frow, text="⚙", fg=C_SB_DIM, bg=C_SB_BG,
                 font=("Courier", 9)).pack(side="left")
        dot = tk.Label(frow, text="● JARVIS Online", fg=C_GREEN, bg=C_SB_BG,
                       font=("Courier", 8))
        dot.pack(side="left", padx=(8, 0))

        # rail (visible when collapsed)
        self.rail = tk.Frame(self, bg=C_SB_BG)
        for glyph, cmd, tip in (("＋", self.ui._on_new_conversation, "New (Ctrl+N)"),
                                ("🔍", self.ui._focus_search,       "Search (Ctrl+K)"),
                                ("»", self.ui.toggle_sidebar,       "Expand sidebar")):
            b = tk.Label(self.rail, text=glyph, fg=C_SB_TEXT, bg=C_SB_BG,
                         font=("Courier", 11), cursor="hand2", pady=6)
            b.pack(pady=(8, 0))
            b.bind("<Button-1>", lambda e, c=cmd: c())

    def _on_scrollbar(self, first, last):
        self.scrollbar.set(first, last)

    def _on_mousewheel(self, event):
        if self.winfo_containing(event.x_root, event.y_root) is None:
            return
        widget = event.widget
        while widget is not None and widget is not self.list_canvas:
            widget = widget.master
        if widget is self.list_canvas:
            delta = -1 if getattr(event, "delta", 0) > 0 or event.num == 4 else 1
            self.list_canvas.yview_scroll(delta * 3, "units")

    # ── search ────────────────────────────────────────────────────────
    def _search_focus_in(self, _=None):
        if self.search_var.get() == "Search conversations":
            self.search_entry.delete(0, tk.END)
            self.search_entry.configure(fg=C_SB_TEXT)

    def _search_focus_out(self, _=None):
        if not self.search_var.get():
            self.search_entry.insert(0, "Search conversations")
            self.search_entry.configure(fg=C_SB_DIM)

    def _on_search_changed(self, *_):
        q = self.search_var.get().strip()
        if q and q != "Search conversations":
            self.search_clear.pack(side="right", padx=(0, 6))
        else:
            self.search_clear.pack_forget()
        self.ui._refresh_sidebar()

    def _clear_search(self):
        self.search_var.set("")
        self.search_entry.delete(0, tk.END)
        self.search_entry.insert(0, "Search conversations")
        self.search_entry.configure(fg=C_SB_DIM)
        try:
            self.search_clear.pack_forget()
        except tk.TclError:
            pass
        self.ui._refresh_sidebar()

    def _query(self) -> str:
        q = self.search_var.get().strip()
        return "" if q == "Search conversations" else q

    def focus_search(self):
        self.ui.ensure_sidebar_expanded()
        self.search_entry.focus_set()
        self.search_entry.select_range(0, tk.END)

    # ── list rendering ────────────────────────────────────────────────
    def refresh(self, metas: list, active_cid: str, grouped: dict):
        """Rebuild the conversation list from metadata (cheap — no messages)."""
        for w in self.list_inner.winfo_children():
            w.destroy()
        self._rows.clear()
        query = self._query()

        if not metas:
            self._render_empty(query)
            return

        for section in ("PINNED", "TODAY", "YESTERDAY", "PREVIOUS 7 DAYS",
                        "PREVIOUS 30 DAYS", "OLDER"):
            items = grouped.get(section, [])
            if not items:
                continue
            tk.Label(self.list_inner,
                     text=("◈ PINNED" if section == "PINNED" else section),
                     fg=C_SB_DIM, bg=C_SB_BG, font=("Courier", 7, "bold"),
                     anchor="w").pack(fill="x", padx=4, pady=(8, 2))
            for m in items:
                self._add_row(m, active_cid)

        self.list_canvas.yview_moveto(0.0)

    def _render_empty(self, query: str):
        box = tk.Frame(self.list_inner, bg=C_SB_BG)
        box.pack(fill="x", pady=36)
        if query:
            tk.Label(box, text="◈ NO CONVERSATIONS FOUND",
                     fg=C_SB_DIM, bg=C_SB_BG,
                     font=("Courier", 8, "bold")).pack()
            tk.Label(box, text="Try a different keyword",
                     fg=C_SB_DIM, bg=C_SB_BG,
                     font=("Courier", 7)).pack(pady=(3, 10))
            btn = tk.Label(box, text="✕  CLEAR SEARCH", fg=C_PRI, bg=C_SB_ROW,
                           font=("Courier", 8), padx=10, pady=5, cursor="hand2")
            btn.pack()
            btn.bind("<Button-1>", lambda e: self._clear_search())
        else:
            tk.Label(box, text="◈ NO PREVIOUS MISSIONS",
                     fg=C_SB_DIM, bg=C_SB_BG,
                     font=("Courier", 8, "bold")).pack()
            tk.Label(box, text="Your conversations with\nJARVIS will appear here.",
                     fg=C_SB_DIM, bg=C_SB_BG, justify="center",
                     font=("Courier", 7)).pack(pady=(4, 12))
            btn = tk.Label(box, text="＋  Start your first conversation",
                           fg=C_PRI, bg=C_SB_ROW,
                           font=("Courier", 8), padx=10, pady=5, cursor="hand2")
            btn.pack()
            btn.bind("<Button-1>", lambda e: self.ui._on_new_conversation())

    def _add_row(self, m: dict, active_cid: str):
        cid    = m["id"]
        active = (cid == active_cid)
        bg     = C_SB_ACTIVE if active else C_SB_ROW
        row = tk.Frame(self.list_inner, bg=bg,
                       highlightbackground=(C_PRI if active else "#03222c"),
                       highlightthickness=1 if active else 1)
        row.pack(fill="x", pady=2)

        tcol = C_PRI if active else C_SB_TEXT
        top  = tk.Frame(row, bg=bg)
        top.pack(fill="x", padx=8, pady=(5, 0))
        title = tk.Label(top, text=(m["title"] or "Untitled")[:38],
                         fg=tcol, bg=bg, anchor="w", font=("Courier", 9))
        title.pack(side="left", fill="x", expand=True)
        menu_lbl = tk.Label(top, text="⋮", fg=C_SB_DIM, bg=bg,
                            font=("Courier", 10, "bold"), cursor="hand2")
        menu_lbl.pack(side="right")
        time_lbl = tk.Label(row, text=_row_time(m.get("updated_at", "")),
                            fg=C_SB_DIM, bg=bg, anchor="w",
                            font=("Courier", 7))
        time_lbl.pack(fill="x", padx=8, pady=(0, 5))

        # fade-in on creation (new conversation / switch polish)
        try:
            row.configure(bg=_blend_hex(C_SB_BG, bg, 0.0))
            title.configure(fg=_blend_hex(C_SB_BG, tcol, 0.0))
            self._fade_in(row, title, bg, tcol, 0.0)
        except Exception:
            pass

        for w in (row, title, time_lbl):
            w.bind("<Button-1>", lambda e, c=cid: self.ui._open_conversation(c))
            w.bind("<Enter>", lambda e, r=row, t=title, tl=time_lbl, b=bg, c=tcol:
                   self._hover(r, t, tl, b, c, True, active))
            w.bind("<Leave>", lambda e, r=row, t=title, tl=time_lbl, b=bg, c=tcol:
                   self._hover(r, t, tl, b, c, False, active))
        menu_lbl.bind("<Button-1>",
                      lambda e, c=cid, lbl=menu_lbl: self._row_menu(lbl, c))
        self._rows.append((cid, row, title, time_lbl))

    def _fade_in(self, row, title, bg, tcol, f):
        try:
            if not row.winfo_exists():          # list was rebuilt mid-fade
                return
            if f >= 1.0:
                row.configure(bg=bg)
                title.configure(fg=tcol)
                return
            row.configure(bg=_blend_hex(C_SB_BG, bg, f))
            title.configure(fg=_blend_hex(C_SB_BG, tcol, f))
            self.after(30, lambda: self._fade_in(row, title, bg, tcol, f + 0.25))
        except tk.TclError:
            pass

    def _hover(self, row, title, time_lbl, bg, tcol, entering, active):
        if active:
            return
        if entering:
            self.ui.bg.configure(cursor="hand2")
            row.configure(bg=C_SB_HOVER)
            title.configure(fg="#c9f6ff")
            try:
                menu = [w for w in row.winfo_children()
                        if isinstance(w, tk.Frame)][0]
                for w in menu.winfo_children():
                    if isinstance(w, tk.Label) and w.cget("text") == "⋮":
                        w.configure(fg=C_PRI)
            except Exception:
                pass
        else:
            self.ui.bg.configure(cursor="")
            row.configure(bg=bg)
            title.configure(fg=tcol)

    # ── row menu: rename / delete ─────────────────────────────────────
    def _row_menu(self, anchor_lbl, cid):
        menu = tk.Menu(self, tearoff=0, bg="#04121a", fg=C_SB_TEXT,
                       activebackground=C_SB_ACTIVE, activeforeground=C_PRI,
                       font=("Courier", 9), bd=0)
        menu.add_command(label="✎  Rename",
                         command=lambda: self._start_rename(cid))
        menu.add_command(label="🗑  Delete",
                         command=lambda: self.ui._confirm_delete(cid))
        try:
            menu.tk_popup(anchor_lbl.winfo_rootx(),
                          anchor_lbl.winfo_rooty() + anchor_lbl.winfo_height())
        finally:
            menu.grab_release()

    def _start_rename(self, cid):
        for rcid, row, title, _tl in self._rows:
            if rcid != cid:
                continue
            current = title.cget("text")
            ent = tk.Entry(row, fg=C_PRI, bg="#001822", insertbackground=C_PRI,
                           borderwidth=0, font=("Courier", 9))
            ent.insert(0, current)
            ent.configure(highlightthickness=1, highlightbackground=C_PRI,
                          highlightcolor=C_PRI)
            title.pack_forget()
            ent.pack(fill="x", expand=True, padx=0, pady=(5, 0), side="left")
            ent.focus_set()
            ent.icursor(tk.END)
            ent.select_range(0, tk.END)

            def commit(e=None, ent=ent, row=row, title=title, c=cid):
                val = ent.get().strip()
                ent.destroy()
                title.pack(side="left", fill="x", expand=True)
                if val and val != current:
                    self.ui._rename_conversation(c, val)

            def cancel(e=None, ent=ent, row=row, title=title):
                ent.destroy()
                title.pack(side="left", fill="x", expand=True)

            ent.bind("<Return>",   commit)
            ent.bind("<Escape>",   cancel)
            ent.bind("<FocusOut>", commit)
            break

    # ── collapse animation ────────────────────────────────────────────
    def animate_to(self, target_w: int, on_done=None):
        if self._anim_job:
            self.after_cancel(self._anim_job)
            self._anim_job = None
        cur = self.winfo_width()
        self._anim_step(cur, target_w, on_done)

    def _anim_step(self, cur, target, on_done):
        if abs(target - cur) <= 6:
            self.configure(width=target)
            if on_done:
                on_done()
            return
        nxt = cur + (target - cur) * 0.3
        self.configure(width=int(nxt))
        self._anim_job = self.after(16, lambda: self._anim_step(nxt, target, on_done))


USER_NAME = "Garv"   # shown in the HUD greeting


class _AvatarProcess:
    """Techie HUD: 3D VRM avatar + chat in one pywebview window
    (avatar/avatar_window.py), run as a child process and bridged over
    stdin/stdout JSON lines. If pywebview is missing or the HUD fails to
    load, the classic Tk window simply stays visible."""
    def __init__(self, ui):
        self.ui = ui
        self.proc = None
        self.ready = False
        self._lock = threading.Lock()

    def start(self):
        script = BASE_DIR / "avatar" / "avatar_window.py"
        if not script.exists():
            return
        try:
            import importlib.util, subprocess
            if importlib.util.find_spec("webview") is None:
                print("[Techie] 3D HUD disabled: run  pip install pywebview")
                return
            self.proc = subprocess.Popen(
                [sys.executable, str(script)], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)
        except Exception as e:
            print(f"[Techie] 3D HUD failed to start: {e}")
            self.proc = None
            return
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()
        threading.Thread(target=self._stats, daemon=True).start()
        self.send({"t": "name", "v": USER_NAME})

    # ── Techie → HUD ─────────────────────────────────────────────────────
    def send(self, obj):
        try:
            if self.proc and self.proc.poll() is None:
                with self._lock:
                    self.proc.stdin.write(json.dumps(obj) + "\n")   # ASCII-safe
                    self.proc.stdin.flush()
        except Exception:
            pass

    def log(self, text):
        tl = text.lower()
        if tl.startswith("you:"):
            who, body = "user", text[4:]
        elif tl.startswith("jarvis:"):
            who, body = "ai", text[7:]
        else:
            who, body = "sys", text
        self.send({"t": "log", "who": who, "text": body.strip(),
                   "time": datetime.now().strftime("%H:%M")})

    def _stats(self):
        try:
            import psutil
        except Exception:
            return
        while self.proc and self.proc.poll() is None:
            self.send({"t": "stats", "cpu": int(psutil.cpu_percent(None)),
                       "ram": int(psutil.virtual_memory().percent)})
            time.sleep(2)

    # ── HUD → Techie ─────────────────────────────────────────────────────
    def _read_out(self):
        for line in self.proc.stdout:
            if not line.startswith("@@"):
                continue
            try:
                m = json.loads(line[2:])
            except Exception:
                continue
            cmd = m.get("cmd")
            if cmd == "text":
                self.ui.root.after(0, self.ui.submit_text, str(m.get("text", "")))
            elif cmd == "classic":
                self.ui.root.after(0, self.ui.toggle_classic)
            elif cmd == "ready":
                self.ready = True
                self.ui.root.after(0, self.ui.hide_classic_if_ready)

    def _watch(self):
        self.proc.wait()
        # HUD closed: if the classic window is hidden, nothing is left → quit
        try:
            if self.ui.root.state() == "withdrawn":
                os._exit(0)
        except Exception:
            pass

    def close(self):
        try:
            if self.proc:
                self.proc.stdin.write("quit\n"); self.proc.stdin.flush()
                self.proc.terminate()
        except Exception:
            pass


class _PetProcess:
    """Desktop pet (avatar/desktop_pet.py). Optional: needs PyQt6-WebEngine."""
    def __init__(self, ui):
        self.ui = ui
        self.proc = None

    def start(self):
        try:
            import importlib.util, subprocess
            if importlib.util.find_spec("PyQt6") is None:
                print("[Techie] Pet disabled: run  pip install PyQt6 PyQt6-WebEngine")
                return
            self.proc = subprocess.Popen(
                [sys.executable, str(BASE_DIR / "avatar" / "desktop_pet.py")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True, encoding="utf-8", bufsize=1)
            threading.Thread(target=self._read_out, daemon=True).start()
        except Exception as e:
            print(f"[Techie] Pet failed to start: {e}")

    def _read_out(self):
        for line in self.proc.stdout:
            if line.startswith("@@") and "open_chat" in line:
                self.ui.root.after(0, self.ui.show_chat)

    def send(self, obj):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.stdin.write(json.dumps(obj) + "\n")
                self.proc.stdin.flush()
        except Exception:
            pass

    def close(self):
        self.send_line("quit")

    def send_line(self, line):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.stdin.write(line + "\n")
                self.proc.stdin.flush()
        except Exception:
            pass


class JarvisUI:
    # ─────────────────────────────────────────────────────────────────────────
    #  Init
    # ─────────────────────────────────────────────────────────────────────────
    def __init__(self, face_path, size=None):
        self.root = (TkinterDnD.Tk() if _DND_OK else tk.Tk())
        self.root.title("J.A.R.V.I.S — Techie")
        self.root.minsize(980, 640)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        W  = min(sw, 1280)
        H  = min(sh, 800)
        self.root.geometry(f"{W}x{H}+{(sw-W)//2}+{(sh-H)//2}")
        self.root.configure(bg=C_BG)
        self.W, self.H = W, H

        # ── central reactor geometry ──────────────────────────────────────
        # Compact header band: the face is a small avatar inside the chat
        # column — the conversation area gets most of the vertical space.
        self.FACE_SZ = 96
        self.FCX     = W // 2
        self.FCY     = self._core_cy()   # re-computed in _relayout()
        self.CORE_H  = self.FACE_SZ + 44        # reactor band height
        self.CHAT_PAD = 150                     # side gutter → pure black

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

        # ── Techie Vision state ───────────────────────────────────────────
        self._vision_command_callback = None
        self._attached             = None      # {bytes, mime, filename}
        self._analyzing            = False
        self._last_vision_question = ""
        self._thumb_ref            = None
        self._vision_anim_job      = None

        # ── face / video image ────────────────────────────────────────────
        self._face_pil         = None
        self._has_face         = False
        self._face_scale_cache = None
        self._video_cap        = None
        self._video_fps        = 25.0
        self._video_total      = 0
        self._video_last       = 0.0
        self._video_mask       = None
        self._core_avatar_img  = None
        self._load_face(face_path)

        # ── 3D HUD (avatar + chat) — optional ─────────────────────────────
        self.avatar = _AvatarProcess(self)

        # ── canvas HUD (painted under the widgets) ───────────────────────
        self.bg = tk.Canvas(self.root, width=W, height=H,
                            bg=C_BG, highlightthickness=0)
        self.bg.place(x=0, y=0)

        self._face_scale_cache = None

        # ── chat column: core band · scrollable conversation · composer ──
        self.chat_frame = tk.Frame(self.root, bg=C_BG)
        self.chat_frame.place(x=0, y=0, relwidth=1.0, relheight=1.0)  # repositioned once sidebar exists

        core_band = tk.Frame(self.chat_frame, bg=C_BG, height=self.CORE_H)
        core_band.pack(fill="x", side="top")
        core_band.pack_propagate(False)      # fixed height band

        # ── JARVIS core avatar (compact — sits in its own band) ─────────
        # NOTE: this used to be created as an independent widget placed
        # directly on `root` at absolute coordinates. Because core_band
        # (an opaque frame) is created afterwards and sits in the exact
        # same screen region, it stacked on top and hid the avatar
        # completely. Making it a real child of core_band, centered with
        # place(), keeps it anchored to the band it's meant to sit in and
        # guarantees it renders above core_band's background.
        self.core_avatar = tk.Canvas(
            core_band, width=self.FACE_SZ, height=self.FACE_SZ,
            bg=C_BG, highlightthickness=0, bd=0)
        self.core_avatar.place(relx=0.5, rely=0.5, anchor="center")
        self._draw_avatar_into_core()

        # ── composer: own row of layout space (never overlays the chat) ──
        composer = tk.Frame(self.chat_frame, bg=C_BG)
        composer.pack(fill="x", side="bottom", pady=(0, 4))

        self.input_frame = tk.Frame(composer, bg=C_PANEL,
                                    highlightbackground=C_PRI,
                                    highlightthickness=1)
        self.input_frame.pack(fill="x", padx=24, pady=(6, 0))

        self.attach_btn = tk.Button(self.input_frame, text="🖼",
                                    command=self._attach_image,
                                    bg=C_DIM, fg=C_PRI, activebackground=C_MID,
                                    font=("Courier", 11, "bold"),
                                    borderwidth=0, padx=8, pady=3,
                                    cursor="hand2")
        self.attach_btn.pack(side="left", padx=(6, 2), pady=5)
        self.attach_btn.bind("<Enter>", lambda e: self.hint_label.configure(
            text="🖼 Attach an image — or paste a screenshot with Ctrl+V"))
        self.attach_btn.bind("<Leave>", lambda e: self.hint_label.configure(
            text="Type a command  ·  Press Enter or ▸ SEND"))

        self.text_entry = tk.Entry(self.input_frame, fg=C_TEXT, bg="#000d12",
                                   insertbackground=C_PRI, borderwidth=0,
                                   font=("Courier", 10))
        self.text_entry.pack(side="left", fill="both", expand=True, padx=(8, 4), pady=6)
        self.text_entry.bind("<Return>",   self._on_text_submit)
        self.text_entry.bind("<FocusIn>",  self._on_entry_focus_in)
        self.text_entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.text_entry.bind("<Control-v>", self._on_vision_paste)
        self.text_entry.bind("<Control-V>", self._on_vision_paste)
        self.send_btn = tk.Button(self.input_frame, text="▸ SEND",
                                  command=self._on_text_submit,
                                  bg=C_DIM, fg=C_PRI, activebackground=C_MID,
                                  font=("Courier", 9, "bold"), borderwidth=0, padx=10)
        self.send_btn.pack(side="right", padx=(4, 6), pady=5)

        self.hint_label = tk.Label(composer, text="Type a command  ·  Press Enter or ▸ SEND",
                                   fg=C_DIM, bg=C_BG, font=("Courier", 7))
        self.hint_label.pack(fill="x", padx=24, pady=(2, 0))

        # ── Techie Vision strip: sits ABOVE the composer in normal flow ──
        self.vision_bar = tk.Frame(composer, bg=C_BG)
        self.vision_preview = tk.Frame(self.vision_bar, bg=C_PANEL,
                                       highlightbackground=C_MID,
                                       highlightthickness=1)
        self.thumb_lbl  = tk.Label(self.vision_preview, bg=C_PANEL)
        self.thumb_name = tk.Label(self.vision_preview, text="", fg=C_SB_TEXT,
                                   bg=C_PANEL, font=("Courier", 9))
        self.thumb_rm   = tk.Label(self.vision_preview, text=" ✕ remove ",
                                   fg=C_RED, bg=C_PANEL,
                                   font=("Courier", 8, "bold"), cursor="hand2")
        self.thumb_rm.bind("<Button-1>", lambda e: self._clear_attached())
        for w in (self.thumb_lbl, self.thumb_name, self.thumb_rm):
            w.pack(side="left", padx=(6, 2), pady=6)

        self.vision_state = tk.Label(self.vision_bar, text="", fg=C_PRI,
                                     bg=C_BG, font=("Courier", 9))
        self.vision_quick = tk.Frame(self.vision_bar, bg=C_BG)
        # hidden until something needs to show — _show_vision_bar()

        conv_outer = tk.Frame(self.chat_frame, bg=C_BG)
        conv_outer.pack(fill="both", expand=True)   # takes ALL remaining space
        self.chat = tk.Text(
            conv_outer, wrap="word", borderwidth=0, highlightthickness=0,
            bg=C_BG, fg=C_TEXT, insertbackground=C_TEXT, padx=24, pady=10,
            font=("Courier", 10), spacing1=2, spacing3=2,
            state="disabled", takefocus=0, cursor="arrow")
        chat_sb = tk.Scrollbar(conv_outer, command=self.chat.yview, width=8)
        self.chat.configure(yscrollcommand=chat_sb.set)
        chat_sb.pack(side="right", fill="y", padx=(0, 2))
        self.chat.pack(side="left", fill="both", expand=True)
        # Flex safety: the scrollable child itself never shrinks below 0.
        self.chat.pack_propagate(False)
        self._stick_to_bottom = True
        self._hold_job = None
        self.chat.bind("<Configure>", self._on_chat_configure)
        self.chat.bind("<MouseWheel>", self._on_chat_wheel)
        self.chat.bind("<Button-4>", self._on_chat_wheel)
        self.chat.bind("<Button-5>", self._on_chat_wheel)
        self.chat.bind("<Button-1>", lambda e: self.text_entry.focus_set())
        self.chat.bind("<Key>", lambda e: "break")   # read-only, ignore typing
        self.chat.tag_configure("you",       foreground="#e8e8e8")
        self.chat.tag_configure("ai",        foreground=C_PRI)
        self.chat.tag_configure("sys",       foreground=C_ACC2)
        self.chat.tag_configure("align",     lmargin2=14)
        self.chat.tag_configure("wrap",      wrap="word")
        self.chat.tag_configure("userchip",  foreground="#e8e8e8",
                                font=("Courier", 8, "bold"),
                                background="#04161e")
        self.chat.tag_configure("aichip",    foreground=C_PRI,
                                font=("Courier", 8, "bold"),
                                background="#03202c")
        self.chat.tag_configure("chipsp",   foreground=C_BG)
        self.chat.tag_configure("stamp",     foreground=C_SB_DIM,
                                font=("Courier", 7))

        # “Scroll to latest” — appears only after the user scrolls up
        self.scroll_btn = tk.Label(
            self.chat_frame, text="▼ SCROLL TO LATEST",
            bg="#02222c", fg=C_PRI, font=("Courier", 8, "bold"),
            padx=12, pady=5, cursor="hand2",
            highlightbackground=C_MID, highlightthickness=1)
        self.scroll_btn.bind("<Button-1>", lambda e: self._jump_to_latest())

        # ── conversation sidebar (JARVIS memory console) ─────────────────
        self._log_gen            = 0                # bumps on every log re-render
        self._conv_dirty         = True
        self._conv_last_refresh  = 0.0
        self._search_query       = ""
        self._renaming_cid       = None
        self._active_title       = ""
        self._conversation_change_callback = None
        self._sidebar_anim_job   = None
        self._sidebar_expanded   = bool(load_ui_state().get("sidebar_expanded", True))
        self.SB_W                = min(282, max(220, int(W * 0.24)))
        self.RAIL_W              = 46
        self._pending_live       = []                 # lines queued while browsing
        self._live_log           = deque(maxlen=200)  # mirror of live log lines
        self._build_sidebar()

        # drag & drop (only when tkinterdnd2 is installed)
        if _DND_OK:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_dnd_drop)
            self.root.dnd_bind("<<DropEnter>>",
                               lambda e: self.hint_label.configure(
                                   text="Drop image to analyze with Techie"))
            self.root.dnd_bind("<<DropLeave>>",
                               lambda e: self.hint_label.configure(
                                   text="Type a command  ·  Press Enter or ▸ SEND"))
            self.input_frame.drop_target_register(DND_FILES)
            self.input_frame.dnd_bind("<<Drop>>", self._on_dnd_drop)

        # ── restore last conversation + keyboard shortcuts ───────────────
        self._refresh_sidebar()
        self._render_active_conversation()
        self.root.bind_all("<Control-n>", lambda e: self._on_new_conversation())
        self.root.bind_all("<Control-N>", lambda e: self._on_new_conversation())
        self.root.bind_all("<Control-k>", lambda e: self._focus_search())
        self.root.bind_all("<Control-K>", lambda e: self._focus_search())
        self.root.bind_all("<Escape>",    self._on_global_escape)

        # ── API key setup ─────────────────────────────────────────────────
        self._api_key_ready = self._api_keys_exist()
        if not self._api_key_ready:
            self._show_setup_ui()

        self.avatar.start()
        self.pet = _PetProcess(self)
        self.pet.start()
        self.root.bind("<Configure>", self._relayout)
        self._animate()
        self.root.protocol("WM_DELETE_WINDOW", lambda: (self.pet.close(), self.avatar.close(), os._exit(0)))

    def _core_cy(self):
        """Vertical centre of the reactor band (below the 58px header)."""
        return 58 + 22 + (self.FACE_SZ // 2) + 6

    def _relayout(self, event=None):
        """Keep canvas HUD + core avatar aligned with the live window size.
        The root's <Configure> fires for both user resizes and sidebar
        animation steps, so the layout never drifts out of sync."""
        if event is not None and event.widget is not self.root:
            return
        w = max(1, self.root.winfo_width())
        h = max(1, self.root.winfo_height())
        if (w, h) == (self.W, self.H):
            return
        self.W, self.H = w, h
        self.FCX = w // 2
        self.FCY = self._core_cy()
        self.bg.configure(width=w, height=h)
        self.core_avatar.configure(width=self.FACE_SZ, height=self.FACE_SZ)
        self._draw_avatar_into_core()
        self._position_chat_frame()

    def _position_chat_frame(self):
        """Keep the chat column offset to the right of the sidebar, using
        its CURRENT (possibly mid-animation) width, so the sidebar never
        overlaps and clips the chat text."""
        sb_w = self.sidebar.winfo_width() if hasattr(self, "sidebar") else 0
        w    = max(1, self.W - sb_w)
        # NOTE: the very first place() call on chat_frame (in __init__) used
        # relwidth=1.0/relheight=1.0. tk's place() geometry manager KEEPS any
        # option not explicitly passed in a later call, and when both -width
        # and -relwidth (or -height/-relheight) are set, it ADDS them
        # together (width + relwidth*master_width) rather than replacing.
        # Without resetting relwidth/relheight to 0 here, chat_frame balloons
        # to width + 1.0*W and height + 1.0*H — e.g. 2156x1600 inside an
        # 1280x800 window — which shoves the composer (input box) far below
        # the visible window. Always pin relwidth/relheight to 0 so the
        # explicit pixel width/height is the only thing that applies.
        self.chat_frame.place(x=sb_w, y=0, width=w, height=self.H,
                               relwidth=0, relheight=0)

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
        att  = self._attached
        if not text and not att:
            return
        self.text_entry.delete(0, tk.END)
        if att:
            # ── image + question → Techie Vision pipeline ────────────────
            img = att
            self._attached     = None
            self._thumb_ref    = None
            self.vision_preview.pack_forget()
            self._last_vision_question = text
            self.write_log(f"You: 🖼️ {img['filename']}"
                           + (f" — {text}" if text else ""))
            if self._vision_command_callback:
                self.set_vision_state("analyzing")
                threading.Thread(
                    target=self._vision_command_callback,
                    args=(text, img["bytes"], img["mime"], img["filename"]),
                    daemon=True).start()
            else:
                self._flash_vision_error("Vision engine is not ready yet.")
            return
        self.write_log(f"You: {text}")
        if self._text_command_callback:
            threading.Thread(target=self._text_command_callback,
                             args=(text,), daemon=True).start()

    # ─────────────────────────────────────────────────────────────────────────
    #  Techie Vision — attach / paste / drop / analyze
    # ─────────────────────────────────────────────────────────────────────────
    def set_vision_command_callback(self, cb):
        """main.py registers the image-analysis handler here."""
        self._vision_command_callback = cb

    def _attach_image(self):
        """Open a file dialog and attach the chosen image."""
        if self._analyzing:
            return
        path = filedialog.askopenfilename(
            title="Attach image for Techie Vision",
            filetypes=[("Images", "*.jpg *.jpeg *.png *.webp *.bmp"),
                       ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
        except Exception as e:
            self._flash_vision_error(f"Could not read file: {e}")
            return
        self._attach_image_bytes(data, Path(path).name)

    def _attach_image_bytes(self, data, filename):
        """Validate + compress, then show the preview. Fails gracefully."""
        try:
            jpeg, mime = prepare_image(data, filename)
        except _VisionError as e:
            self._flash_vision_error(e.message)
            return
        except Exception as e:
            self._flash_vision_error(f"Could not process image: {e}")
            return
        self._attached = {"bytes": jpeg, "mime": mime, "filename": filename}
        self._hide_quick_actions()
        try:
            img = Image.open(io.BytesIO(jpeg))
            img.thumbnail((52, 52))
            self._thumb_ref = ImageTk.PhotoImage(img)
        except Exception:
            self._thumb_ref = None
        self.thumb_lbl.configure(image=self._thumb_ref)
        self.thumb_name.configure(text=f"🖼️ {filename}")
        self._show_vision_bar()
        self.vision_preview.pack(fill="x")
        self.set_vision_state("attached")
        self.hint_label.configure(
            text=f"🖼️ {filename} attached  ·  type a question and press Enter")

    def _clear_attached(self):
        self._attached  = None
        self._thumb_ref = None
        self.vision_preview.pack_forget()
        if self.status_text == "VISION ACTIVE":
            self.status_text = "ONLINE"
        # nothing else left showing in the strip (quick actions/state are
        # only populated during/after analysis) — fold it away so the
        # composer slides back down and the chat regains the space
        self._hide_vision_bar()
        self.hint_label.configure(text="Type a command  ·  Press Enter or ▸ SEND")

    def _on_vision_paste(self, event=None):
        """Ctrl+V: if the clipboard holds an image, attach it instead of pasting."""
        if self._analyzing:
            return
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            return None
        if clip is None:
            return None                     # let normal text paste proceed
        if isinstance(clip, list):          # files copied in Explorer
            for p in clip:
                if Path(str(p)).suffix.lower() in VISION_EXTS:
                    try:
                        with open(p, "rb") as f:
                            self._attach_image_bytes(f.read(), Path(p).name)
                    except Exception:
                        continue
                    return "break"
            return None
        if hasattr(clip, "save"):           # PIL Image (screenshot copy)
            buf = io.BytesIO()
            try:
                clip.save(buf, format="PNG")
            except Exception:
                return None
            self._attach_image_bytes(buf.getvalue(), "clipboard.png")
            return "break"
        return None

    def _on_dnd_drop(self, event):
        """Drag & drop handler for image files (tkinterdnd2)."""
        raw = str(getattr(event, "data", "") or "")
        if not raw:
            return
        path = raw.strip()
        if path.startswith("{") and "} {" in path:
            path = path.split("} {")[0].strip("{")
        path = path.strip("{}")
        if Path(path).suffix.lower() not in VISION_EXTS:
            self._flash_vision_error(
                "That doesn't look like an image — drop a JPG, PNG or WEBP.")
            return
        try:
            with open(path, "rb") as f:
                self._attach_image_bytes(f.read(), Path(path).name)
        except Exception as e:
            self._flash_vision_error(f"Could not read dropped file: {e}")

    # ── vision state machine: IDLE → ATTACHED → ANALYZING → DONE/ERROR ──
    def set_vision_state(self, state):
        """state: attached | analyzing | complete  (error via show_vision_error)"""
        self._cancel_vision_anim()
        if state == "analyzing":
            self._analyzing = True
            self.status_text = "ANALYZING"
            self._show_vision_bar()
            self.vision_preview.pack_forget()
            self.vision_quick.pack_forget()
            self.vision_state.configure(text="👁️ Techie is analyzing the image",
                                        fg=C_PRI)
            self.vision_state.pack(anchor="w", pady=(10, 0))
            self._vision_dots = 0
            self._vision_anim_job = self.root.after(300, self._vision_dot_tick)
        elif state == "attached":
            self.status_text = "VISION ACTIVE"
        elif state == "complete":
            self._analyzing = False
            self.status_text = "ANALYSIS COMPLETE"
            self._show_vision_bar()
            self.vision_state.configure(text="✓ Analysis complete", fg=C_GREEN)
            self.vision_state.pack(anchor="w", pady=(10, 0))
            self.root.after(1400, self._complete_transition)

    def _vision_dot_tick(self):
        if not self._analyzing:
            return
        self._vision_dots = (self._vision_dots + 1) % 4
        dots = "." * self._vision_dots
        self.vision_state.configure(text="👁️ Techie is analyzing the image" + dots)
        self._vision_anim_job = self.root.after(300, self._vision_dot_tick)

    def _cancel_vision_anim(self):
        job = getattr(self, "_vision_anim_job", None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
            self._vision_anim_job = None

    def _complete_transition(self):
        if self._analyzing:
            return
        try:
            self.vision_state.pack_forget()
        except Exception:
            pass
        if self.status_text == "ANALYSIS COMPLETE":
            self.status_text = "ONLINE"
        self.show_quick_actions()

    def show_quick_actions(self):
        """Contextual follow-ups that re-run analysis with the same image."""
        self._show_vision_bar()
        for w in self.vision_quick.winfo_children():
            w.destroy()
        for label, prompt in VISION_QUICK_ACTIONS:
            b = tk.Button(self.vision_quick, text=label,
                          command=lambda p=prompt: self._quick_action(p),
                          bg=C_DIM, fg=C_PRI, activebackground=C_MID,
                          font=("Courier", 8, "bold"), borderwidth=0,
                          padx=8, pady=3, cursor="hand2")
            b.pack(side="left", padx=(0, 6))
        self.vision_quick.pack(anchor="w", pady=(8, 0))

    def _quick_action(self, prompt):
        if self._analyzing:
            return
        self._hide_vision_bar()
        self._last_vision_question = prompt
        self.write_log(f"You: {prompt}")
        self.set_vision_state("analyzing")
        threading.Thread(target=self._vision_command_callback,
                         args=(prompt, None, None, None), daemon=True).start()

    def _retry_vision(self):
        if self._vision_command_callback and self._last_vision_question is not None:
            self._hide_vision_bar()
            self.set_vision_state("analyzing")
            threading.Thread(target=self._vision_command_callback,
                             args=(self._last_vision_question, None, None, None),
                             daemon=True).start()

    def show_vision_error(self, message):
        """Analysis failure — friendly message + Retry / Dismiss."""
        self._cancel_vision_anim()
        self._analyzing = False
        self.status_text = "VISION ERROR"
        self._show_vision_bar()
        self.vision_preview.pack_forget()
        self.vision_quick.pack_forget()
        self.vision_state.configure(text=f"⚠️ {message}", fg=C_RED)
        self.vision_state.pack(anchor="w", pady=(10, 0))
        for w in self.vision_quick.winfo_children():
            w.destroy()
        rb = tk.Button(self.vision_quick, text="↻ RETRY",
                       command=self._retry_vision,
                       bg=C_DIM, fg=C_PRI, activebackground=C_MID,
                       font=("Courier", 9, "bold"), borderwidth=0,
                       padx=10, pady=3, cursor="hand2")
        rb.pack(side="left", padx=(0, 6))
        db = tk.Button(self.vision_quick, text="✕ DISMISS",
                       command=self._hide_vision_bar,
                       bg=C_DIM, fg=C_SB_DIM, activebackground=C_MID,
                       font=("Courier", 9), borderwidth=0,
                       padx=8, pady=3, cursor="hand2")
        db.pack(side="left")
        self.vision_quick.pack(anchor="w", pady=(8, 0))

    def _flash_vision_error(self, message):
        """Transient attach-time error (no retry needed)."""
        self._cancel_vision_anim()
        self._analyzing = False
        self._show_vision_bar()
        self.vision_preview.pack_forget()
        self.vision_quick.pack_forget()
        self.vision_state.configure(text=f"⚠️ {message}", fg=C_RED)
        self.vision_state.pack(anchor="w", pady=(10, 0))
        self.root.after(3500, self._hide_vision_bar)

    def _hide_quick_actions(self):
        try:
            self.vision_quick.pack_forget()
        except Exception:
            pass

    def _hide_vision_bar(self):
        self._cancel_vision_anim()
        self._analyzing = False
        if self.status_text in ("VISION ERROR", "ANALYSIS COMPLETE",
                                "VISION ACTIVE", "ANALYZING"):
            self.status_text = "ONLINE"
        for w in (self.vision_preview, self.vision_state, self.vision_quick):
            try:
                w.pack_forget()
            except Exception:
                pass
        self.vision_bar.pack_forget()
        self.hint_label.configure(text="Type a command  ·  Press Enter or ▸ SEND")

    def _show_vision_bar(self):
        """Show the vision strip in normal flow directly above the composer.
        Idempotent — safe to call even if it's already visible."""
        self.vision_bar.pack(fill="x", side="top",
                             before=self.input_frame, padx=24)

    # ─────────────────────────────────────────────────────────────────────────
    #  Face / Video loader
    # ─────────────────────────────────────────────────────────────────────────
    def _load_face(self, path):
        """Try to open path as a video first; fall back to static image."""
        self._video_cap   = None
        self._video_frame = 0
        FW = self.FACE_SZ

        # Resolve path: if given path doesn't exist, search next to script
        p = Path(str(path)) if path else None
        if p is None or not p.exists():
            for candidate_name in ["JARVIS_FACE.mp4", "face.mp4", "jarvis_face.mp4"]:
                candidate = BASE_DIR / candidate_name
                if candidate.exists():
                    p = candidate
                    print(f"[JARVIS] Video found at: {p}")
                    break
            else:
                print(f"[JARVIS] WARNING: '{path}' not found, also checked {BASE_DIR}")
                p = Path(str(path)) if path else Path("")
        else:
            print(f"[JARVIS] Loading face from: {p}")

        # Skip the video path entirely for known static-image extensions.
        # cv2.VideoCapture can sometimes report isOpened()==True on an image
        # file (via a non-ffmpeg backend) while still failing to decode any
        # actual frame, which left the face blank instead of falling back
        # to a static image.
        IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
        is_image_ext = p.suffix.lower() in IMAGE_EXTS

        # Try video (skip entirely for known static-image extensions)
        if not is_image_ext:
            try:
                import cv2 as _cv2
                cap = _cv2.VideoCapture(str(p))
                if cap.isOpened():
                    fps    = cap.get(_cv2.CAP_PROP_FPS) or 25.0
                    frames = int(cap.get(_cv2.CAP_PROP_FRAME_COUNT))
                    print(f"[JARVIS] Video opened OK — {frames} frames @ {fps:.1f} fps")
                    self._video_cap   = cap
                    self._video_fps   = fps
                    self._video_total = frames
                    self._video_last  = time.time()
                    self._has_face = True
                    self._face_pil = None
                    return
                else:
                    print(f"[JARVIS] cv2 could not open: {p}")
            except ImportError:
                print("[JARVIS] ERROR: opencv-python not installed. Run: pip install opencv-python")
            except Exception as e:
                print(f"[JARVIS] Video load error: {e}")

        # Fall back to static image
        try:
            img  = Image.open(p).convert("RGBA").resize((FW, FW), Image.LANCZOS)
            mask = Image.new("L", (FW, FW), 0)
            ImageDraw.Draw(mask).ellipse((2, 2, FW-2, FW-2), fill=255)
            img.putalpha(mask)
            self._face_pil = img
            self._has_face = True
            print(f"[JARVIS] Loaded as static image: {p}")
        except Exception as ex:
            print(f"[JARVIS] Static image load also failed: {ex}")
            self._has_face = False

    def _next_video_frame(self):
        """Advance video every frame continuously; loop when finished."""
        import cv2 as _cv2
        now = time.time()
        dt  = 1.0 / self._video_fps

        # Always advance frames at the video's native FPS
        if now - self._video_last >= dt:
            ret, frame = self._video_cap.read()
            if not ret:
                # loop back to beginning
                self._video_cap.set(_cv2.CAP_PROP_POS_FRAMES, 0)
                ret, frame = self._video_cap.read()
            if ret:
                # Convert BGR → RGB, resize to fill center area (keep aspect ratio)
                frame = _cv2.cvtColor(frame, _cv2.COLOR_BGR2RGB)
                img   = Image.fromarray(frame).convert("RGB")
                self._face_pil   = img
                self._video_last = now

        return self._face_pil

    # ─────────────────────────────────────────────────────────────────────────
    #  Compact core-avatar canvas (chat-header band)
    # ─────────────────────────────────────────────────────────────────────────
    def _draw_avatar_into_core(self):
        """Render the current face/video frame into the small circular
        core_avatar canvas that sits in the chat header band."""
        canvas = getattr(self, "core_avatar", None)
        if canvas is None or not getattr(self, "_has_face", False):
            return

        FW = self.FACE_SZ
        if self._video_cap is not None:
            pil_frame = self._next_video_frame()
        else:
            pil_frame = self._face_pil

        if pil_frame is None:
            return

        if self._video_cap is not None:
            vw, vh  = pil_frame.size
            scale_f = max(FW / vw, FW / vh)
            tw, th  = int(vw * scale_f), int(vh * scale_f)
            scaled  = pil_frame.resize((tw, th), Image.BILINEAR)
            ox, oy  = (tw - FW) // 2, (th - FW) // 2
            scaled  = scaled.crop((ox, oy, ox + FW, oy + FW)).convert("RGBA")
            if self._video_mask is None or self._video_mask.size != (FW, FW):
                mask = Image.new("L", (FW, FW), 0)
                ImageDraw.Draw(mask).ellipse((2, 2, FW - 2, FW - 2), fill=255)
                self._video_mask = mask
            scaled.putalpha(self._video_mask)
        else:
            scaled = (pil_frame if pil_frame.size == (FW, FW)
                      else pil_frame.resize((FW, FW), Image.LANCZOS))

        tk_img = ImageTk.PhotoImage(scaled)
        self._core_avatar_img = tk_img   # keep a reference — avoid GC
        canvas.delete("all")
        canvas.create_image(FW // 2, FW // 2, image=tk_img)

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
        self._draw_avatar_into_core()
        self._on_sidebar_tick()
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

        # ── panels (left system panel yields to the sidebar when open) ───
        sb_w = self.sidebar.winfo_width() if hasattr(self, "sidebar") else 0
        self._draw_header(c, W, H, t)
        if sb_w < self.RAIL_W + 60:          # sidebar expanded → its footer
            self._draw_left_panel(c, W, H, t) # carries the system readouts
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
        sb_w = self.sidebar.winfo_width() if hasattr(self, "sidebar") else 0
        PX   = sb_w + 8 if sb_w > 2 else 10   # sit beside the sidebar rail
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

        # ── active conversation (mirrors the sidebar selection) ──────────
        lbl("◈ ACTIVE CONVERSATION", cy, C_MID); cy += 14
        c.create_text(PX+pad, cy,
                      text=("▸ " + (self._active_title or "New Conversation"))[:32],
                      fill=C_PRI, font=("Courier", 8), anchor="w")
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
            ("GESTURE CTRL",  C_ACC2),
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

        # ── face / video — draw FIRST so HUD rings overlay on top ────────
        if self._has_face:
            if self._video_cap is not None:
                pil_frame = self._next_video_frame()
            else:
                pil_frame = self._face_pil

            if pil_frame is not None:
                if self._video_cap is not None and self._sidebar_expanded:
                    # Sidebar open: show the video as a circular avatar,
                    # same footprint as the static-image circle.
                    CS = FW
                    vw, vh = pil_frame.size
                    scale_f = max(CS / vw, CS / vh)
                    tw = int(vw * scale_f)
                    th = int(vh * scale_f)
                    scaled = pil_frame.resize((tw, th), Image.BILINEAR)
                    ox = (tw - CS) // 2
                    oy = (th - CS) // 2
                    scaled = scaled.crop((ox, oy, ox + CS, oy + CS)).convert("RGBA")
                    if self._video_mask is None or self._video_mask.size != (CS, CS):
                        mask = Image.new("L", (CS, CS), 0)
                        ImageDraw.Draw(mask).ellipse((2, 2, CS - 2, CS - 2), fill=255)
                        self._video_mask = mask
                    scaled.putalpha(self._video_mask)
                    tk_img = ImageTk.PhotoImage(scaled)
                    self._face_scale_cache = (CS, tk_img)
                elif self._video_cap is not None:
                    # Sidebar closed: normal — video fills the reactor panel.
                    center_w = int(W * 0.56)
                    center_h = int(H * 0.72)
                    vw, vh = pil_frame.size
                    scale_f = max(center_w / vw, center_h / vh)
                    tw = int(vw * scale_f)
                    th = int(vh * scale_f)
                    scaled = pil_frame.resize((tw, th), Image.BILINEAR)
                    ox = (tw - center_w) // 2
                    oy = (th - center_h) // 2
                    scaled = scaled.crop((ox, oy, ox + center_w, oy + center_h))
                    tk_img = ImageTk.PhotoImage(scaled)
                    self._face_scale_cache = (center_w, tk_img)
                else:
                    # Static image: keep it as the small circular avatar that
                    # _load_face already masked/sized to FACE_SZ, rather than
                    # blowing it up to fill the whole reactor panel (which
                    # just zooms into a solid patch of the source image).
                    if (self._face_scale_cache is None or
                            self._face_scale_cache[0] != FW):
                        scaled = pil_frame.resize((FW, FW), Image.LANCZOS)
                        tk_img = ImageTk.PhotoImage(scaled)
                        self._face_scale_cache = (FW, tk_img)
                c.create_image(FCX, FCY, image=self._face_scale_cache[1])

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
    #  Chat rendering — messages live in normal document flow inside a
    #  scrollable tk.Text; the view sticks to the newest line until the
    #  user manually scrolls up (then a “scroll to latest” button appears).
    # ─────────────────────────────────────────────────────────────────────────
    def write_log(self, text: str):
        tl = text.lower()
        self.avatar.log(text)
        if tl.startswith("you:"):
            store_conversation_turn("user", text[5:])
            self._conv_dirty = True
            self._append_message("user", text[5:], self._now_stamp())
        elif tl.startswith("jarvis:"):
            store_conversation_turn("assistant", text[8:])
            self._conv_dirty = True
            self._append_message("assistant", text[8:], self._now_stamp())
        else:
            self._append_line(text, "sys")
        self.status_text = ("PROCESSING" if tl.startswith("you:")
                            else "RESPONDING" if tl.startswith("jarvis:")
                            else self.status_text)

    @staticmethod
    def _now_stamp():
        return datetime.now().strftime("%H:%M")

    def _append_line(self, text, tag):
        """Single system line, wrapped to the column width."""
        self.chat.configure(state="normal")
        self.chat.insert(tk.END, text + "\n", ("wrap", tag, "align"))
        self._after_chat_change()
        self.chat.configure(state="disabled")

    def _append_message(self, who, body, stamp):
        """One chat turn: header chip + wrapped body, in normal flow."""
        self.chat.configure(state="normal")
        if who == "sys":
            self._append_line(body, "sys")
            return
        chip  = "YOU" if who == "user" else "TECHIE"
        ctag  = "userchip" if who == "user" else "aichip"
        bodyt = "you" if who == "user" else "ai"
        self.chat.insert(tk.END, " ", ("chipsp",))
        self.chat.insert(tk.END, f" {chip} ", ctag)
        if stamp:
            self.chat.insert(tk.END, f"  {stamp}", ("stamp",))
        self.chat.insert(tk.END, "\n")
        self.chat.insert(tk.END, f"{body}\n\n", ("wrap", bodyt, "align"))
        self._after_chat_change()
        self.chat.configure(state="disabled")

    def _after_chat_change(self):
        """Scroll policy: stick to the newest line while the user is at
        (or near) the bottom; otherwise leave their scroll position alone
        and surface the “scroll to latest” button."""
        try:
            if self._stick_to_bottom:
                self.chat.see(tk.END)
            self._update_scroll_btn()
        except tk.TclError:
            pass

    def _on_chat_configure(self, _event=None):
        """Geometry changed (incl. wrap reflow) — re-check stickiness."""
        try:
            if self._stick_to_bottom:
                self.chat.see(tk.END)
            self._update_scroll_btn()
        except tk.TclError:
            pass

    def _on_chat_wheel(self, event):
        """Manual wheel input — actually scroll the view, and release
        bottom-stick when the user scrolls up away from the latest line."""
        delta = getattr(event, "delta", 0)
        # Windows/Mac send delta in multiples of 120 (or small floats on some
        # trackpads); X11 sends Button-4/5 with no delta at all. Normalize
        # all of that down to a small number of text "units" per tick.
        if event.num == 4:
            units = -3
        elif event.num == 5:
            units = 3
        else:
            units = -3 if delta > 0 else 3
            if abs(delta) >= 120:
                units = int(-delta / 120 * 3) or units

        self.chat.yview_scroll(units, "units")

        if units < 0:
            self._stick_to_bottom = False
        self._schedule_scroll_check()
        return "break"

    def _schedule_scroll_check(self):
        if self._hold_job:
            return
        self._hold_job = self.root.after(140, self._after_scroll_settle)

    def _after_scroll_settle(self):
        self._hold_job = None
        try:
            first, last = self.chat.yview()
            if last >= 0.999:
                self._stick_to_bottom = True
                self.scroll_btn.place_forget()
            elif first < 0.995:
                self.scroll_btn.place(relx=1.0, x=-14, anchor="ne",
                                      in_=self.chat, y=self.chat.winfo_height() - 8)
        except tk.TclError:
            pass

    def _update_scroll_btn(self):
        try:
            first, last = self.chat.yview()
            if last >= 0.999:
                self.scroll_btn.place_forget()
            elif first < 0.995 and self._stick_to_bottom is False:
                self.scroll_btn.place(relx=1.0, x=-14, anchor="ne",
                                      in_=self.chat, y=self.chat.winfo_height() - 8)
        except tk.TclError:
            pass

    def _jump_to_latest(self):
        self._stick_to_bottom = True
        self.scroll_btn.place_forget()
        try:
            self.chat.see(tk.END)
        except tk.TclError:
            pass

    # ─────────────────────────────────────────────────────────────────────────
    #  Conversation replay (sidebar click → render a conversation in chat)
    # ─────────────────────────────────────────────────────────────────────────
    def show_history(self, sid: str):
        """Render one stored conversation into the chat area."""
        conv = load_conversation(sid)
        msgs = (conv or {}).get("messages", [])
        self._viewing_history  = False
        self._hist_viewing_sid = sid
        self._log_gen         += 1
        self.chat.configure(state="normal")
        self.chat.delete("1.0", tk.END)
        title = (conv or {}).get("title") or "Untitled"
        self.chat.insert(tk.END, f"── ◈ {title.upper()} ──\n\n", ("wrap", "sys", "align"))
        for m in msgs:
            who   = "user" if m.get("role") == "user" else "assistant"
            stamp = str(m.get("t", ""))[-8:-3]        # HH:MM from ISO timestamp
            self._append_message(who, str(m.get("content", "")), stamp)
        if not msgs:
            self._append_line("(no messages yet — say something below)", "sys")
        self.chat.configure(state="disabled")
        self._stick_to_bottom = True
        self.chat.see(tk.END)
        self.hint_label.configure(
            text="Viewing conversation history  ·  New messages continue here")

    def return_to_live(self):
        """Back to the active conversation view (kept for compatibility)."""
        self._render_active_conversation()

    def _on_canvas_click(self, event):
        """Legacy canvas hitboxes (kept for anything that still binds them)."""
        return

    def _on_canvas_motion(self, event):
        return

    # ─────────────────────────────────────────────────────────────────────────
    #  Conversation sidebar — build / refresh / actions
    # ─────────────────────────────────────────────────────────────────────────
    def _build_sidebar(self):
        self.sidebar = ConversationSidebar(self.root, self)
        self.sidebar.place(x=0, y=0, height=self.H)
        target = self.SB_W if self._sidebar_expanded else self.RAIL_W
        self.sidebar.configure(width=target)
        self._sidebar_target = target
        self._apply_sidebar_visibility()
        self.sidebar.bind("<Configure>", lambda e: self._position_chat_frame())
        self._position_chat_frame()

    def _apply_sidebar_visibility(self):
        expanded = self._sidebar_expanded
        sb = self.sidebar
        sb.title_lbl.configure(text="⚡" if expanded else "⚡")
        sb.toggle_btn.configure(text="«" if expanded else "")
        for w in (sb.new_btn, sb.search_entry.master, sb.footer):
            if expanded:
                try:
                    w.pack_info()
                except tk.TclError:
                    pass
        sb.rail.pack_forget()
        sb.footer.pack_forget()
        sb.footer.pack(fill="x", side="bottom")
        if not expanded:
            sb.footer.pack_forget()
            sb.rail.pack(fill="both", expand=True)
            sb.list_canvas.master.pack_forget()
        else:
            sb.rail.pack_forget()
            try:
                sb.list_canvas.master.pack(
                    fill="both", expand=True, padx=(10, 0), pady=(0, 4))
            except tk.TclError:
                pass

    def toggle_sidebar(self):
        self._sidebar_expanded = not self._sidebar_expanded
        target = self.SB_W if self._sidebar_expanded else self.RAIL_W
        self._sidebar_target = target
        self._apply_sidebar_visibility()
        self.sidebar.animate_to(target)
        self.sidebar.after(max(120, 1), lambda: self._persist_sidebar_state())

    def _persist_sidebar_state(self):
        save_ui_state({"sidebar_expanded": self._sidebar_expanded})

    def ensure_sidebar_expanded(self):
        if not self._sidebar_expanded:
            self.toggle_sidebar()

    def _focus_search(self):
        self.sidebar.focus_search()

    def _on_global_escape(self, _=None):
        """Esc: drop attached image → close rename row → clear search → collapse."""
        if self._attached:
            self._clear_attached()
            return
        if self._renaming_cid:
            self._renaming_cid = None
            return
        sb = self.sidebar
        if sb._query():
            sb._clear_search()
            return
        if self._sidebar_expanded:
            self.toggle_sidebar()

    def _refresh_sidebar(self):
        """Pull metadata from the store and repaint the list (grouped)."""
        query = self.sidebar._query()
        metas = (search_conversations(query) if query
                 else list_conversations())
        active = get_active() or ""
        if query:
            grouped = {"TODAY": metas}
        else:
            grouped = {}
            for m in metas:
                grouped.setdefault(_time_group(m.get("updated_at", "")),
                                   []).append(m)
        self.sidebar.refresh(metas, active, grouped)

        # keep the ACTIVE CONVERSATION readout in the right HUD in sync
        for m in metas:
            if m["id"] == active:
                self._active_title = m["title"]
                break

    def _maybe_refresh_sidebar(self):
        """Refresh at most 2×/s when dirty (write_log sets the flag)."""
        if self._conv_dirty and time.time() - self._conv_last_refresh > 0.5:
            self._conv_dirty        = False
            self._conv_last_refresh = time.time()
            self._refresh_sidebar()

    def set_conversation_change_callback(self, cb):
        """main.py registers here to restart the live session's context."""
        self._conversation_change_callback = cb

    # ── sidebar actions (store + UI + context) ────────────────────────
    def _on_new_conversation(self):
        cid = new_conversation()
        self._clear_attached()
        self._hide_vision_bar()
        self._refresh_sidebar()
        self._render_active_conversation()
        self.text_entry.focus_set()
        print(f"[JARVIS] new conversation: {cid}")

    def _open_conversation(self, cid):
        if not set_active(cid):
            print(f"[JARVIS] cannot open missing conversation {cid}")
            return
        self._clear_attached()
        self._hide_vision_bar()
        self._refresh_sidebar()
        self._render_active_conversation()
        cb = self._conversation_change_callback
        if cb:
            threading.Thread(target=cb, args=(cid,), daemon=True).start()

    def _rename_conversation(self, cid, title):
        if rename_conversation(cid, title):
            self._conv_dirty = True
            self._refresh_sidebar()

    def _confirm_delete(self, cid):
        conv = load_conversation(cid) or {}
        title = (conv.get("title") or "this conversation")[:36]
        dlg = tk.Toplevel(self.root, bg="#02090e")
        dlg.title("Confirm deletion")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.configure(highlightbackground=C_PRI, highlightthickness=1)
        dlg.grab_set()
        tk.Label(dlg, text="◈ DELETE CONVERSATION", fg=C_PRI, bg="#02090e",
                 font=("Courier", 10, "bold")).pack(padx=24, pady=(16, 4))
        tk.Label(dlg, text=f"Delete “{title}” ?", fg=C_SB_TEXT, bg="#02090e",
                 font=("Courier", 9)).pack(padx=24, pady=(0, 14))
        btns = tk.Frame(dlg, bg="#02090e")
        btns.pack(pady=(0, 16))

        def do_delete():
            dlg.destroy()
            delete_conversation(cid)
            self._conv_dirty = True
            self._refresh_sidebar()
            self._render_active_conversation()
            cb = self._conversation_change_callback
            if cb:
                threading.Thread(target=cb, args=(get_active(),), daemon=True).start()

        cancel_b = tk.Label(btns, text="  CANCEL  ", fg=C_SB_TEXT, bg="#04121a",
                            font=("Courier", 9), padx=6, pady=4, cursor="hand2")
        del_b = tk.Label(btns, text="  DELETE  ", fg="#ff6b6b", bg="#1a0505",
                         font=("Courier", 9, "bold"), padx=6, pady=4,
                         cursor="hand2")
        cancel_b.pack(side="left", padx=6)
        del_b.pack(side="left", padx=6)
        cancel_b.bind("<Button-1>", lambda e: dlg.destroy())
        del_b.bind("<Button-1>", lambda e: do_delete())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.center = None
        dlg.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - dlg.winfo_width()) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - dlg.winfo_height()) // 2
        dlg.geometry(f"+{x}+{y}")

    # ── conversation view in the log panel ────────────────────────────
    def _render_active_conversation(self):
        """Load the active conversation's messages into the log panel."""
        self._hide_vision_bar()
        cid = get_active() or ""
        conv = load_conversation(cid) if cid else None
        msgs = (conv or {}).get("messages", [])
        self._log_gen += 1
        self._viewing_history  = bool(conv)
        self._hist_viewing_sid = cid if conv else None
        self.chat.configure(state="normal")
        self.chat.delete("1.0", tk.END)
        if conv:
            title = conv.get("title") or "Untitled"
            self.chat.insert(tk.END, f"── ◈ {title.upper()} ──\n", "sys")
            for m in msgs:
                who  = "You"    if m.get("role") == "user" else "Jarvis"
                tag  = "you"    if m.get("role") == "user" else "ai"
                stamp = str(m.get("t", ""))[-8:-3]
                if stamp:
                    self.chat.insert(tk.END, f"[{stamp}] ", "sys")
                self.chat.insert(tk.END, f"{who}: {m.get('content', '')}\n", tag)
            if not msgs:
                self.chat.insert(
                    tk.END, "(new conversation — say something below)\n", "sys")
            self.chat.insert(tk.END,
                                 "── new messages append here ──\n", "sys")
        else:
            self.chat.insert(tk.END, "── ◈ NEW CONVERSATION ──\n", "sys")
            self.chat.insert(
                tk.END, "Say something — this conversation will be saved.\n", "sys")
        self.chat.see(tk.END)
        self.chat.configure(state="disabled")
        self.hint_label.configure(
            text="Type a command  ·  Press Enter or ▸ SEND")

    def _on_sidebar_tick(self):
        # Cheap per-frame hook: pending sidebar refresh (called from _animate).
        try:
            self._maybe_refresh_sidebar()
        except Exception:
            pass

    # ─────────────────────────────────────────────────────────────────────────
    #  Speaking state
    # ─────────────────────────────────────────────────────────────────────────
    def submit_text(self, text):
        """Text typed in the HUD: same path as the classic composer."""
        text = (text or "").strip()
        if not text:
            return
        self.write_log(f"You: {text}")
        if self._text_command_callback:
            threading.Thread(target=self._text_command_callback,
                             args=(text,), daemon=True).start()

    def toggle_classic(self):
        if self.root.state() == "withdrawn":
            self.root.deiconify(); self.root.lift()
        else:
            self.root.withdraw()

    def show_chat(self):
        """Bring the main chat window to the front (pet was clicked)."""
        hud = self.avatar
        if hud.ready and hud.proc and hud.proc.poll() is None and self._api_key_ready:
            hud.send({"t": "show"})
        else:
            self.root.deiconify(); self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.attributes("-topmost", False)
            self.root.focus_force()

    def hide_classic_if_ready(self):
        if self.avatar.ready and self._api_key_ready:
            self.root.withdraw()

    def start_speaking(self):
        self.speaking    = True
        self.status_text = "SPEAKING"
        self.avatar.send({"t": "speaking", "v": True})
        self.pet.send({"t": "speaking", "v": True})

    def stop_speaking(self):
        self.speaking    = False
        self.status_text = "ONLINE"
        self.avatar.send({"t": "speaking", "v": False})
        self.pet.send({"t": "speaking", "v": False})
        # Video continues playing from where it is — no rewind needed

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
        self.hide_classic_if_ready()
        self.write_log("SYS: Systems initialised. JARVIS online.")