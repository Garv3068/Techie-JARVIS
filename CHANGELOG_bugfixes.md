# Techie-JARVIS — Bugfix & Cleanup Pass

Applied against `main` as of the current HEAD. Two ways to use this:

1. Apply `techie-jarvis-bugfixes.patch` with `git apply techie-jarvis-bugfixes.patch`
   from your repo root, **or**
2. Drop in the individual files from this bundle over your existing ones.

Either way, review the diff before applying — especially the `actions/desktop.py`
security note below.

---

## Functional bugs fixed

- **`actions/flight_finder.py`** — `cabin_code` and `passengers` were computed
  in `_build_google_flights_url()` but never inserted into the actual URL, so
  asking for "business class" or "for 3 people" silently searched
  default economy/1-passenger flights. Now folded into the query text.

- **`main.py`** — `_get_api_key()` had a dead, unreachable duplicate
  `open()`/`return` block after the function's real return statement. Removed.

- **`main.py`** — `PROMPT_PATH` pointed at `core/prompt.txt`, which didn't
  exist anywhere in the repo, so the "custom system prompt" feature always
  silently fell back to the hardcoded default text. Added the missing file
  (with the same content as the fallback) so it's actually load-bearing now —
  edit `core/prompt.txt` and it'll take effect.

- **`memory/memory_manager.py`** — `_score_turn()` computed a `content_terms`
  token list every single turn and then never used it — pure wasted work.
  Looks like a half-finished "track recurring content words, not just slang"
  feature that never got wired into `tone["terms"]`. Removed the dead
  computation; the underlying `PHRASE_MIN_LEN` / `_STOP_WORDS` constants are
  left in place in case you want to finish that feature later.

- **`actions/code_helper.py`** — `_screen_debug_action()` base64-encoded a
  screenshot into `image_base64` and never used it (the raw bytes are what's
  actually sent to Gemini). Removed the dead encode.

- **`actions/web_search.py`** — in `_compare()`'s DuckDuckGo fallback path, a
  failed per-item search was silently swallowed and just rendered as an empty
  section with no explanation, indistinguishable from "no results." Now
  distinguishes "search failed for this item" from "no results found" and
  logs the actual per-item error.

## Security hardening

- **`actions/desktop.py`** — the natural-language "desktop task" feature has
  Gemini generate Python and `exec()`s it in a restricted namespace. The
  keyword blocklist checked for `subprocess`/`os.system`/etc., but `ctypes`
  was fully exposed in the exec globals — and `ctypes.windll` can call
  arbitrary Win32 APIs, including spawning processes, completely bypassing
  the subprocess blocklist. Added `windll`/`cdll`/`oledll`/`pydll` and
  dunder/`getattr`/`setattr`/`globals`/`locals`/`vars` to the blocklist,
  which closes the most direct escape routes (attribute-name-splitting
  tricks like `getattr(shutil, "rm"+"tree")` are also now caught).

  **Honest caveat:** substring-blocklisting LLM-generated code before
  `exec()`-ing it is inherently fragile — it's a blocklist, not a real
  sandbox, and I wouldn't stake anything sensitive on it being unbreakable.
  If this feature matters to you, the more robust fix is running generated
  code in a genuinely separate process (or container) with no dangerous
  modules importable at all, rather than trying to enumerate every dangerous
  string. Happy to build that out if you want it.

## Code quality (pyflakes-driven cleanup)

All of the following were flagged by `python -m pyflakes .` and are pure
no-behavior-change cleanup — the module now runs 100% clean under pyflakes:

- Removed unused imports: `re`, `time`, `update_memory`, top-level shadowed
  `get_queue` (main.py); `platform` (ui.py); `Path` (actions/send_message.py);
  `os` (actions/screen_processor.py); `threading`, `bs4.BeautifulSoup`
  (actions/youtube_video.py); `datetime` (actions/browser_control.py);
  duplicate local `numpy` import (actions/hand_gesture_control.py).
- Removed unused locals: `FW` in `ui.py`'s `_next_video_frame` (the
  resize-to-fill it was set up for actually happens later in
  `_draw_reactor`, so this was stale).
- Removed pointless `f"..."` prefixes on strings with no placeholders in
  `actions/browser_control.py`, `actions/code_helper.py`,
  `actions/weather_report.py`, `actions/computer_control.py`,
  `agent/executor.py`.
- Added a `.gitignore` (ignoring `__pycache__/`, `*.pyc`, and the large
  `JARVIS_FACE.mp4`) — worth adding since compiled bytecode was previously
  tracked in git. This doesn't untrack/delete anything already committed;
  run `git rm -r --cached __pycache__ agent/__pycache__ actions/__pycache__ memory/__pycache__`
  yourself if you want those actually removed from the repo.

## Verified

- `python -m pyflakes .` → clean (0 warnings, was 21).
- `python -m py_compile` on every `.py` file → all compile.
- No public function signatures changed; nothing here should require
  changes anywhere else in your code.

## Not touched (flagged for awareness, not fixed)

There are ~25 `except Exception: pass` blocks scattered through the actions
layer. Most are legitimate best-effort fallbacks (e.g., "try the registry
lookup, if it fails just move on to the next detection method") and are fine
as-is for a voice assistant that should never hard-crash mid-conversation.
I didn't touch those to avoid churn on working code — the two I did fix
(`web_search.py`'s comparison fallback) were cases where the silence was
actively misleading to the end user, not just internally defensive.
