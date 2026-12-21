"""
conversation_manager.py — persistent multi-conversation store for J.A.R.V.I.S
==============================================================================
Storage layout (all local — nothing ever leaves the machine):

  memory/conversations/
      conv_<id>.json      one file per conversation (atomic writes)
      _active.json        id of the conversation active at last exit
      _ui_state.json      sidebar layout prefs (expanded / collapsed)
      _migrated.flag      set once legacy chat_history/ sessions are imported

Conversation file schema:
  {
    "id":         "conv_ab12cd34",
    "title":      "Flask Werkzeug Error",
    "created_at": "2026-09-08T18:30:00",
    "updated_at": "2026-09-08T18:42:00",
    "messages": [ {"role": "user" | "assistant", "content": "...", "t": iso} ]
  }

Design notes:
  * The sidebar only ever receives metadata (id / title / timestamps /
    count). Full messages are read when a conversation is selected.
  * Writes are atomic (tmp file + os.replace) so a crash mid-save can
    never corrupt an existing conversation, and a user message is on
    disk before JARVIS even starts answering.
  * A corrupt file is renamed *.corrupt and skipped — one bad message
    can never take down the history or the UI.
  * This module is deliberately separate from long-term JARVIS memory
    (memory_manager.py / memory_extractor.py). Deleting a conversation
    never erases long-term memory, and long-term memory is never
    duplicated into conversations.
  * Extensible: extra metadata (pinned / tags / folder / summary) can be
    added to the per-conversation JSON without touching this module's
    public API.
"""

import json
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from threading import RLock


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR    = get_base_dir()
CONV_DIR    = BASE_DIR / "memory" / "conversations"
ACTIVE_FILE = CONV_DIR / "_active.json"
STATE_FILE  = CONV_DIR / "_ui_state.json"

MAX_TITLE_LEN  = 40
MAX_STORED_TITLE_LEN = 80
CONTEXT_MAX_TURNS    = 24

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")

_lock        = RLock()
_loaded      = False
_active_id   = None
_meta_cache  = None
_meta_dirty  = True

# ── words stripped when auto-generating a title ──────────────────────────────
_FILLER_WORDS = {
    "a", "an", "the", "and", "or", "but", "so", "if", "then", "else",
    "when", "what", "which", "who", "whom", "why", "how", "where",
    "is", "are", "was", "were", "be", "been", "being", "am",
    "do", "does", "did", "doing", "have", "has", "had",
    "can", "could", "should", "would", "will", "shall", "may", "might", "must",
    "i", "im", "me", "my", "mine", "we", "us", "our",
    "you", "your", "yours", "he", "she", "it", "its", "they", "them",
    "this", "that", "these", "those", "there", "here",
    "of", "on", "in", "at", "by", "for", "with", "about", "into", "to", "from",
    "up", "down", "out", "over", "under", "again",
    "please", "hey", "hi", "hello", "jarvis", "just", "some", "any",
    "give", "giving", "tell", "say", "said", "want", "wants", "need", "needs",
    "know", "like", "get", "got", "make", "made", "let", "lets",
    "help", "try", "trying", "use", "using",
}


# ── low-level helpers ─────────────────────────────────────────────────────────
def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id() -> str:
    return f"conv_{uuid.uuid4().hex[:12]}"


def _conv_path(cid: str) -> Path:
    if not _ID_RE.match(cid or ""):
        raise ValueError(f"invalid conversation id: {cid!r}")
    return CONV_DIR / f"{cid}.json"


def _atomic_write_json(path: Path, data: dict) -> None:
    """Write JSON so a crash mid-write can never corrupt the previous file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    tmp.replace(path)


def _read_conv_file(path: Path):
    """Load one conversation file; quarantine corrupt files instead of dying."""
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not a conversation object")
        return data
    except Exception as e:
        quarantine = path.with_suffix(path.suffix + ".corrupt")
        try:
            path.replace(quarantine)
            print(f"[Conversations] corrupt file quarantined: "
                  f"{path.name} -> {quarantine.name} ({e})")
        except Exception:
            print(f"[Conversations] unreadable file skipped: {path.name} ({e})")
        return None


def _conv_exists(cid: str) -> bool:
    try:
        return _conv_path(cid).exists()
    except ValueError:
        return False


def _save_active() -> None:
    try:
        CONV_DIR.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(ACTIVE_FILE, {"id": _active_id or ""})
    except Exception as e:
        print(f"[Conversations] ⚠️ could not persist active id: {e}")


def _ensure_loaded() -> None:
    """One-time init: import legacy history, restore last active conversation."""
    global _loaded, _active_id
    if _loaded:
        return
    _loaded = True
    _migrate_legacy()
    _active_id = None
    try:
        if ACTIVE_FILE.exists():
            data = json.loads(ACTIVE_FILE.read_text(encoding="utf-8"))
            cid = str(data.get("id", ""))
            if _ID_RE.match(cid):
                _active_id = cid
    except Exception:
        pass
    # A saved id with no file yet is a *pending* conversation — keep it.


def _migrate_legacy() -> None:
    """One-time import of the previous build's memory/chat_history JSONL files."""
    try:
        CONV_DIR.mkdir(parents=True, exist_ok=True)
        flag = CONV_DIR / "_migrated.flag"
        if flag.exists():
            return
        legacy = BASE_DIR / "memory" / "chat_history"
        if legacy.exists() and any(legacy.glob("session_*.jsonl")):
            print("[Conversations] migrating legacy chat_history …")
            for p in sorted(legacy.glob("session_*.jsonl")):
                msgs, first_user = [], ""
                try:
                    for line in p.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            e = json.loads(line)
                        except Exception:
                            continue
                        txt = str(e.get("text", "")).strip()
                        if not txt:
                            continue
                        role = "user" if e.get("role") == "user" else "assistant"
                        if role == "user" and not first_user:
                            first_user = txt
                        msgs.append({
                            "role":    role,
                            "content": txt,
                            "t":       str(e.get("t", "")),
                        })
                except Exception:
                    continue
                if not msgs:
                    continue
                safe = re.sub(r"[^A-Za-z0-9_\-]", "",
                              p.stem.replace("session_", ""))[:40]
                conv = {
                    "id":         f"conv_legacy_{safe}",
                    "title":      generate_title(first_user) or "Imported Session",
                    "created_at": msgs[0]["t"]  or _now_iso(),
                    "updated_at": msgs[-1]["t"] or _now_iso(),
                    "messages":   msgs,
                }
                _atomic_write_json(_conv_path(conv["id"]), conv)
        flag.write_text("migrated", encoding="utf-8")
    except Exception as e:
        print(f"[Conversations] legacy import skipped: {e}")


