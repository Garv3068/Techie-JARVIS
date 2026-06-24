"""
memory_extractor.py — Batched memory extraction using a DEDICATED Gemini API key
==================================================================================
Design
------
- Keeps a rolling transcript buffer in RAM (user + JARVIS turns).
- Every N conversational turns (default 10), sends the WHOLE batch in
  ONE API call to a separate Gemini key (config: "memory_api_key").
- The model decides what's worth remembering (facts, preferences,
  relationships) and what's noise (small talk, one-off commands,
  weather checks, search queries) — noise is discarded, not stored.
- Identity corrections ("no, my name is X") still bypass the batch
  window and fire immediately, using the SAME dedicated key, so a
  correction is never lost waiting for the next batch.

Why a separate key
-------------------
- Keeps memory-extraction usage on its own quota/billing bucket,
  separate from the live voice/tool-calling session.
- If the memory key runs out of quota, the live assistant is
  unaffected (falls back to skipping extraction, not crashing).

Config file: config/api_keys.json
{
  "gemini_api_key":        "...",   ← used by the live session, planner, error handler
  "memory_api_key":        "...",   ← used ONLY by this module (optional)
}
If "memory_api_key" is missing, this module falls back to "gemini_api_key"
automatically so nothing breaks for users who haven't added a second key.
"""

import json
import re
import sys
import threading
from pathlib import Path

from memory.memory_manager import update_memory


# ── config ──────────────────────────────────────────────────────────────────
def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

BATCH_EVERY_N_TURNS = 10     # send a batch every 10 user turns
MAX_BATCH_CHARS      = 6000  # safety cap on transcript size sent per call
MEMORY_MODEL          = "gemini-embedding-2"   # cheap, fast, good enough for extraction


def _get_memory_api_key() -> str:
    """
    Returns the dedicated memory-extraction key.
    Falls back to the main gemini_api_key if "memory_api_key" isn't set.
    """
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg.get("memory_api_key") or cfg["gemini_api_key"]


# ── rolling transcript buffer (RAM only) ───────────────────────────────────
_BATCH_BUFFER: list[dict] = []   # [{"user": "...", "jarvis": "..."}, ...]
_BATCH_LOCK   = threading.Lock()
_turn_counter = 0
_counter_lock = threading.Lock()


EXTRACTOR_PROMPT = """You are the memory-curation module of JARVIS, a personal AI assistant.

You will receive a batch of recent conversation turns (user + assistant).
Your job: extract ONLY durable, useful facts about the user. Discard everything else.

KEEP (extract these):
- Identity: name, age, birthday, city, nationality
- Preferences: likes/dislikes, hobbies, favorite things, habits
- Relationships: family members, friends, colleagues, pets (with names/roles)
- Notes: job/occupation, important recurring context, goals, ongoing projects

DISCARD (never extract these):
- Small talk, greetings, filler ("hello", "thanks", "ok", "lol")
- One-off commands (open app, play music, set reminder, search query)
- Weather, search results, or any transient/contextual data
- Anything already obviously just task execution, not a fact about the user

RULES:
- If the user CORRECTS a previous fact (e.g. "no, my name is X" or "actually I'm 25 not 20"),
  extract the NEW corrected value — this OVERWRITES old data.
- Only extract facts EXPLICITLY stated by the user. Never infer or guess.
- If nothing in the batch is worth remembering, return {}.

Return ONLY valid JSON, no markdown, no explanation:
{
  "identity":      {"name": {"value": "..."}, "age": {"value": "..."}, "city": {"value": "..."}},
  "preferences":   {"hobby": {"value": "..."}},
  "relationships": {"brother": {"value": "..."}},
  "notes":         {"job": {"value": "..."}}
}
"""


def _format_batch(batch: list[dict]) -> str:
    lines = []
    for i, turn in enumerate(batch, 1):
        u = turn.get("user", "").strip()
        j = turn.get("jarvis", "").strip()
        if u:
            lines.append(f"[{i}] User: {u}")
        if j:
            lines.append(f"[{i}] Jarvis: {j}")
    return "\n".join(lines)[:MAX_BATCH_CHARS]


