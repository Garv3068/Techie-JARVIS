"""Techie HUD window (3D VRM avatar + chat). Runs as its own process.
stdin  (from Techie):  one JSON object per line -> forwarded to hud.onMsg(...)
stdout (to Techie):    lines starting with '@@' + JSON  ({"cmd":"text","text":...} | {"cmd":"classic"})
Requires:  pip install pywebview
"""
import sys, json, threading
from pathlib import Path
import webview

HERE = Path(__file__).resolve().parent


class Api:
    def send_text(self, text):
        print("@@" + json.dumps({"cmd": "text", "text": str(text)}), flush=True)

    def ready(self):
        print("@@" + json.dumps({"cmd": "ready"}), flush=True)

    def classic(self):
        print("@@" + json.dumps({"cmd": "classic"}), flush=True)


def _reader(window):
    ready = False
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if line == "quit":
            break
        try:
            msg = json.loads(line)    # validate; also guards against injection
            if msg.get("t") == "show":
                window.restore()      # un-minimise, then bring to the front
                window.show()
                window.on_top = True
                window.on_top = False
                continue
            window.evaluate_js(f"window.hud&&hud.onMsg({line})")
        except Exception:
            pass
    try:
        window.destroy()
    except Exception:
        pass


def main():
    window = webview.create_window(
        "Techie", (HERE / "index.html").as_uri(),
        width=1360, height=820, min_size=(900, 600),
        background_color="#030914", js_api=Api(),
    )
    threading.Thread(target=_reader, args=(window,), daemon=True).start()
    webview.start()


if __name__ == "__main__":
    main()