# ── titles ────────────────────────────────────────────────────────────────────
def generate_title(text: str) -> str:
    """
    Derive a short, useful title from the first meaningful user message.
    e.g. "Why is my Flask app giving a Werkzeug error?" → "Flask App Werkzeug Error"
    """
    text = (text or "").strip().strip("?!.\"'")
    if not text:
        return ""
    words = re.findall(r"[A-Za-z0-9][\w\-']*", text)
    keep  = [w for w in words if w.lower() not in _FILLER_WORDS]
    if not keep:
        keep = words[:3]
    title, length = [], 0
    for w in keep:
        add = len(w) + (1 if title else 0)
        if title and length + add > MAX_TITLE_LEN:
            break
        title.append(w)
        length += add
    if not title:
        return text[:MAX_TITLE_LEN]
    return " ".join(w if any(c.isupper() for c in w) else w.capitalize()
                    for w in title)


# ── metadata scan (sidebar feed) ──────────────────────────────────────────────
def _scan_metadata() -> list:
    metas = []
    for p in sorted(CONV_DIR.glob("conv_*.json")):
        data = _read_conv_file(p)
        if not data:
            continue
        cid = data.get("id") if _ID_RE.match(str(data.get("id", ""))) else p.stem
        metas.append({
            "id":         cid,
            "title":      str(data.get("title") or "Untitled"),
            "created_at": str(data.get("created_at") or ""),
            "updated_at": str(data.get("updated_at") or ""),
            "count":      len(data.get("messages") or []),
        })
    metas.sort(key=lambda m: m["updated_at"], reverse=True)
    return metas


# ── public API ────────────────────────────────────────────────────────────────
def new_conversation() -> str:
    """
    Start a new conversation. The conversation is only *materialised* on
    disk when its first message is recorded — clicking the button
    repeatedly never creates empty conversations.
    """
    global _active_id
    with _lock:
        _ensure_loaded()
        if _active_id and not _conv_exists(_active_id):
            return _active_id              # reuse the still-empty pending one
        _active_id = _new_id()
        _save_active()
        return _active_id


def get_active():
    with _lock:
        _ensure_loaded()
        return _active_id


def set_active(cid: str) -> bool:
    """Make an existing conversation active. Returns False for unknown ids."""
    global _active_id
    with _lock:
        _ensure_loaded()
        if not _conv_exists(cid):
            return False
        _active_id = cid
        _save_active()
        return True


def record_turn(role: str, content: str) -> None:
    """
    Append one turn to the ACTIVE conversation and persist immediately
    (auto-save — the user's message is on disk before JARVIS replies).
    Creates the conversation file and auto-title on the first turn.
    """
    global _meta_dirty
    role = {"user": "user", "assistant": "assistant", "ai": "assistant"}.get(role)
    content = (content or "").strip()
    if not role or not content:
        return
    with _lock:
        _ensure_loaded()
        if not _active_id:
            new_conversation()
        path = _conv_path(_active_id)
        conv = _read_conv_file(path)
        if conv is None:
            now  = _now_iso()
            conv = {"id": _active_id, "title": "New Conversation",
                    "created_at": now, "updated_at": now, "messages": []}
        conv.setdefault("messages", []).append(
            {"role": role, "content": content, "t": _now_iso()})
        if role == "user" and (not conv.get("title") or
                               conv["title"] == "New Conversation"):
            conv["title"] = generate_title(content) or "New Conversation"
        conv["updated_at"] = conv["messages"][-1]["t"]
        _atomic_write_json(path, conv)
        _meta_dirty = True


