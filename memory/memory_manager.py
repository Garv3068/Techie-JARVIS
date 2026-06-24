"""
memory_manager.py  —  JARVIS long-term memory with tone/style tracking
=======================================================================
Stores everything in a single JSON file:
  memory/long_term.json

JSON schema (what actually hits disk — buffer stays in RAM):
{
  "identity":       { "name": {"value":"..."}, ... },
  "preferences":    { ... },
  "relationships":  { ... },
  "notes":          { ... },
  "tone": {
    "formality":      "casual|formal|mixed",
    "language":       "en|tr|hi|...",
    "uses_sir":       true|false,
    "humor":          "none|light|heavy",
    "verbosity":      "brief|normal|detailed",
    "terms":          ["bro", "dude", ...],
    "sample_phrases": ["yo jarvis", "mate"],
    "last_updated":   "2025-..."
  }
}

_turn_buffer NEVER touches the file. It lives in the module-level
_RAM_BUFFER variable and is lost on restart (that's fine — tone is
re-learned from the first few turns of any new session).
"""

import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock


# ── paths ──────────────────────────────────────────────────────────────────────
def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR    = get_base_dir()
MEMORY_PATH = BASE_DIR / "memory" / "long_term.json"
_lock       = Lock()

MAX_VALUE_LENGTH  = 300
MAX_TONE_TERMS    = 10   # cap on stored recurring slang terms
MAX_TONE_PHRASES  = 5    # cap on stored sample phrases
PHRASE_MIN_LEN    = 4    # ignore very short words when building phrases
TONE_WINDOW       = 30   # rolling turns kept in RAM for tone inference

# ── in-RAM turn buffer (never written to disk) ─────────────────────────────────
_RAM_BUFFER: list[dict] = []
_RAM_LOCK   = Lock()


# ── empty skeleton ─────────────────────────────────────────────────────────────
def _empty_memory() -> dict:
    return {
        "identity":      {},
        "preferences":   {},
        "relationships": {},
        "notes":         {},
        "tone": {
            "formality":      "unknown",
            "language":       "en",
            "uses_sir":       False,
            "humor":          "unknown",
            "verbosity":      "normal",
            "terms":          [],
            "sample_phrases": [],
            "last_updated":   None,
        }
    }


# ── load / save ────────────────────────────────────────────────────────────────
def load_memory() -> dict:
    if not MEMORY_PATH.exists():
        return _empty_memory()
    with _lock:
        try:
            data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                # Strip any leftover _turn_buffer that snuck in from old version
                if "tone" in data:
                    data["tone"].pop("_turn_buffer", None)
                else:
                    data["tone"] = _empty_memory()["tone"]
                return data
            return _empty_memory()
        except Exception as e:
            print(f"[Memory] ⚠️ Load error: {e}")
            return _empty_memory()


def save_memory(memory: dict) -> None:
    if not isinstance(memory, dict):
        return
    # Guarantee _turn_buffer never reaches disk
    if "tone" in memory:
        memory["tone"].pop("_turn_buffer", None)
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        MEMORY_PATH.write_text(
            json.dumps(memory, indent=2, ensure_ascii=False),
            encoding="utf-8"
        )


# ── helpers ────────────────────────────────────────────────────────────────────
def _truncate_value(val: str) -> str:
    if isinstance(val, str) and len(val) > MAX_VALUE_LENGTH:
        return val[:MAX_VALUE_LENGTH].rstrip() + "…"
    return val


def _recursive_update(target: dict, updates: dict) -> bool:
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, dict) and "value" not in value:
            if key not in target or not isinstance(target[key], dict):
                target[key] = {}
                changed = True
            if _recursive_update(target[key], value):
                changed = True
        else:
            if isinstance(value, dict) and "value" in value:
                entry = {"value": _truncate_value(str(value["value"]))}
            else:
                entry = {"value": _truncate_value(str(value))}
            if key not in target or target[key] != entry:
                target[key] = entry
                changed = True
    return changed


# ── public: update factual memory ─────────────────────────────────────────────
def update_memory(memory_update: dict) -> dict:
    """Merge a factual memory patch (identity / preferences / etc.)."""
    if not isinstance(memory_update, dict) or not memory_update:
        return load_memory()
    memory = load_memory()
    if _recursive_update(memory, memory_update):
        save_memory(memory)
        print(f"[Memory] 💾 Saved: {list(memory_update.keys())}")
    return memory


