"""
General canvas engine for Techie / JARVIS.

Started by actions/draw_on_screen.py. Reads one JSON command per line on stdin
and answers with one JSON line on stdout: {"ok": bool, "msg": str}.

SURFACES
  overlay : transparent, click-through layer over the whole desktop (Windows)
  window  : a normal canvas window
  camera  : live webcam picture in a window; shapes are drawn on top of it and
            can be ANCHORED to the user's face so they follow it

PRIMITIVES (nothing here is specific to any one feature - new ideas are just
combinations of these, described as data, so no new Python is needed):
  3D   : cube box pyramid cylinder cone sphere   and   mesh (custom vertices/edges/faces)
  2D   : line arrow rect square circle ellipse triangle polygon polyline
  text : text  (free text)   label (text in a pill; on a face it also gets corner brackets)
         frame (corner brackets)
Every object can be modified later, tweened (smooth animated changes), spun,
anchored to the face (camera surface), recoloured, moved, removed.
"""
import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from pathlib import Path

IS_WIN = sys.platform.startswith("win")
KEY = "#010101"            # transparent colour key (overlay mode on Windows)
BG = "#05080f"             # background in window mode
DEFAULT_COLOR = "#00e5ff"
FOCAL = 1100.0             # perspective strength (px)
TWEEN_SECS = 0.55

SHAPES_3D = {"cube", "box", "cuboid", "pyramid", "cylinder", "cone", "sphere", "mesh"}
ROUND_3D = {"cylinder", "cone", "sphere"}
SHAPES_2D = {"line", "arrow", "rect", "rectangle", "square", "circle", "ellipse",
             "triangle", "polygon", "polyline", "text", "label", "frame"}
NUM_KEYS = ("x", "y", "w", "h", "d", "rx", "ry", "rz", "x2", "y2", "lw")

CASCADE = "haarcascade_frontalface_default.xml"
CASCADE_URL = "https://raw.githubusercontent.com/opencv/opencv/4.x/data/haarcascades/" + CASCADE


# --------------------------------------------------------------------- math
def _rot(p, rx, ry, rz):
    x, y, z = p
    a = math.radians(rx)
    y, z = y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)
    a = math.radians(ry)
    x, z = x * math.cos(a) + z * math.sin(a), -x * math.sin(a) + z * math.cos(a)
    a = math.radians(rz)
    x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
    return x, y, z


