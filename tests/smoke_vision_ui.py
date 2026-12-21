"""
Quick end-to-end smoke test for the Techie Vision UI wiring.

Instantiates the REAL JarvisUI off-screen (isolated storage), attaches a
synthesized image, submits it with a question, and verifies the vision
pipeline routes correctly — without making any network calls.
"""

import io
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import PIL.Image

import memory.conversation_manager as cm
from ui import JarvisUI


def main():
    tmp = tempfile.mkdtemp()
    cm.set_storage_dir(tmp)

    ui = JarvisUI("face.png")
    app = ui.root

    buf = io.BytesIO()
    PIL.Image.new("RGB", (900, 600), (30, 90, 160)).save(buf, format="PNG")
    png = buf.getvalue()

    vision_calls, text_calls = [], []
    done = threading.Event()

    def fake_vision(q, b, m, f):
        vision_calls.append((q, len(b), m, f))
        done.set()

    def fake_text(t):
        text_calls.append(t)

    ui.set_vision_command_callback(fake_vision)
    ui.set_text_command_callback(fake_text)
    app.update()

    # 1) attach an image -> preview shows
    ui._attach_image_bytes(png, "shot.png")
    app.update()
    assert ui._attached is not None and ui._attached["mime"] == "image/jpeg", "attach failed"
    assert ui.vision_preview.winfo_manager() == "pack", "preview not packed"
    assert ui.vision_bar.winfo_manager() == "place", "vision bar not placed"
    assert ui.status_text == "VISION ACTIVE", ui.status_text
    print("OK  attach + preview (jpeg:", len(ui._attached["bytes"]), "bytes)")

    # 2) image + question -> vision pipeline, attachment cleared
    ui.text_entry.insert(0, "Why am I getting this error?")
    ui._on_text_submit()
    app.update()
    assert not ui._attached, "attachment not cleared after send"
    done.wait(timeout=10)
    assert vision_calls and vision_calls[0][0] == "Why am I getting this error?", vision_calls
    assert vision_calls[0][2] == "image/jpeg"
    print("OK  image+question routed to vision pipeline")
    assert ui.status_text == "ANALYZING", ui.status_text
    print("OK  analyzing state set")

    # 3) invalid image -> friendly error, no crash
    ui._attach_image_bytes(b"not an image at all", "bad.png")
    app.update()
    assert ui._attached is None, "invalid image must not attach"
    assert "⚠️" in ui.vision_state.cget("text"), ui.vision_state.cget("text")
    print("OK  invalid image rejected with friendly error")

    # 4) plain text still goes to the text callback (existing behavior)
    ui.text_entry.insert(0, "hello jarvis")
    ui._on_text_submit()
    app.update()
    assert text_calls == ["hello jarvis"], text_calls
    print("OK  normal text chat untouched")

    # 5) quick action -> follow-up with cached image (no bytes passed)
    qdone = threading.Event()

    def fake_qa(q, b, m, f):
        assert b is None and m is None and f is None, (b, m, f)
        qdone.set()

    ui.set_vision_command_callback(fake_qa)
    ui._quick_action("Summarize the image content concisely.")
    qdone.wait(timeout=10)
    print("OK  quick action routes with cached image")

    ui._hide_vision_bar()
    app.update()
    print("SMOKE_OK")


if __name__ == "__main__":
    main()