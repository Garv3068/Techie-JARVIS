import asyncio
import threading
import time
import base64
from PIL import ImageGrab
import io

class ScreenWatcher:
    """
    Continuously captures the screen and feeds it to the Gemini
    live session so Jarvis can proactively react to what's on screen.
    """
    def __init__(self, session_getter, speak_fn, interval=3.0):
        self.get_session = session_getter   # callable → current live session
        self.speak       = speak_fn
        self.interval    = interval         # seconds between captures
        self._running    = False
        self._thread     = None

    def start(self):
        self._running = True
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        print("[ScreenWatcher] 👁️  Started")

    def stop(self):
        self._running = False

    def _capture_frame(self) -> str:
        """Grab screen → base64 JPEG string."""
        img = ImageGrab.grab()
        img = img.resize((1280, 720))          # downscale to save tokens
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=60)
        return base64.b64encode(buf.getvalue()).decode()

    def _loop(self):
        while self._running:
            time.sleep(self.interval)
            session = self.get_session()
            if session is None:
                continue
            try:
                frame_b64 = self._capture_frame()
                # Inject screen frame as an image into the live session
                asyncio.run_coroutine_threadsafe(
                    session.send_realtime_input(media={
                        "data": frame_b64,
                        "mime_type": "image/jpeg"
                    }),
                    self._loop_ref
                )
            except Exception as e:
                print(f"[ScreenWatcher] ⚠️ {e}")