def _rgb(root, color):
    try:
        return tuple(c // 256 for c in root.winfo_rgb(color))
    except tk.TclError:
        return (0, 229, 255)


def _shade(color, k, root):
    r, g, b = _rgb(root, color)
    k = max(0.25, min(1.0, k))
    return "#%02x%02x%02x" % (int(r * k), int(g * k), int(b * k))


def _flat3(v):
    """[[x,y,z],...] or [x,y,z,x,y,z,...] -> list of (x,y,z)."""
    if v and isinstance(v[0], (list, tuple)):
        return [tuple(float(c) for c in p[:3]) + (0.0,) * (3 - len(p[:3])) for p in v]
    return [tuple(float(c) for c in v[i:i + 3]) for i in range(0, len(v) - 2, 3)]


def _pairs(v):
    if v and isinstance(v[0], (list, tuple)):
        return [(int(a[0]), int(a[1])) for a in v]
    return [(int(v[i]), int(v[i + 1])) for i in range(0, len(v) - 1, 2)]


def mesh_for(o):
    """Return (verts, faces, edges, cullable) for a 3D object, centred on the origin."""
    s, w, h, d = o["shape"], o["w"] / 2, o["h"] / 2, o["d"] / 2
    if s == "mesh":                                           # custom: coords are -1..1 scaled by w/h/d
        v = [(x * w, y * h, z * d) for x, y, z in _flat3(o.get("verts") or [])]
        e = _pairs(o.get("edges") or [])
        f = [[int(i) for i in fc] for fc in (o.get("faces") or [])]
        n = len(v)
        e = [(a, b) for a, b in e if 0 <= a < n and 0 <= b < n]
        f = [fc for fc in f if len(fc) >= 3 and all(0 <= i < n for i in fc)]
        return v, f, (None if f else e), bool(f)
    if s in ("cube", "box", "cuboid"):
        v = [(-w, -h, -d), (w, -h, -d), (w, h, -d), (-w, h, -d),
             (-w, -h, d), (w, -h, d), (w, h, d), (-w, h, d)]
        f = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 4, 7, 3],
             [1, 2, 6, 5], [3, 7, 6, 2], [0, 1, 5, 4]]
        return v, f, None, True
    if s == "pyramid":
        v = [(-w, -h, -d), (w, -h, -d), (w, -h, d), (-w, -h, d), (0, h, 0)]
        f = [[0, 1, 2, 3], [0, 4, 1], [1, 4, 2], [2, 4, 3], [3, 4, 0]]
        return v, f, None, True
    n = 28
    if s in ("cylinder", "cone"):
        ring_b = [(w * math.cos(2 * math.pi * i / n), -h, d * math.sin(2 * math.pi * i / n)) for i in range(n)]
        e = [(i, (i + 1) % n) for i in range(n)]
        if s == "cylinder":
            ring_t = [(x, h, z) for x, _, z in ring_b]
            v = ring_b + ring_t
            e += [(n + i, n + (i + 1) % n) for i in range(n)]
            e += [(i, n + i) for i in range(0, n, n // 8)]
        else:
            v = ring_b + [(0, h, 0)]
            e += [(i, n) for i in range(0, n, n // 8)]
        return v, [], e, False
    v, e = [], []                                             # sphere: latitude rings + longitude arcs
    lat, lon, seg = 7, 12, 24
    for i in range(1, lat):
        phi = math.pi * i / lat
        base = len(v)
        for j in range(seg):
            t = 2 * math.pi * j / seg
            v.append((w * math.sin(phi) * math.cos(t), h * math.cos(phi), d * math.sin(phi) * math.sin(t)))
        e += [(base + j, base + (j + 1) % seg) for j in range(seg)]
    for k in range(lon):
        t = 2 * math.pi * k / lon
        base = len(v)
        for j in range(seg + 1):
            phi = math.pi * j / seg
            v.append((w * math.sin(phi) * math.cos(t), h * math.cos(phi), d * math.sin(phi) * math.sin(t)))
        e += [(base + j, base + j + 1) for j in range(seg)]
    return v, [], e, False


def poly2d_points(o):
    s, w, h = o["shape"], o["w"] / 2, o["h"] / 2
    if s in ("rect", "rectangle", "square"):
        return [(-w, -h), (w, -h), (w, h), (-w, h)]
    if s in ("circle", "ellipse"):
        return [(w * math.cos(2 * math.pi * i / 64), h * math.sin(2 * math.pi * i / 64)) for i in range(64)]
    if s == "triangle":
        return [(0, -h), (w, h), (-w, h)]
    return None


def find_cascade():
    """OpenCV's face-detector file. opencv-python 5.x doesn't bundle it -> one-time download."""
    import cv2
    cands = []
    data = getattr(cv2, "data", None)
    if data is not None and getattr(data, "haarcascades", None):
        cands.append(Path(data.haarcascades) / CASCADE)
    cands.append(Path(cv2.__file__).parent / "data" / CASCADE)
    cache = Path.home() / ".techie" / CASCADE
    cands.append(cache)
    for c in cands:
        if c.is_file():
            return str(c)
    try:
        import requests
        r = requests.get(CASCADE_URL, timeout=20)
        r.raise_for_status()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(r.content)
        return str(cache)
    except Exception:
        return None


def default_cam_opener(index):
    import cv2
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY)
    if cap is not None and cap.isOpened():
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        return cap
    return None


class CameraFeed(threading.Thread):
    """Grabs webcam frames and tracks the main face (smoothed) in a background thread."""

    def __init__(self, cap, cascade, mirror=True):
        super().__init__(daemon=True)
        self.cap, self.cascade, self.mirror = cap, cascade, mirror
        self.lock = threading.Lock()
        self.frame = None          # RGB ndarray, <= 960 px wide
        self.face = None           # [x, y, w, h] in frame coordinates
        self.fid = 0
        self.halt = threading.Event()

    def run(self):
        import cv2
        tracked, missed, n, bad = None, 0, 0, 0
        while not self.halt.is_set():
            ok, fr = self.cap.read()
            if not ok or fr is None:
                bad += 1
                if bad > 60:
                    break
                time.sleep(0.03)
                continue
            bad = 0
            if self.mirror:
                fr = cv2.flip(fr, 1)
            h, w = fr.shape[:2]
            if w > 960:
                s = 960.0 / w
                fr = cv2.resize(fr, None, fx=s, fy=s)
                h, w = fr.shape[:2]
            if n % 2 == 0:
                sc = 640.0 / w if w > 640 else 1.0
                gray = cv2.cvtColor(cv2.resize(fr, None, fx=sc, fy=sc) if sc != 1.0 else fr, cv2.COLOR_BGR2GRAY)
                found = self.cascade.detectMultiScale(gray, 1.1, 4, minSize=(28, 28))
                if len(found) == 0:                           # dim room? retry with boosted contrast
                    found = self.cascade.detectMultiScale(cv2.equalizeHist(gray), 1.1, 4, minSize=(28, 28))
                if len(found):
                    m = max(found, key=lambda f: f[2] * f[3])
                    m = [v / sc for v in m]
                    tracked = list(m) if tracked is None else [t + 0.45 * (q - t) for t, q in zip(tracked, m)]
                    missed = 0
                else:
                    missed += 1
                    if missed > 20:
                        tracked = None
            n += 1
            rgb = cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)
            with self.lock:
                self.frame, self.face = rgb, (list(tracked) if tracked else None)
                self.fid += 1
        self.cap.release()


# -------------------------------------------------------------------- app
class Overlay:
    def __init__(self, mode, cam_opener=None, cam_index=0):
        self.root = tk.Tk()
        self.objs, self.order, self.last, self.counter = {}, [], None, {}
        self.tweens = []
        self.dirty = True
        self.q = queue.Queue()
        self.mode = mode
        self.overlay = IS_WIN and mode == "overlay"
        self.feed = None
        self.face_disp = None            # face box in canvas coordinates
        self.bg_photo = None
        self.bg_pos = (0, 0)
        self.fid_seen = -1

        r = self.root
        r.title("Techie — Camera" if mode == "camera" else "Techie — Canvas")
        if self.overlay:
            r.overrideredirect(True)
            r.attributes("-topmost", True)
            r.attributes("-transparentcolor", KEY)
            self.W, self.H = r.winfo_screenwidth(), r.winfo_screenheight()
            r.geometry(f"{self.W}x{self.H}+0+0")
            bg = KEY
        else:
            if mode == "camera":
                self.W, self.H = min(1100, r.winfo_screenwidth() - 80), min(660, r.winfo_screenheight() - 120)
            else:
                self.W, self.H = min(1200, r.winfo_screenwidth() - 80), min(760, r.winfo_screenheight() - 120)
            r.geometry(f"{self.W}x{self.H}+40+40")
            bg = BG
        self.cv = tk.Canvas(r, width=self.W, height=self.H, bg=bg, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        r.bind("<Escape>", lambda e: self.quit())
        r.protocol("WM_DELETE_WINDOW", self.quit)
        self.cv.bind("<Configure>", self._resize)
        if mode == "camera":
            self._start_camera(cam_opener or default_cam_opener, cam_index)
        threading.Thread(target=self._stdin_reader, daemon=True).start()
        self._send({"ok": True, "msg": "ready"})
        self.t_last = time.time()
        self.root.after(16, self._tick)

    def _start_camera(self, opener, index):
        try:
            import cv2                      # noqa: F401
            import numpy                    # noqa: F401
            from PIL import Image, ImageTk  # noqa: F401
        except Exception as exc:
            raise RuntimeError(f"The camera needs opencv-python, numpy and pillow ({exc}).")
        cap = opener(index)
        if cap is None:
            raise RuntimeError("I couldn't open the camera. Another app may be using it "
                               "(for example hand gesture control) - close that and try again.")
        path = find_cascade()
        cascade = None
        if path:
            import cv2
            cascade = cv2.CascadeClassifier(path)
        if cascade is None or cascade.empty():
            cap.release()
            raise RuntimeError("I couldn't load the face detector (needs a one-time download - "
                               "check your internet connection and try again).")
        self.feed = CameraFeed(cap, cascade)
        self.feed.start()

    # --- plumbing
    def _send(self, d):
        sys.stdout.write(json.dumps(d) + "\n")
        sys.stdout.flush()

    def _stdin_reader(self):
        for line in sys.stdin:
            line = line.strip()
            if line:
                self.q.put(line)
        self.q.put(None)          # parent closed the pipe

    def _resize(self, e):
        self.W, self.H = e.width, e.height
        self.dirty = True

    def quit(self):
        if self.feed:
            self.feed.halt.set()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        sys.exit(0)

    # --- main loop
    def _tick(self):
        try:
            while True:
                line = self.q.get_nowait()
                if line is None:
                    self.quit()
                try:
                    msg = self.handle(json.loads(line))
                    self._send({"ok": True, "msg": msg})
                except Exception as exc:                      # report, never crash
                    self._send({"ok": False, "msg": f"Drawing error: {exc}"})
        except queue.Empty:
            pass

        now = time.time()
        dt, self.t_last = now - self.t_last, now
        live, self.tweens = self.tweens, []
        for o, k, a, b, t0 in live:
            p = min(1.0, (now - t0) / TWEEN_SECS)
            o[k] = a + (b - a) * (1 - (1 - p) ** 3)           # ease-out cubic
            if p < 1.0:
                self.tweens.append((o, k, a, b, t0))
        spinning = False
        for o in self.objs.values():
            if o.get("spin"):
                o["ry"] = (o["ry"] + o["spin"] * dt) % 360
                spinning = True
        if self.feed:
            self._pull_camera()
        if self.dirty or self.tweens or spinning:
            self.render()
            self.dirty = False
        self.root.after(16, self._tick)

    def _pull_camera(self):
        """Fetch the newest camera frame, fit it to the canvas, convert the face box."""
        f = self.feed
        if not f.is_alive() and f.frame is None:
            return
        with f.lock:
            if f.fid == self.fid_seen:
                return
            frame, face, self.fid_seen = f.frame, f.face, f.fid
        if frame is None:
            return
        from PIL import Image, ImageTk
        fh, fw = frame.shape[:2]
        s = min(self.W / fw, self.H / fh)
        dw, dh = max(1, int(fw * s)), max(1, int(fh * s))
        ox, oy = (self.W - dw) // 2, (self.H - dh) // 2
        self.bg_photo = ImageTk.PhotoImage(Image.fromarray(frame).resize((dw, dh)))
        self.bg_pos = (ox, oy)
        self.face_disp = (ox + face[0] * s, oy + face[1] * s, face[2] * s, face[3] * s) if face else None
        self.dirty = True

    # --- commands
    def handle(self, p):
        act = (p.get("action") or "draw").lower()
        if act == "close":
            self._send({"ok": True, "msg": "Canvas closed."})
            self.quit()
        if act == "clear":
            self.objs.clear(); self.order.clear(); self.tweens.clear(); self.last = None
            self.dirty = True
            return "Cleared."
        if act == "list":
            return self.describe_all()
        if act == "snapshot":
            return self.snapshot()
        if act == "remove":
            o = self.find(p)
            self.objs.pop(o["name"]); self.order.remove(o["name"])
            self.last = self.order[-1] if self.order else None
            self.dirty = True
            return f"Removed {o['name']}."
        if act == "modify":
            return self.modify(self.find(p), p)
        return self.draw(p)

    def snapshot(self):
        from PIL import ImageGrab
        self.root.lift()
        self.root.update()
        time.sleep(0.15)
        bbox = None
        if not self.overlay:
            bbox = (self.cv.winfo_rootx(), self.cv.winfo_rooty(),
                    self.cv.winfo_rootx() + self.W, self.cv.winfo_rooty() + self.H)
        folder = Path.home() / "Pictures"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"Techie_{datetime.now():%Y%m%d_%H%M%S}.png"
        ImageGrab.grab(bbox=bbox).save(path)
        return f"Saved a picture to {path}."

    def find(self, p):
        name = p.get("name")
        if name and name in self.objs:
            return self.objs[name]
        shape = (p.get("shape") or "").lower()
        if name:
            for n in reversed(self.order):
                if n.startswith(str(name).lower()):
                    return self.objs[n]
        if shape:
            for n in reversed(self.order):
                if self.objs[n]["shape"] == shape:
                    return self.objs[n]
        if self.last:
            return self.objs[self.last]
        raise ValueError("There is nothing on the screen to change.")

    def px(self, pct, axis):
        return pct / 100.0 * (self.W if axis == "x" else self.H)

    def check_color(self, c):
        if not c:
            return None
        try:
            self.root.winfo_rgb(c)
            return c
        except tk.TclError:
            return None

    @staticmethod
    def parse_anchor(a):
        """'face' / 'face:below' -> ('face', 'below'); anything else -> (None, None)."""
        if not a:
            return None, None
        t, _, pos = str(a).lower().partition(":")
        if t != "face":
            return None, None
        return "face", (pos or None)

    def draw(self, p):
        anchor, apos = self.parse_anchor(p.get("anchor"))
        shape = (p.get("shape") or "").lower()
        if not shape:
            shape = "label" if (p.get("text") and anchor) else ("text" if p.get("text") else "cube")
        if shape not in SHAPES_3D | SHAPES_2D:
            raise ValueError(f"I can't draw '{shape}'. Try: {', '.join(sorted(SHAPES_3D | SHAPES_2D))}.")
        if anchor and not self.feed:
            raise ValueError("Anchoring to a face needs the camera - use surface=camera.")
        n = self.counter.get(shape, 0) + 1
        self.counter[shape] = n
        name = p.get("name") or f"{shape}{n}"
        size = p.get("size")
        base = float(size) if size else (min(self.W, self.H) * 0.28 if shape in SHAPES_3D else min(self.W, self.H) * 0.2)
        sized = any(p.get(k) for k in ("size", "width", "height", "depth"))
        o = {
            "name": name, "shape": shape,
            "x": self.px(p.get("x", 50), "x"), "y": self.px(p.get("y", 50), "y"),
            "w": float(p.get("width") or base), "h": float(p.get("height") or base),
            "d": float(p.get("depth") or base),
            "rx": float(p.get("rotation_x", -25 if shape in SHAPES_3D else 0)),
            "ry": float(p.get("rotation_y", 35 if shape in SHAPES_3D else 0)),
            "rz": float(p.get("rotation_z", 0)),
            "color": self.check_color(p.get("color")) or DEFAULT_COLOR,
            "lw": float(p.get("line_width") or 3),
            "solid": bool(p.get("solid") or p.get("fill")),
            "spin": float(p.get("spin") or 0),
            "text": p.get("text") or "",
            "x2": self.px(p.get("x2", 70), "x"), "y2": self.px(p.get("y2", 50), "y"),
            "pts": list(p.get("points") or []),
            "verts": p.get("vertices") or [], "edges": p.get("edges") or [], "faces": p.get("faces") or [],
            "anchor": anchor, "anchor_pos": apos or p.get("anchor_pos"),
            "auto": bool(anchor and not sized),
            "bracket": p.get("bracket", True) not in (False, "false", 0),
        }
        if shape in ("square", "circle"):
            o["h"] = o["w"]
        if shape in ROUND_3D and not p.get("depth"):
            o["d"] = o["w"]                                   # width = diameter
        if shape in ("text", "label"):
            o["h"] = float(p.get("size") or p.get("height") or 48)
            if not o["text"]:
                raise ValueError("Tell me what text to write.")
        if shape in ("polyline", "polygon") and len(o["pts"]) < 4:
            raise ValueError("A polyline needs at least two points (x,y pairs in percent).")
        if shape == "mesh":
            v, f, e, _ = mesh_for(dict(o, w=2, h=2, d=2))
            if len(v) < 2 or not (f or e):
                raise ValueError("A mesh needs vertices plus edges (index pairs) or faces (index lists).")
        self.objs[name] = o; self.order.append(name); self.last = name
        self.dirty = True
        return f"Drew {self.describe(o)}.{self.face_note(o)}"

    def face_note(self, o):
        if o.get("anchor") == "face" and not self.face_disp:
            return " (I can't see a face yet - look at the camera and it will appear.)"
        return ""

    def modify(self, o, p):
        t0, changes = time.time(), []
        anim = p.get("animate", True) not in (False, "false", 0)

        def setv(k, v):
            if anim and k in NUM_KEYS:
                self.tweens[:] = [t for t in self.tweens if not (t[0] is o and t[1] == k)]
                self.tweens.append((o, k, o[k], float(v), t0))
            else:
                o[k] = float(v) if k in NUM_KEYS else v
            changes.append(k)

        if p.get("size"):
            for k in "whd":
                setv(k, p["size"])
            o["auto"] = False
        for key, k in (("width", "w"), ("height", "h"), ("depth", "d")):
            if p.get(key):
                setv(k, p[key])
                o["auto"] = False
        if p.get("width") and o["shape"] in ROUND_3D and not p.get("depth"):
            setv("d", p["width"])
        eff = self.eff(o) if o.get("auto") else o              # scale from what's actually on screen
        if p.get("scale") or any(p.get(k) for k in ("width_scale", "height_scale", "depth_scale")):
            if o.get("auto") and eff:
                for k in "whd":
                    o[k] = eff[k]
                o["auto"] = False
        if p.get("scale"):
            for k in "whd":
                setv(k, o[k] * float(p["scale"]))
        for key, k in (("width_scale", "w"), ("height_scale", "h"), ("depth_scale", "d")):
            if p.get(key):
                setv(k, o[k] * float(p[key]))
                if k == "w" and o["shape"] in ROUND_3D and not p.get("depth_scale"):
                    setv("d", o["d"] * float(p[key]))
        if p.get("x") is not None:
            setv("x", self.px(p["x"], "x"))
        if p.get("y") is not None:
            setv("y", self.px(p["y"], "y"))
        if p.get("dx"):
            setv("x", o["x"] + self.px(p["dx"], "x"))
        if p.get("dy"):
            setv("y", o["y"] + self.px(p["dy"], "y"))
        for key, k in (("rotation_x", "rx"), ("rotation_y", "ry"), ("rotation_z", "rz"), ("line_width", "lw")):
            if p.get(key) is not None:
                setv(k, p[key])
        if p.get("spin") is not None:
            o["spin"] = float(p["spin"]); changes.append("spin")
        c = self.check_color(p.get("color"))
        if c:
            o["color"] = c; changes.append("color")
        if p.get("text"):
            o["text"] = p["text"]; changes.append("text")
        if p.get("solid") is not None or p.get("fill") is not None:
            o["solid"] = bool(p.get("solid") if p.get("solid") is not None else p.get("fill"))
            changes.append("solid")
        if p.get("points"):
            o["pts"] = list(p["points"]); changes.append("points")
        for key, k in (("vertices", "verts"), ("edges", "edges"), ("faces", "faces")):
            if p.get(key):
                o[k] = p[key]; changes.append(k)
        if p.get("x2") is not None:
            setv("x2", self.px(p["x2"], "x"))
        if p.get("y2") is not None:
            setv("y2", self.px(p["y2"], "y"))
        if "anchor" in p:
            a, pos = self.parse_anchor(p.get("anchor"))
            if p.get("anchor") and not a:
                a = None
            if a and not self.feed:
                raise ValueError("Anchoring to a face needs the camera - use surface=camera.")
            if not a and o.get("anchor") == "face":            # un-anchor: stay where it is now
                cur = self.eff(o)
                if cur:
                    for k in ("x", "y", "w", "h", "d"):
                        o[k] = cur[k]
                    o["auto"] = False
            o["anchor"], o["anchor_pos"] = a, pos or o.get("anchor_pos")
            changes.append("anchor")
        if p.get("anchor_pos"):
            o["anchor_pos"] = p["anchor_pos"]; changes.append("anchor_pos")
        if not changes:
            return f"No changes requested. Currently {self.describe(o)}."
        self.dirty = True
        tgt = dict(o)
        for obj, k, _, b, _ in self.tweens:
            if obj is o:
                tgt[k] = b
        return f"Updated {self.describe(tgt)}.{self.face_note(o)}"

    # --- description (returned to the model so it can reason about dimensions)
    def describe(self, o):
        where = (f"anchored to face ({o.get('anchor_pos') or 'above'})" if o.get("anchor") == "face"
                 else f"at {o['x'] / self.W * 100:.0f}%,{o['y'] / self.H * 100:.0f}%")
        e = self.eff(o) if o.get("auto") else None
        v = e or o
        if o["shape"] in SHAPES_3D:
            return (f"{o['name']} ({o['shape']}): width {v['w']:.0f}px, height {v['h']:.0f}px, "
                    f"depth {v['d']:.0f}px, {where}, rotation x{o['rx']:.0f} y{o['ry']:.0f} z{o['rz']:.0f}, "
                    f"colour {o['color']}{', solid' if o['solid'] else ''}"
                    f"{', spinning ' + str(int(o['spin'])) + ' deg/s' if o['spin'] else ''}")
        txt = f" '{o['text']}'" if o["shape"] in ("text", "label") else ""
        return (f"{o['name']} ({o['shape']}{txt}): width {v['w']:.0f}px, height {v['h']:.0f}px, "
                f"{where}, colour {o['color']}")

    def describe_all(self):
        if not self.objs:
            return "Nothing is drawn."
        return "On the canvas: " + " | ".join(self.describe(self.objs[n]) for n in self.order)

    # --- anchoring: resolve where an object really is this frame
    def eff(self, o):
        """Effective geometry of an object, or None if it is anchored to a face that isn't visible."""
        if o.get("anchor") != "face":
            return o
        f = self.face_disp
        if not f:
            return None
        fx, fy, fw, fh = f
        e, s = dict(o), o["shape"]
        cx, cy = fx + fw / 2, fy + fh / 2
        if s == "frame":
            pad = 0.08 * fw
            e.update(x=cx, y=cy, w=fw + 2 * pad, h=fh + 2 * pad)
            return e
        if o.get("auto"):
            if s in ("text", "label"):
                e["h"] = max(18.0, fw * 0.26)
            elif s in SHAPES_3D:
                e["w"] = e["h"] = e["d"] = fw * 0.55
            else:
                e["w"] = e["h"] = fw * 0.5
        ext_h = e["h"] * 1.6 if s in ("text", "label") else e["h"]
        ext_w = (len(o["text"]) * e["h"] * 0.62 if s in ("text", "label") else e["w"])
        gap, pos = 0.12 * fw, (o.get("anchor_pos") or "above")
        if pos == "below":
            e.update(x=cx, y=fy + fh + gap + ext_h / 2)
        elif pos == "center":
            e.update(x=cx, y=cy)
        elif pos == "left":
            e.update(x=fx - gap - ext_w / 2, y=cy)
        elif pos == "right":
            e.update(x=fx + fw + gap + ext_w / 2, y=cy)
        else:
            e.update(x=cx, y=fy - gap - ext_h / 2)
        e["y"] = max(e["y"], ext_h / 2 + 4)
        e["x"] = min(max(e["x"], ext_w / 2 + 4), self.W - ext_w / 2 - 4)
        return e

    # --- rendering
    def render(self):
        cv = self.cv
        cv.delete("all")
        if self.bg_photo is not None:
            cv.create_image(self.bg_pos[0], self.bg_pos[1], anchor="nw", image=self.bg_photo)
        for n in self.order:
            o = self.objs[n]
            e = self.eff(o)
            if e is None:
                continue
            if o["shape"] in SHAPES_3D:
                self.render3d(e)
            elif o["shape"] == "label":
                self.render_label(e)
            elif o["shape"] == "frame":
                self.brackets(e["x"], e["y"], e["w"], e["h"], e["color"], e["lw"])
            else:
                self.render2d(e)

    def brackets(self, cx, cy, w, h, col, lw):
        lw = max(int(lw), int(w // 45), 2)
        arm = max(14, min(w, h) * 0.22)
        x0, y0, x1, y1 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
        for (px_, py_, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            self.cv.create_line(px_ + dx * arm, py_, px_, py_, px_, py_ + dy * arm,
                                fill=col, width=lw, capstyle="round", joinstyle="round")

    def render_label(self, o):
        px_ = int(max(10, o["h"]))
        font = tkfont.Font(family="Segoe UI" if IS_WIN else "DejaVu Sans", size=-px_, weight="bold")
        tw = font.measure(o["text"])
        padx, pady = px_ * 0.5, px_ * 0.35
        w, h = tw + 2 * padx, px_ + 2 * pady
        x0, y0, x1, y1, r = o["x"] - w / 2, o["y"] - h / 2, o["x"] + w / 2, o["y"] + h / 2, h / 3
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
               x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        self.cv.create_polygon(pts, smooth=True, fill=o["color"], outline=o["color"])
        rr, gg, bb = _rgb(self.root, o["color"])
        ink = "#000000" if 0.299 * rr + 0.587 * gg + 0.114 * bb > 140 else "#ffffff"
        self.cv.create_text(o["x"], o["y"], text=o["text"], fill=ink, font=font)
        if o.get("anchor") == "face" and o.get("bracket", True) and self.face_disp:
            fx, fy, fw, fh = self.face_disp
            self.brackets(fx + fw / 2, fy + fh / 2, fw * 1.16, fh * 1.16, o["color"], o["lw"])

    def render3d(self, o):
        verts, faces, edges, cull = mesh_for(o)
        P = []
        for v in verts:
            x, y, z = _rot(v, o["rx"], o["ry"], o["rz"])
            s = FOCAL / (FOCAL + z)
            P.append((o["x"] + x * s, o["y"] - y * s, z))
        lw, col, cv = max(1, int(o["lw"])), o["color"], self.cv

        facing = []
        for f in faces:
            ax, ay, az = _rot(verts[f[0]], o["rx"], o["ry"], o["rz"])
            bx, by, bz = _rot(verts[f[1]], o["rx"], o["ry"], o["rz"])
            cx, cy, cz = _rot(verts[f[2]], o["rx"], o["ry"], o["rz"])
            ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1
            facing.append((nx / ln, ny / ln, nz / ln))

        if faces and o["solid"]:
            order = sorted(range(len(faces)), key=lambda i: -sum(P[j][2] for j in faces[i]) / len(faces[i]))
            for i in order:
                nx, ny, nz = facing[i]
                if nz > 0.0:                                  # pointing away from the viewer
                    continue
                light = 0.45 + 0.55 * max(0.0, (-nz * 0.6 + ny * 0.5 + nx * -0.3))
                pts = [c for j in faces[i] for c in P[j][:2]]
                cv.create_polygon(*pts, fill=_shade(col, light, self.root), outline=col, width=lw)
            return
        if faces:                                             # wireframe with dashed hidden edges
            front = [fc[2] < 0.0 for fc in facing]
            seen = {}
            for fi, f in enumerate(faces):
                for k in range(len(f)):
                    a, b = f[k], f[(k + 1) % len(f)]
                    seen.setdefault((min(a, b), max(a, b)), []).append(fi)
            for (a, b), fs in seen.items():
                vis = any(front[i] for i in fs)
                cv.create_line(P[a][0], P[a][1], P[b][0], P[b][1], fill=col if vis else _shade(col, 0.4, self.root),
                               width=lw if vis else max(1, lw - 1), dash=None if vis else (5, 4), capstyle="round")
        else:
            for a, b in edges or []:
                cv.create_line(P[a][0], P[a][1], P[b][0], P[b][1], fill=col, width=lw, capstyle="round")

    def render2d(self, o):
        cv, col, lw = self.cv, o["color"], max(1, int(o["lw"]))
        s = o["shape"]
        if s == "text":
            cv.create_text(o["x"], o["y"], text=o["text"], fill=col, angle=-o["rz"],
                           font=("Segoe UI" if IS_WIN else "DejaVu Sans", -int(max(8, o["h"])), "bold"))
            return
        if s in ("line", "arrow"):
            cv.create_line(o["x"], o["y"], o["x2"], o["y2"], fill=col, width=lw, capstyle="round",
                           arrow="last" if s == "arrow" else None, arrowshape=(16, 20, 7))
            return
        if s in ("polyline", "polygon"):
            pts = [self.px(v, "x" if i % 2 == 0 else "y") for i, v in enumerate(o["pts"])]
            if len(pts) % 2:
                pts = pts[:-1]
            if s == "polygon":
                cv.create_polygon(*pts, outline=col, fill=col if o["solid"] else "", width=lw)
            else:
                cv.create_line(*pts, fill=col, width=lw, capstyle="round", joinstyle="round")
            return
        loc = poly2d_points(o)
        a = math.radians(o["rz"])
        pts = []
        for x, y in loc:
            pts += [o["x"] + x * math.cos(a) - y * math.sin(a), o["y"] + x * math.sin(a) + y * math.cos(a)]
        cv.create_polygon(*pts, outline=col, fill=col if o["solid"] else "", width=lw)


def main():
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    mode = sys.argv[1] if len(sys.argv) > 1 else "overlay"
    try:
        app = Overlay(mode)
    except Exception as exc:                                  # tell the parent why we couldn't start
        sys.stdout.write(json.dumps({"ok": False, "msg": str(exc)}) + "\n")
        sys.stdout.flush()
        sys.exit(1)
    app.root.mainloop()


if __name__ == "__main__":
    main()