def list_conversations() -> list:
    """Metadata (no messages) for the sidebar, newest-updated first."""
    global _meta_cache, _meta_dirty
    with _lock:
        _ensure_loaded()
        if _meta_dirty or _meta_cache is None:
            _meta_cache = _scan_metadata()
            _meta_dirty = False
        return [dict(m) for m in _meta_cache]


def search_conversations(query: str) -> list:
    """Metadata of conversations matching the query in title OR message text."""
    q = (query or "").strip().lower()
    if not q:
        return []
    with _lock:
        _ensure_loaded()
    out = []
    for p in sorted(CONV_DIR.glob("conv_*.json")):
        conv = _read_conv_file(p)
        if not conv:
            continue
        haystacks = [str(conv.get("title", ""))]
        haystacks += [str(m.get("content", ""))
                      for m in (conv.get("messages") or [])]
        if any(q in h.lower() for h in haystacks):
            cid = conv.get("id") if _ID_RE.match(str(conv.get("id", ""))) else p.stem
            out.append({
                "id":         cid,
                "title":      str(conv.get("title") or "Untitled"),
                "created_at": str(conv.get("created_at") or ""),
                "updated_at": str(conv.get("updated_at") or ""),
                "count":      len(conv.get("messages") or []),
            })
    out.sort(key=lambda m: m["updated_at"], reverse=True)
    return out


def load_conversation(cid: str):
    """Full conversation dict (with messages) or None if missing/invalid."""
    with _lock:
        _ensure_loaded()
    try:
        return _read_conv_file(_conv_path(cid))
    except ValueError:
        return None


def rename_conversation(cid: str, title: str) -> bool:
    global _meta_dirty
    title = (title or "").strip()[:MAX_STORED_TITLE_LEN]
    if not title:
        return False
    with _lock:
        _ensure_loaded()
        try:
            path = _conv_path(cid)
        except ValueError:
            return False
        conv = _read_conv_file(path)
        if conv is None:
            return False
        conv["title"] = title
        _atomic_write_json(path, conv)
        _meta_dirty = True
        return True


def delete_conversation(cid: str) -> str:
    """
    Delete one conversation (only ever the one requested). If it was the
    active one, the most recent remaining conversation becomes active —
    or a fresh pending id if none remain. Returns the new active id.
    """
    global _active_id, _meta_dirty
    with _lock:
        _ensure_loaded()
        try:
            path = _conv_path(cid)
        except ValueError:
            return _active_id or new_conversation()
        path.unlink(missing_ok=True)
        path.with_suffix(path.suffix + ".corrupt").unlink(missing_ok=True)
        if _active_id == cid:
            metas = _scan_metadata()
            _active_id = metas[0]["id"] if metas else _new_id()
            _save_active()
        _meta_dirty = True
        return _active_id


def build_context_block(cid: str = None, max_turns: int = CONTEXT_MAX_TURNS):
    """
    Transcript of the active (or given) conversation, formatted for
    injection into the model as silent context. None when there is
    nothing worth injecting. Only the *current* conversation is ever
    included — never every conversation.
    """
    with _lock:
        _ensure_loaded()
        target = cid or _active_id
    if not target or not _ID_RE.match(target):
        return None
    conv = _read_conv_file(_conv_path(target))
    if not conv or not conv.get("messages"):
        return None
    recent = conv["messages"][-max_turns:]
    lines = [f"{'User' if m.get('role') == 'user' else 'JARVIS'}: "
             f"{str(m.get('content', '')).strip()}"
             for m in recent if str(m.get("content", "")).strip()]
    if not lines:
        return None
    return (
        "[CONVERSATION CONTEXT — RESTORED]\n"
        "The transcript below is the recent history of the CURRENT conversation "
        "between the user and JARVIS, restored from persistent storage. "
        "Treat it as shared context: pronouns and follow-up questions refer to it. "
        "Do not repeat it, comment on it, or respond to this block — "
        "wait for the user's next message.\n\n"
        + "\n".join(lines)
        + "\n[END CONVERSATION CONTEXT]"
    )


# ── sidebar UI state persistence ──────────────────────────────────────────────
def load_ui_state() -> dict:
    try:
        if STATE_FILE.exists():
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_ui_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(STATE_FILE, state)
    except Exception as e:
        print(f"[Conversations] could not save UI state: {e}")


# ── test hook ─────────────────────────────────────────────────────────────────
def set_storage_dir(path) -> None:
    """Point the store at a scratch directory (unit tests)."""
    global CONV_DIR, ACTIVE_FILE, STATE_FILE, BASE_DIR, _lock
    global _loaded, _active_id, _meta_cache, _meta_dirty
    BASE_DIR    = Path(path)
    CONV_DIR    = BASE_DIR / "memory" / "conversations"
    ACTIVE_FILE = CONV_DIR / "_active.json"
    STATE_FILE  = CONV_DIR / "_ui_state.json"
    _lock       = RLock()
    _loaded     = False
    _active_id  = None
    _meta_cache = None
    _meta_dirty = True
