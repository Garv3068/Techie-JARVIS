"""
vision/engine.py — Techie Vision Engine
========================================
Modular image-analysis core for J.A.R.V.I.S.

  Upload → prepare_image() → VisionEngine.analyze() → Gemini (multimodal)
                                                          │
                                                          ▼
                                                     analysis text

Design goals
------------
* Provider-agnostic: `VisionProvider` is a tiny interface, so a local
  Ollama / other provider can be swapped in later without touching the UI.
* The engine never stores images to disk — analysis is stateless, and any
  image context lives in the caller's in-memory cache + the conversation
  transcript (see main.py).
* Errors are typed (`VisionError.kind`) so the UI can show friendly,
  actionable messages — and never an API key or request internals.

Future extensibility (not implemented): image categories, OCR mode,
provider config in config/api_keys.json, local models, video frames.
"""

import io
import json
import sys
import threading
from pathlib import Path

try:
    import PIL.Image
    _PIL_OK = True
except ImportError:
    _PIL_OK = False

from google import genai
from google.genai import types


# ── constants ─────────────────────────────────────────────────────────────────
def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

VISION_MODEL        = "gemini-2.5-flash"
VISION_MAX_RAW_BYTES = 12 * 1024 * 1024   # 12 MB — raw upload cap
VISION_MAX_DIM      = 1600                # longest side after downscale
VISION_JPEG_Q       = 82                  # quality kept high for text/code OCR
ALLOWED_EXTS        = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}

DEFAULT_QUESTION = (
    "Analyze this image and give me a useful, structured summary of what it "
    "shows. If it contains text, code, an error, or handwriting, read it "
    "accurately and point out anything important."
)


# ── errors ────────────────────────────────────────────────────────────────────
class VisionError(Exception):
    """Typed failure the UI can translate into friendly messages."""

    # kinds: invalid_type | too_large | unsupported | auth | rate_limit |
    #        server | network | timeout | empty | blocked
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind    = kind
        self.message = message


# ── vision system prompt (Techie Vision instruction) ─────────────────────────
VISION_SYSTEM_PROMPT = (
    "You are Techie's Vision Engine — the image-analysis core of JARVIS, "
    "a desktop AI assistant. Analyze uploaded images carefully and provide "
    "useful, grounded answers.\n\n"
    "Your responsibilities:\n"
    "1. Determine what type of image you received (screenshot, code, "
    "document/notes, handwriting, chart/graph, diagram, or photograph).\n"
    "2. Identify the important visible elements.\n"
    "3. Read visible text when possible — error messages, code, labels, "
    "questions, terminal output.\n"
    "4. Understand screenshots, code, documents, diagrams, charts and "
    "photographs.\n"
    "5. Answer the user's question using information actually visible in "
    "the image.\n"
    "6. If there is an error, explain the likely cause and provide a "
    "practical solution.\n"
    "7. If code is visible, preserve the visible code accurately before "
    "suggesting corrections — never rewrite invisible parts.\n"
    "8. If text is unclear, explicitly say which parts are uncertain "
    "instead of inventing them.\n"
    "9. Separate observations from assumptions.\n"
    "10. Never pretend to see something that is not visible.\n"
    "11. Keep responses structured and easy to understand.\n"
    "12. Adapt the response to the image type.\n\n"
    "For screenshots with errors: state the detected error, the likely "
    "cause, and a practical fix. For code: say what it does, what is wrong, "
    "why, then give corrected code and explain it. For charts: identify the "
    "chart type, axes, labels and trends, and never invent numbers you "
    "cannot reliably read. For documents/notes: extract the text and give "
    "a summary plus important points. For handwriting: read what you can "
    "and explicitly flag uncertain parts.\n\n"
    "When appropriate, structure the response with these sections:\n"
    "### What I see\n"
    "### Analysis\n"
    "### Problem\n"
    "### Why it happens\n"
    "### Solution\n"
    "### Next steps\n\n"
    "For simple images, do not produce an unnecessarily long report — be "
    "concise and useful. Address the user as 'sir'."
)