# ══════════════════════════════════════════════════════════════════════════════
#  TONE ENGINE  —  all scoring stays in RAM; only the aggregated result
#  (7 small fields) is written to long_term.json every 5 turns.
# ══════════════════════════════════════════════════════════════════════════════

_CASUAL_MARKERS = {
    "lol", "lmao", "haha", "omg", "bruh", "bro", "dude", "mate", "yo",
    "gonna", "wanna", "gotta", "ngl", "tbh", "fr", "lowkey", "highkey",
    "oof", "yikes", "nah", "yeah", "yep", "yup", "sup", "btw", "imo",
    "lan", "abi", "kanka", "ya", "hocam",   # Turkish casual
    "yaar", "bhai", "arre",                  # Hindi casual
}

_FORMAL_MARKERS = {
    "please", "kindly", "could you", "would you", "i would like",
    "could you please", "sir", "ma'am", "thank you", "regards",
    "certainly", "absolutely", "of course",
}

_HUMOR_MARKERS = {
    "lol", "lmao", "haha", "xd", "😂", "😄", "😆", "🤣", "rofl", "hehe",
}

_STOP_WORDS = {
    "this", "that", "with", "from", "have", "will", "what", "when",
    "where", "which", "they", "them", "their", "there", "then", "than",
    "just", "like", "your", "more", "some", "also", "into",
}


def _detect_language(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text): return "hi"
    if re.search(r"[\u0600-\u06FF]", text): return "ar"
    if re.search(r"[\u4E00-\u9FFF]", text): return "zh"
    if re.search(r"[\u3040-\u30FF]", text): return "ja"
    if re.search(r"[\u0410-\u044F]", text): return "ru"
    if re.search(r"[ğışöüçĞİŞÖÜÇ]",  text): return "tr"
    return "en"


def _score_turn(text: str) -> dict:
    """Score a single turn. Returns a compact dict — stays in RAM only."""
    lower     = text.lower()
    tokens    = re.findall(r"\b\w+\b", lower)
    token_set = set(tokens)

    casual_hits = token_set & _CASUAL_MARKERS
    formal_hits = {m for m in _FORMAL_MARKERS if m in lower}
    humor_hits  = token_set & _HUMOR_MARKERS

    word_count = len(tokens)
    verbosity  = "brief" if word_count <= 5 else ("detailed" if word_count > 20 else "normal")

    content_terms = [
        t for t in tokens
        if len(t) >= PHRASE_MIN_LEN and t not in _STOP_WORDS
    ]

    return {
        "fs":      len(formal_hits) - len(casual_hits),  # formality score
        "hh":      len(humor_hits),                       # humor hits
        "sir":     "sir" in token_set,
        "verb":    verbosity,
        "lang":    _detect_language(text),
        "cterms":  list(casual_hits),                     # slang terms seen
        "phrase":  text[:100] if 4 <= word_count <= 10 else "",
    }


