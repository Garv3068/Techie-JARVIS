"""
draw_on_screen — one general tool for drawing / writing on the screen OR on the
live camera picture, and for editing it afterwards.

The drawing happens in a separate process (actions/_draw_overlay.py) so it never
conflicts with the main UI's Tk loop. That process remembers every object, so
follow-ups like "make it taller" modify what is already there.

There is deliberately no per-feature code here. Anything new is described as data:
  * flat parameters for one object        {"shape": "cube", "color": "red"}
  * `ops` = JSON list of such objects     for scenes / several things at once
  * `extra` = JSON object of advanced fields (vertices, edges, points, rotation_*, ...)
"""
import json
import subprocess
import sys
import threading
from pathlib import Path

_SCRIPT = Path(__file__).with_name("_draw_overlay.py")
_proc: subprocess.Popen | None = None
_mode: str | None = None
_lock = threading.Lock()
_TIMEOUT = 10.0
_MAX_OPS = 40


def _alive() -> bool:
    return _proc is not None and _proc.poll() is None


def _readline_timeout(proc, timeout):
    out = []
    t = threading.Thread(target=lambda: out.append(proc.stdout.readline()), daemon=True)
    t.start()
    t.join(timeout)
    return out[0] if out else None


def _surface(params: dict) -> str | None:
    """Which kind of canvas the caller asked for: overlay | window | camera (None = not specified)."""
    s = str(params.get("surface") or "").lower()
    m = str(params.get("mode") or "").lower()
    if s in ("camera", "webcam", "cam"):
        return "camera"
    if s in ("window",) or m == "window":
        return "window"
    if s in ("screen", "overlay") or m == "overlay":
        return "overlay"
    return None


def _start(mode: str) -> str | None:
    """Launch the canvas process. Returns an error string or None."""
    global _proc, _mode
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        _proc = subprocess.Popen(
            [sys.executable, str(_SCRIPT), mode],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1, creationflags=flags,
        )
    except Exception as exc:
        return f"Couldn't start the canvas: {exc}"
    line = _readline_timeout(_proc, 20 if mode == "camera" else _TIMEOUT)
    reply = None
    try:
        reply = json.loads(line) if line else None
    except json.JSONDecodeError:
        pass
    if not reply or not reply.get("ok"):
        why = (reply or {}).get("msg") or ""
        if not why and _proc.poll() is not None:
            tail = (_proc.stderr.read() or "").strip().splitlines()[-1:]
            why = tail[0] if tail else ""
        _stop()
        return why or "The canvas failed to start."
    _mode = mode
    return None


def _stop():
    global _proc, _mode
    if _proc is not None:
        try:
            _proc.kill()
        except Exception:
            pass
    _proc, _mode = None, None


def _normalise(params: dict) -> dict:
    p = {k: v for k, v in (params or {}).items() if v is not None}
    p.pop("ops", None)
    extra = p.pop("extra", None)                      # advanced fields arrive as a JSON string
    if isinstance(extra, str) and extra.strip():
        try:
            extra = json.loads(extra)
        except json.JSONDecodeError:
            extra = None
    if isinstance(extra, dict):
        p.update({k: v for k, v in extra.items() if v is not None})
    return p


def _send_one(p: dict) -> str:
    """Send one command to the running canvas process. Caller holds the lock."""
    try:
        _proc.stdin.write(json.dumps(p) + "\n")
        _proc.stdin.flush()
    except Exception as exc:
        _stop()
        return f"Lost the canvas ({exc}). Ask me to draw it again."
    line = _readline_timeout(_proc, _TIMEOUT)
    if not line:
        if not _alive():
            _stop()
            return "The canvas was closed. Ask me to draw again and I'll reopen it."
        return "The canvas didn't respond in time."
    try:
        return json.loads(line).get("msg", "Done.")
    except json.JSONDecodeError:
        return "The canvas sent an unreadable reply."


def draw_on_screen(parameters: dict, response=None, player=None, session_memory=None) -> str:
    """
    One call = one object (flat params) or a whole scene (`ops`).

    Common parameters:
        action  : draw (default) | modify | remove | clear | list | snapshot | close
        surface : screen (default, transparent overlay on the desktop) | camera (live webcam) | window
        shape   : cube, box, pyramid, cylinder, cone, sphere, mesh, line, arrow, rect, square, circle,
                  ellipse, triangle, polygon, polyline, text, label, frame
        anchor  : "face" (camera only) keeps the object attached to the user's face;
                  "face:above|below|left|right|center" picks the side
        name, color, text, x, y (percent), width/height/depth (px), scale, solid, spin
        extra   : JSON string for anything else (vertices, edges, faces, points, rotation_*, ...)
        ops     : JSON list of objects with the same fields, applied in order
    Returns a description of what is on the canvas so the model can reason about it.
    """
    raw = dict(parameters or {})
    ops_raw = raw.get("ops")
    ops = None
    if ops_raw:
        try:
            ops = json.loads(ops_raw) if isinstance(ops_raw, str) else ops_raw
        except json.JSONDecodeError:
            return "The 'ops' field wasn't valid JSON. Send a JSON list of objects."
        if isinstance(ops, dict):
            ops = [ops]
        if not isinstance(ops, list) or not ops:
            return "The 'ops' field must be a non-empty JSON list."
        ops = ops[:_MAX_OPS]

    # shared top-level fields (surface, anchor, color...) apply to every op unless the op overrides them
    base = _normalise(raw)
    cmds = [{**base, **_normalise(o)} for o in ops] if ops else [base]
    for c in cmds:
        c.setdefault("action", "draw")
        c["action"] = str(c["action"]).lower()

    want = next((_surface(c) for c in cmds if _surface(c)), None)
    first = cmds[0]["action"]

    with _lock:
        if first == "close":
            if not _alive():
                return "The canvas isn't open."
            try:
                _proc.stdin.write(json.dumps({"action": "close"}) + "\n")
                _proc.stdin.flush()
            except Exception:
                pass
            _stop()
            return "Canvas closed."

        needs_new = (not _alive()) or (want is not None and want != _mode and any(c["action"] == "draw" for c in cmds))
        if needs_new:
            if not _alive() and not any(c["action"] == "draw" for c in cmds):
                return "There's nothing on the canvas yet - ask me to draw something first."
            if _alive():
                _stop()                               # switching surface starts a fresh canvas
            err = _start(want or "overlay")
            if err:
                return err

        replies = []
        for c in cmds:
            for k in ("surface", "mode"):
                c.pop(k, None)
            replies.append(_send_one(c))
            if not _alive():
                break
        return " ".join(replies) if len(replies) > 1 else replies[0]