def _run_extraction(batch: list[dict]) -> None:
    """Fires ONE API call against the dedicated memory key for the whole batch."""
    if not batch:
        return

    transcript = _format_batch(batch)
    if not transcript.strip():
        return

    try:
        import google.generativeai as genai
        genai.configure(api_key=_get_memory_api_key())
        model = genai.GenerativeModel(
            model_name=MEMORY_MODEL,
            system_instruction=EXTRACTOR_PROMPT,
        )

        response = model.generate_content(
            f"Conversation batch:\n\n{transcript}\n\nJSON:"
        )
        raw = response.text.strip()
        raw = re.sub(r"```(?:json)?", "", raw).strip().rstrip("`").strip()

        if not raw or raw == "{}":
            print("[MemoryExtractor] 🧹 Batch reviewed — nothing worth keeping")
            return

        data = json.loads(raw)
        if data:
            update_memory(data)
            print(f"[MemoryExtractor] ✅ Extracted from {len(batch)}-turn batch: {list(data.keys())}")

    except json.JSONDecodeError as e:
        print(f"[MemoryExtractor] ⚠️ JSON parse failed: {e}")
    except Exception as e:
        if "429" not in str(e):
            print(f"[MemoryExtractor] ⚠️ {e}")


def _run_correction(user_text: str) -> None:
    """
    Immediate single-turn extraction for identity corrections.
    Uses the SAME dedicated memory key, but only sends 1 message
    instead of waiting for the next 10-turn batch.
    """
    try:
        import google.generativeai as genai
        genai.configure(api_key=_get_memory_api_key())
        model = genai.GenerativeModel(
            model_name=MEMORY_MODEL,
            system_instruction=EXTRACTOR_PROMPT,
        )
        response = model.generate_content(f"Conversation batch:\n\n[1] User: {user_text}\n\nJSON:")
        raw = re.sub(r"```(?:json)?", "", response.text.strip()).strip().rstrip("`").strip()
        if not raw or raw == "{}":
            return
        data = json.loads(raw)
        if data:
            update_memory(data)
            print(f"[MemoryExtractor] ⚡ Correction saved immediately: {list(data.keys())}")
    except json.JSONDecodeError:
        pass
    except Exception as e:
        if "429" not in str(e):
            print(f"[MemoryExtractor] ⚠️ {e}")


_CORRECTION_PATTERNS = [
    r"\bmy name is\b",
    r"\bcall me\b",
    r"\bi am called\b",
    r"\bname'?s?\s+is\b",
    r"\bno.{0,20}(wrong|incorrect|right).{0,30}name\b",
    r"\bname.{0,20}(wrong|incorrect)\b",
    r"\bactually.{0,20}name\b",
    r"\bmy\s+\w+\s+is\b",
    r"\bmera naam\b",
    r"\badım\b",
    r"\bismim\b",
]


def _is_identity_correction(text: str) -> bool:
    t = text.lower().strip()
    return any(re.search(p, t) for p in _CORRECTION_PATTERNS)


def record_turn(user_text: str, jarvis_text: str) -> None:
    """
    Call this once per conversational turn (from main.py).
    - Adds the turn to the rolling batch buffer (RAM only).
    - Every BATCH_EVERY_N_TURNS turns, fires ONE batched extraction call
      on the dedicated memory key, then clears the buffer.
    - Identity corrections fire immediately on a separate fast-path call,
      bypassing the batch window — never lost.
    """
    global _turn_counter

    user_text = (user_text or "").strip()
    if len(user_text) < 3:
        return

    # Fast-path: identity correction — fires immediately, doesn't wait for batch
    if _is_identity_correction(user_text):
        threading.Thread(target=_run_correction, args=(user_text,), daemon=True).start()
        # still add to the buffer so batch context stays accurate
        with _BATCH_LOCK:
            _BATCH_BUFFER.append({"user": user_text, "jarvis": jarvis_text or ""})
        return

    with _BATCH_LOCK:
        _BATCH_BUFFER.append({"user": user_text, "jarvis": jarvis_text or ""})

    with _counter_lock:
        _turn_counter += 1
        should_flush = (_turn_counter % BATCH_EVERY_N_TURNS == 0)

    if should_flush:
        with _BATCH_LOCK:
            batch = list(_BATCH_BUFFER)
            _BATCH_BUFFER.clear()
        threading.Thread(target=_run_extraction, args=(batch,), daemon=True).start()


def flush_now() -> None:
    """
    Force an immediate batch flush — useful for app shutdown,
    so the last (<10) turns aren't lost when the session ends.
    """
    with _BATCH_LOCK:
        batch = list(_BATCH_BUFFER)
        _BATCH_BUFFER.clear()
    if batch:
        threading.Thread(target=_run_extraction, args=(batch,), daemon=True).start()
