"""
Unit tests for the Techie Vision engine — pure, no network calls.

Covers image validation / compression (prepare_image) and the prompt
constants. Gemini API calls themselves are exercised by hand (they need
a live key); the provider error-mapping is a small pure function.
"""

import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import PIL.Image

from vision.engine import (
    prepare_image,
    VisionError,
    VISION_SYSTEM_PROMPT,
    DEFAULT_QUESTION,
    VISION_MAX_RAW_BYTES,
    VISION_MAX_DIM,
    _classify_error,
)


def _make_png(w=1200, h=800, color=(12, 120, 200), mode="RGB"):
    img = PIL.Image.new(mode, (w, h), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestPrepareImage(unittest.TestCase):

    def test_png_becomes_readable_jpeg(self):
        data, mime = prepare_image(_make_png(), "shot.png")
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(data)
        PIL.Image.open(io.BytesIO(data)).verify()

    def test_large_image_downscaled(self):
        data, _ = prepare_image(_make_png(4000, 3000), "big.png")
        img = PIL.Image.open(io.BytesIO(data))
        self.assertLessEqual(max(img.size), VISION_MAX_DIM)

    def test_invalid_extension_rejected(self):
        with self.assertRaises(VisionError) as ctx:
            prepare_image(b"junk", "notes.txt")
        self.assertEqual(ctx.exception.kind, "invalid_type")

    def test_oversized_rejected(self):
        with self.assertRaises(VisionError) as ctx:
            prepare_image(b"x" * (VISION_MAX_RAW_BYTES + 1), "big.png")
        self.assertEqual(ctx.exception.kind, "too_large")

    def test_corrupted_image_rejected(self):
        with self.assertRaises(VisionError) as ctx:
            prepare_image(b"this is definitely not an image", "x.png")
        self.assertEqual(ctx.exception.kind, "unsupported")

    def test_empty_rejected(self):
        with self.assertRaises(VisionError):
            prepare_image(b"", "x.png")

    def test_transparency_flattened(self):
        data, _ = prepare_image(_make_png(mode="RGBA"), "alpha.png")
        PIL.Image.open(io.BytesIO(data)).convert("RGB")

    def test_prompt_and_default_question_are_sane(self):
        self.assertIn("Vision Engine", VISION_SYSTEM_PROMPT)
        self.assertIn("Never pretend to see", VISION_SYSTEM_PROMPT)
        self.assertTrue(DEFAULT_QUESTION.strip())


class TestErrorClassification(unittest.TestCase):

    def test_http_codes(self):
        class FakeError(Exception):
            def __init__(self, code, message):
                super().__init__(message)
                self.code = code
                self.message = message

        self.assertEqual(_classify_error(FakeError(401, "unauthorized")).kind, "auth")
        self.assertEqual(_classify_error(FakeError(429, "quota")).kind, "rate_limit")
        self.assertEqual(_classify_error(FakeError(400, "bad")).kind, "unsupported")
        self.assertEqual(_classify_error(FakeError(503, "down")).kind, "server")

    def test_network_message(self):
        class FakeError(Exception):
            code = None
            message = "Connection refused"

        self.assertEqual(_classify_error(FakeError("x")).kind, "network")

    def test_timeout_message(self):
        class FakeError(Exception):
            code = None
            message = "Read timed out"

        self.assertEqual(_classify_error(FakeError("x")).kind, "timeout")

    def test_unknown_falls_back_to_server(self):
        class FakeError(Exception):
            code = None
            message = "something weird"

        self.assertEqual(_classify_error(FakeError("x")).kind, "server")


if __name__ == "__main__":
    unittest.main(verbosity=2)