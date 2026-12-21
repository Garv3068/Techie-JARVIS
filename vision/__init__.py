"""
vision — Techie Vision Engine package.

Public API:
    VisionEngine          — image analysis entry point
    VisionError           — typed failure (kind + friendly message)
    prepare_image         — validate + compress an upload to JPEG
    VISION_SYSTEM_PROMPT  — the Techie Vision instruction
"""

from .engine import (
    VisionEngine,
    VisionError,
    VisionProvider,
    GeminiVisionProvider,
    prepare_image,
    VISION_SYSTEM_PROMPT,
)

__all__ = [
    "VisionEngine",
    "VisionError",
    "VisionProvider",
    "GeminiVisionProvider",
    "prepare_image",
    "VISION_SYSTEM_PROMPT",
]