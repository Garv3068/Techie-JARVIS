"""
camera_label — live webcam window where Techie can write on the picture.

  "label me as Garv on camera"   -> opens the camera, finds your face and keeps
                                    a name tag attached to it while you move
  "write HELLO on the camera"    -> free text at any position on the frame
  "take a photo"                 -> saves the annotated frame
  "remove the label" / "close the camera"

Uses OpenCV's built-in face detector (no extra downloads, no extra packages).
The window runs in its own thread; press Q or Esc in it to close it.
"""
import os
import threading
import time
from datetime import datetime
from pathlib import Path

WIN = "Techie — Camera"
DEFAULT_COLOR = (0, 229, 255)

_lock = threading.Lock()
_thread: threading.Thread | None = None
_stop = threading.Event()
_ready = threading.Event()
_error: str | None = None
_latest = None                       # last annotated frame (BGR ndarray) for snapshots
_cfg = {"label": None, "color": DEFAULT_COLOR, "all_faces": False, "mirror": True, "texts": []}

_NAMED = {
    "red": (255, 59, 48), "green": (52, 199, 89), "blue": (10, 132, 255), "yellow": (255, 214, 10),
    "orange": (255, 149, 0), "purple": (175, 82, 222), "pink": (255, 105, 180), "white": (255, 255, 255),
    "black": (0, 0, 0), "cyan": (0, 229, 255), "magenta": (255, 0, 255), "lime": (50, 255, 50),
    "gold": (255, 200, 40), "teal": (0, 160, 160),
}


# ------------------------------------------------------------------ helpers
def _rgb(color, fallback=DEFAULT_COLOR):
    """Colour name or #hex -> (r, g, b)."""
    if not color:
        return fallback
    c = str(color).strip().lower()
    if c in _NAMED:
        return _NAMED[c]
    c = c.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return fallback


_font_cache: dict = {}


def _font(size: int, text: str = ""):
    from PIL import ImageFont
    non_ascii = any(ord(ch) > 127 for ch in text)
    key = (size, non_ascii)
    if key in _font_cache:
        return _font_cache[key]
    names = (["Nirmala.ttc", "segoeui.ttf", "msyh.ttc", "arial.ttf", "DejaVuSans.ttf"] if non_ascii
             else ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "arial.ttf"])
    font = None
    for n in names:
        try:
            font = ImageFont.truetype(n, size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def _open_capture(index: int):
    import cv2
    backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, backend)
    if cap is not None and cap.isOpened():
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        return cap
    return None


_CASCADE = "haarcascade_frontalface_default.xml"
_CASCADE_URL = "https://raw.githubusercontent.com/opencv/opencv/4.x/data/haarcascades/" + _CASCADE


def _find_cascade() -> str | None:
    """Locate OpenCV's face detector file. Newer opencv-python builds (5.x) don't bundle it,
    so fall back to a one-time download into ~/.techie/."""
    import cv2
    cands = []
    data = getattr(cv2, "data", None)
    if data is not None and getattr(data, "haarcascades", None):
        cands.append(Path(data.haarcascades) / _CASCADE)
    cands.append(Path(cv2.__file__).parent / "data" / _CASCADE)
    cache = Path.home() / ".techie" / _CASCADE
    cands.append(cache)
    for c in cands:
        if c.is_file():
            return str(c)
    try:
        import requests
        r = requests.get(_CASCADE_URL, timeout=20)
        r.raise_for_status()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(r.content)
        return str(cache)
    except Exception:
        return None