def _aggregate_and_save(buf: list[dict]) -> None:
    """
    Recompute tone from the current buffer and write ONLY the 7 tone
    fields to disk. Called every 5 turns.
    """
    memory   = load_memory()
    tone     = memory.setdefault("tone", _empty_memory()["tone"])

    total_fs  = sum(s["fs"]  for s in buf)
    total_hh  = sum(s["hh"]  for s in buf)
    sir_count = sum(1 for s in buf if s["sir"])

    tone["formality"] = (
        "formal" if total_fs >= 3 else
        "casual" if total_fs <= -2 else
        "mixed"
    )
    tone["humor"]     = "heavy" if total_hh >= 8 else ("light" if total_hh >= 3 else "none")
    tone["uses_sir"]  = sir_count >= max(1, len(buf) // 4)
    tone["verbosity"] = Counter(s["verb"] for s in buf).most_common(1)[0][0]
    tone["language"]  = Counter(s["lang"] for s in buf).most_common(1)[0][0]

    # Slang / casual terms
    all_terms = []
    for s in buf:
        all_terms.extend(s["cterms"])
    tone["terms"] = [t for t, _ in Counter(all_terms).most_common(MAX_TONE_TERMS)]

    # Sample phrases (short, characteristic sentences)
    phrases: list[str] = []
    seen: set[str] = set()
    for s in reversed(buf):
        p = s["phrase"]
        if p and p not in seen:
            seen.add(p)
            phrases.append(p)
        if len(phrases) >= MAX_TONE_PHRASES:
            break
    tone["sample_phrases"] = list(reversed(phrases))

    tone["last_updated"] = datetime.now(timezone.utc).isoformat()
    memory["tone"] = tone
    save_memory(memory)   # _turn_buffer stripped inside save_memory
    print(
        f"[Memory] 🎨 Tone → formality={tone['formality']}  "
        f"humor={tone['humor']}  lang={tone['language']}  "
        f"terms={tone['terms'][:4]}"
    )


def update_tone(user_text: str) -> None:
    """
    Called once per user turn. Pure RAM work until every 5th turn,
    then aggregates and writes only the compact tone fields to disk.
    Buffer never touches long_term.json.
    """
    if not user_text or len(user_text.strip()) < 3:
        return

    score = _score_turn(user_text.strip())

    with _RAM_LOCK:
        _RAM_BUFFER.append(score)
        if len(_RAM_BUFFER) > TONE_WINDOW:
            del _RAM_BUFFER[:-TONE_WINDOW]
        buf_len = len(_RAM_BUFFER)
        snapshot = list(_RAM_BUFFER)  # copy for aggregation outside the lock

    if buf_len % 5 == 0:
        _aggregate_and_save(snapshot)


# ── public: format everything for the system prompt ───────────────────────────
def format_memory_for_prompt(memory: dict | None) -> str:
    if not memory:
        return ""

    lines: list[str] = []

    identity = memory.get("identity", {})
    for key in ("name", "age", "birthday", "city"):
        val = identity.get(key, {}).get("value")
        if val:
            lines.append(f"{key.title()}: {val}")

    prefs = memory.get("preferences", {})
    for i, (key, entry) in enumerate(prefs.items()):
        if i >= 5: break
        val = entry.get("value") if isinstance(entry, dict) else entry
        if val:
            lines.append(f"{key.replace('_', ' ').title()}: {val}")

    rels = memory.get("relationships", {})
    for i, (key, entry) in enumerate(rels.items()):
        if i >= 5: break
        val = entry.get("value") if isinstance(entry, dict) else entry
        if val:
            lines.append(f"{key.title()}: {val}")

    notes = memory.get("notes", {})
    for i, (key, entry) in enumerate(notes.items()):
        if i >= 5: break
        val = entry.get("value") if isinstance(entry, dict) else entry
        if val:
            lines.append(f"{key}: {val}")

    user_block = ""
    if lines:
        user_block = "[USER MEMORY]\n" + "\n".join(f"- {l}" for l in lines) + "\n"

    tone_block = _format_tone_for_prompt(memory.get("tone", {}))

    result = user_block + tone_block
    if len(result) > 1000:
        result = result[:997] + "…"
    return result


def _format_tone_for_prompt(tone: dict) -> str:
    if not tone or tone.get("formality") in (None, "unknown"):
        return ""

    parts: list[str] = []
    formality = tone.get("formality", "mixed")
    humor     = tone.get("humor",     "none")
    uses_sir  = tone.get("uses_sir",  False)
    verbosity = tone.get("verbosity", "normal")
    language  = tone.get("language",  "en")
    terms     = tone.get("terms",     [])
    phrases   = tone.get("sample_phrases", [])

    if formality == "casual":
        parts.append("TONE: User is casual. Match their relaxed style — drop stiff phrasing.")
    elif formality == "formal":
        parts.append("TONE: User prefers formal communication. Stay polished.")
    else:
        parts.append("TONE: User uses a mixed style. Adapt naturally.")

    if humor in ("light", "heavy"):
        parts.append("HUMOR: Light wit is welcome.")
    if uses_sir:
        parts.append('SIR: User appreciates "sir" where natural.')
    if verbosity == "brief":
        parts.append("VERBOSITY: Keep replies short — user prefers brevity.")
    elif verbosity == "detailed":
        parts.append("VERBOSITY: User likes thorough answers.")

    if language != "en":
        lang_names = {"tr": "Turkish", "hi": "Hindi", "ar": "Arabic",
                      "zh": "Chinese", "ja": "Japanese", "ru": "Russian"}
        lang_name = lang_names.get(language, language.upper())
        parts.append(f"LANGUAGE: Respond in {lang_name} unless they switch.")

    if terms:
        sample = ", ".join(f'"{t}"' for t in terms[:5])
        parts.append(f"USER TERMS: They say {sample} — mirror naturally.")

    if phrases:
        quoted = " / ".join(f'"{p}"' for p in phrases[:3])
        parts.append(f"THEIR VOICE: {quoted}")

    if not parts:
        return ""

    return "\n[COMMUNICATION STYLE]\n" + "\n".join(parts) + "\n"