# ── image preparation (validate + compress) ──────────────────────────────────
def prepare_image(data: bytes, filename: str = "") -> tuple:
    """
    Validate and compress an uploaded image.

    Returns (jpeg_bytes, "image/jpeg") ready for the model API.
    Raises VisionError for invalid type / too large / unreadable data.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise VisionError("invalid_type", "The file appears to be empty.")

    ext = Path(filename or "image").suffix.lower()
    if ext and ext not in ALLOWED_EXTS:
        raise VisionError(
            "invalid_type",
            f"Unsupported format “{ext or 'unknown'}”. "
            "Use JPG, PNG or WEBP.",
        )

    if len(data) > VISION_MAX_RAW_BYTES:
        raise VisionError(
            "too_large",
            "That image is larger than 12 MB — please use a smaller file.",
        )

    if not _PIL_OK:
        raise VisionError("unsupported", "Image processing (Pillow) is unavailable.")

    try:
        img = PIL.Image.open(io.BytesIO(bytes(data)))
        img.load()
        fmt = (img.format or "").upper()
        if fmt in ("HEIC", "HEIF"):
            raise VisionError(
                "unsupported",
                "HEIC/HEIF images need extra support — please save as JPG or PNG first.",
            )
        # flatten transparency onto a dark background (matches the JARVIS theme)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = PIL.Image.new("RGB", img.size, (4, 12, 16))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        img.thumbnail((VISION_MAX_DIM, VISION_MAX_DIM), PIL.Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=VISION_JPEG_Q, optimize=False)
        return buf.getvalue(), "image/jpeg"
    except VisionError:
        raise
    except Exception as e:
        raise VisionError(
            "unsupported",
            f"Could not read this image ({e}). Is it corrupted or an unsupported format?",
        )


# ── provider interface ────────────────────────────────────────────────────────
class VisionProvider:
    """Interface every vision backend implements."""

    def analyze(self, image_bytes: bytes, mime_type: str,
                question: str, system_prompt: str) -> str:
        raise NotImplementedError


def _get_api_key() -> str:
    try:
        with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
            keys = json.load(f)
        key = keys.get("gemini_api_key", "")
        if not key:
            raise ValueError("gemini_api_key not found")
        return key
    except Exception as e:
        raise VisionError("auth", f"Could not load the Gemini API key: {e}")


def _vision_model() -> str:
    """Model name, overridable via config/api_keys.json → "vision_model"."""
    try:
        with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        m = str(cfg.get("vision_model", "")).strip()
        return m or VISION_MODEL
    except Exception:
        return VISION_MODEL


def _classify_error(e: Exception) -> VisionError:
    """Map a google-genai / network exception to a friendly VisionError."""
    code = getattr(e, "code", None)
    msg  = str(getattr(e, "message", None) or e)
    if isinstance(code, int):
        if code in (400, 404):
            return VisionError("unsupported",
                               "Gemini rejected the image — it may be corrupted "
                               "or in an unsupported format.")
        if code in (401, 403):
            return VisionError("auth",
                               "The Gemini API key is invalid or missing. "
                               "Check config/api_keys.json and restart.")
        if code == 429:
            return VisionError("rate_limit",
                               "Rate limit reached — wait a moment and retry.")
        if code >= 500:
            return VisionError("server",
                               "Gemini's servers hiccuped — please retry.")
    low = msg.lower()
    if any(k in low for k in ("timeout", "timed out", "read timed out")):
        return VisionError("timeout", "The request timed out — please retry.")
    if any(k in low for k in ("connection", "network", "resolve", "dns",
                              "refused", "unreachable")):
        return VisionError("network",
                           "Network problem reaching Gemini — check your "
                           "connection and retry.")
    if any(k in low for k in ("blocked", "safety", "prompt_feedback")):
        return VisionError("blocked",
                           "Gemini declined to analyze this image (content "
                           "policy). Try a different image.")
    return VisionError("server", f"Analysis failed: {msg[:160]}")


class GeminiVisionProvider(VisionProvider):
    """Gemini multimodal provider (google-genai, non-live generate call)."""

    def __init__(self, api_key: str, model: str):
        self._client = genai.Client(
            api_key=api_key,
            http_options={"api_version": "v1beta"},
        )
        self._model = model

    def analyze(self, image_bytes: bytes, mime_type: str,
                question: str, system_prompt: str) -> str:
        try:
            resp = self._client.models.generate_content(
                model=self._model,
                contents=types.Content(parts=[
                    types.Part(text=question),
                    types.Part(inline_data=types.Blob(
                        mime_type=mime_type, data=image_bytes)),
                ]),
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.3,
                    max_output_tokens=4096,
                ),
            )
        except Exception as e:
            raise _classify_error(e)

        text = (getattr(resp, "text", None) or "").strip()
        if not text:
            # blocked by safety filters, or an empty generation
            feedback = getattr(resp, "prompt_feedback", None)
            reason = getattr(feedback, "block_reason", None)
            if reason:
                raise VisionError(
                    "blocked",
                    "Gemini declined to analyze this image (content policy). "
                    "Try a different image.",
                )
            raise VisionError("empty",
                              "The model returned an empty response — please retry.")
        return text


# ── public engine ─────────────────────────────────────────────────────────────
class VisionEngine:
    """
    High-level image analysis entry point.

        engine = VisionEngine()            # uses config key + default model
        text   = engine.analyze(jpeg_bytes, question, mime_type="image/jpeg")

    A single in-process lock serialises calls so overlapping requests
    (e.g. quick-action spam) can never corrupt provider state.
    """

    def __init__(self, provider: VisionProvider = None):
        self._provider = provider or GeminiVisionProvider(
            _get_api_key(), _vision_model())
        self._lock = threading.Lock()

    @property
    def provider(self) -> VisionProvider:
        return self._provider

    def analyze(self, image_bytes: bytes, question: str = "",
                mime_type: str = "image/jpeg") -> str:
        q = (question or "").strip() or DEFAULT_QUESTION
        with self._lock:
            return self._provider.analyze(
                image_bytes, mime_type, q, VISION_SYSTEM_PROMPT)