def _draw_tag(draw, text, box, color, W, H):
    """Corner-bracket box round the face and a name tag above (or below) it."""
    x, y, w, h = box
    lw = max(2, w // 45)
    arm = max(14, w // 4)
    for (cx, cy, dx, dy) in ((x, y, 1, 1), (x + w, y, -1, 1), (x, y + h, 1, -1), (x + w, y + h, -1, -1)):
        draw.line([(cx, cy), (cx + dx * arm, cy)], fill=color, width=lw)
        draw.line([(cx, cy), (cx, cy + dy * arm)], fill=color, width=lw)
    if not text:
        return
    f = _font(max(18, int(w * 0.26)), text)
    l, t, r, b = draw.textbbox((0, 0), text, font=f)
    tw, th, pad = r - l, b - t, max(6, w // 22)
    bx0 = min(max(0, x + w // 2 - (tw + 2 * pad) // 2), max(0, W - tw - 2 * pad))
    by0 = y - th - 2 * pad - lw - 4
    if by0 < 0:
        by0 = min(H - th - 2 * pad, y + h + lw + 4)           # no room above -> put it below
    draw.rounded_rectangle([bx0, by0, bx0 + tw + 2 * pad, by0 + th + 2 * pad], radius=pad, fill=color)
    lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    draw.text((bx0 + pad - l, by0 + pad - t), text, font=f, fill=(0, 0, 0) if lum > 140 else (255, 255, 255))


# --------------------------------------------------------------------- loop
def _loop(index: int):
    global _error, _latest
    try:
        import cv2
        import numpy as np
        from PIL import Image, ImageDraw
    except Exception as exc:
        _error = f"Camera labelling needs opencv-python, numpy and pillow ({exc})."
        _ready.set()
        return

    cap = _open_capture(index)
    if cap is None:
        _error = ("I couldn't open the camera. Another app may be using it "
                  "(for example hand gesture control) — close that and try again.")
        _ready.set()
        return
    path = _find_cascade()
    cascade = cv2.CascadeClassifier(path) if path else None
    if cascade is None or cascade.empty():
        _error = ("I couldn't load the face detector (it needs a one-time download, "
                  "so check your internet connection and try again).")
        cap.release()
        _ready.set()
        return

    tracked = None            # smoothed [x, y, w, h] of the main face
    missed = 0
    multi, multi_age = [], 0
    n = 0
    bad_reads = 0
    _ready.set()
    try:
        while not _stop.is_set():
            ok, frame = cap.read()
            if not ok or frame is None:
                bad_reads += 1
                if bad_reads > 30:
                    break
                time.sleep(0.03)
                continue
            bad_reads = 0
            with _lock:
                cfg = dict(_cfg, texts=list(_cfg["texts"]))
            if cfg["mirror"]:
                frame = cv2.flip(frame, 1)
            H, W = frame.shape[:2]

            if cfg["label"] is not None or cfg["all_faces"]:
                if n % 2 == 0:                                       # detect every other frame
                    sc = 640.0 / W if W > 640 else 1.0
                    gray = cv2.cvtColor(cv2.resize(frame, None, fx=sc, fy=sc), cv2.COLOR_BGR2GRAY)
                    found = cascade.detectMultiScale(gray, 1.1, 4, minSize=(28, 28))
                    if len(found) == 0:                              # dim room? retry with boosted contrast
                        found = cascade.detectMultiScale(cv2.equalizeHist(gray), 1.1, 4, minSize=(28, 28))
                    found = [tuple(int(v / sc) for v in f) for f in found]
                    if found:
                        main = max(found, key=lambda f: f[2] * f[3])
                        if tracked is None:
                            tracked = list(main)
                        else:                                        # exponential smoothing = no jitter
                            tracked = [t + 0.45 * (m - t) for t, m in zip(tracked, main)]
                        missed = 0
                        multi, multi_age = found, 0
                    else:
                        missed += 1
                        multi_age += 1
                        if missed > 20:
                            tracked = None
                        if multi_age > 6:
                            multi = []
            else:
                tracked, multi = None, []
            n += 1

            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            draw = ImageDraw.Draw(img)
            color = cfg["color"]
            if cfg["all_faces"] and multi:
                for k, f in enumerate(sorted(multi, key=lambda f: f[0])):
                    _draw_tag(draw, cfg["label"] if (cfg["label"] and k == 0 and len(multi) == 1)
                              else (f"{cfg['label']} {k + 1}" if cfg["label"] else f"Face {k + 1}"), f, color, W, H)
            elif cfg["label"] is not None and tracked is not None:
                _draw_tag(draw, cfg["label"], tuple(int(v) for v in tracked), color, W, H)

            for t in cfg["texts"]:
                f = _font(int(t["size"]), t["text"])
                pos = (t["x"] / 100.0 * W, t["y"] / 100.0 * H)
                draw.text(pos, t["text"], font=f, fill=t["color"], anchor="mm",
                          stroke_width=max(2, int(t["size"]) // 14), stroke_fill=(0, 0, 0))

            draw.text((10, H - 24), "Techie  •  Q / Esc to close", font=_font(14), fill=(200, 200, 200))
            out = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
            _latest = out
            cv2.imshow(WIN, out)
            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q"), ord("Q")):
                break
            if n > 15 and cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
                break                                               # user closed the window
    finally:
        cap.release()
        try:
            cv2.destroyWindow(WIN)
            cv2.waitKey(1)
        except Exception:
            pass
        _stop.set()


# ---------------------------------------------------------------- public API
def _running() -> bool:
    return _thread is not None and _thread.is_alive()


def _ensure_running(index: int) -> str | None:
    """Start the camera window if it isn't open. Returns an error string or None."""
    global _thread, _error
    if _running():
        return None
    _stop.clear()
    _ready.clear()
    _error = None
    _thread = threading.Thread(target=_loop, args=(index,), daemon=True)
    _thread.start()
    if not _ready.wait(timeout=10):
        return "The camera took too long to start."
    if _error:
        return _error
    return None


def camera_label(parameters: dict, response=None, player=None, session_memory=None) -> str:
    """
    parameters:
        action    : label (default) | text | clear | snapshot | stop | status
        label     : name to attach to the user's face, e.g. "Garv"
        text      : free text to write on the camera picture (action=text)
        color     : colour name or hex
        x, y      : position of free text in % of the frame (default 50, 50)
        size      : free-text font size in pixels (default 48)
        all_faces : label every face instead of just the main one
        mirror    : mirror the picture like a selfie view (default true)
        camera_index : which camera (default 0)
    """
    p = {k: v for k, v in (parameters or {}).items() if v is not None}
    action = str(p.get("action") or "label").lower()
    idx = int(p.get("camera_index") or 0)

    if action == "stop":
        if not _running():
            return "The camera isn't open."
        _stop.set()
        _thread.join(timeout=3)
        return "Camera closed."

    if action == "status":
        if not _running():
            return "The camera is closed."
        with _lock:
            return (f"Camera open. Face label: {_cfg['label']!r}. "
                    f"Free texts: {[t['text'] for t in _cfg['texts']]}.")

    if action == "snapshot":
        if not _running() or _latest is None:
            return "The camera isn't open — nothing to photograph."
        import cv2
        folder = Path.home() / "Pictures"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"Techie_camera_{datetime.now():%Y%m%d_%H%M%S}.jpg"
        cv2.imwrite(str(path), _latest)
        return f"Photo saved to {path}."

    if action == "clear":
        with _lock:
            _cfg["label"] = None
            _cfg["texts"].clear()
        return "Removed the label and text from the camera." if _running() else "Nothing to remove."

    if action not in ("label", "text"):
        return f"I don't know the camera action '{action}'."

    # --- label / text: make sure the camera is open first
    with _lock:
        if "mirror" in p:
            _cfg["mirror"] = bool(p["mirror"])
        if "all_faces" in p:
            _cfg["all_faces"] = bool(p["all_faces"])
        if p.get("color") and action == "label":
            _cfg["color"] = _rgb(p["color"])
    err = _ensure_running(idx)
    if err:
        return err

    if action == "label":
        name = str(p.get("label") or p.get("text") or "").strip()
        if not name:
            return "Tell me what to label you as."
        with _lock:
            _cfg["label"] = name
        return (f"Labelling {'all faces' if _cfg['all_faces'] else 'you'} as '{name}' on the camera. "
                "The tag follows your face — look at the camera if it doesn't appear.")

    text = str(p.get("text") or p.get("label") or "").strip()
    if not text:
        return "Tell me what to write on the camera."
    item = {"text": text, "x": float(p.get("x", 50)), "y": float(p.get("y", 50)),
            "size": float(p.get("size") or 48), "color": _rgb(p.get("color"), (255, 255, 255))}
    with _lock:
        _cfg["texts"].append(item)
    return f"Wrote '{text}' on the camera at {item['x']:.0f}%,{item['y']:.0f}%."