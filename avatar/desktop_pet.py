"""Techie desktop pet: the 3D robot living on top of your screen.

Run:    python avatar/desktop_pet.py
Needs:  pip install PyQt6 PyQt6-WebEngine

It rests in the bottom-right corner.
Hover        -> it hops, flies, slides or spins, then settles back
Click        -> it hops and the main chat window opens (when run by main.py)
Click + drag -> carry it; let go and it glides back to its corner
Right-click  -> menu (no hover actions / quit)

stdin (optional, from Techie): {"t":"speaking","v":true} per line, or "quit".
"""
import sys, json, math, random, threading, time
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QUrl, QPointF, pyqtSignal, QObject
from PyQt6.QtGui import QColor, QCursor, QPainter, QGuiApplication
from PyQt6.QtWidgets import QApplication, QWidget, QMenu
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineSettings

HERE = Path(__file__).resolve().parent
W, H = 220, 280                     # pet size in pixels
DURATION = {"hop": 0.7, "fly": 1.6, "slide": 1.1, "spin": 1.0}   # seconds


class Bridge(QObject):
    message = pyqtSignal(str)


class Grip(QWidget):
    """Almost invisible layer over the robot that receives the mouse."""
    def __init__(self, pet):
        super().__init__(pet)
        self.pet = pet
        self.setGeometry(W // 5, H // 10, W * 3 // 5, H * 8 // 10)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 1))  # alpha 0 would click through

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.pet.grab_start(e.globalPosition())

    def mouseMoveEvent(self, e):
        if self.pet.mode == "held":
            self.pet.grab_move(e.globalPosition())

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.pet.mode == "held":
            self.pet.grab_end()

    def contextMenuEvent(self, e):
        self.pet.menu(e.globalPos())


class Pet(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(W, H)

        self.view = QWebEngineView(self)
        self.view.setGeometry(0, 0, W, H)
        self.view.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self.view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.view.load(QUrl.fromLocalFile(str(HERE / "pet.html")))
        self.grip = Grip(self)
        self.grip.raise_()

        area = QGuiApplication.primaryScreen().availableGeometry()
        self.pos_ = QPointF(area.right() - W - 20, area.bottom() - H)
        self.move(self.pos_.toPoint())

        self.mode = "idle"          # idle | act | held | return
        self.stay = False
        self.was_over = False
        self.style = None
        self.tilt = 0.0
        self.last = time.monotonic()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)

    # ---- screen helpers ------------------------------------------------
    def area(self):
        c = self.pos_ + QPointF(W / 2, H / 2)
        s = QGuiApplication.screenAt(c.toPoint()) or QGuiApplication.primaryScreen()
        return s.availableGeometry()

    def clamp(self, p):
        a = self.area()
        return QPointF(min(max(p.x(), a.left()), a.right() - W),
                       min(max(p.y(), a.top()), a.bottom() - H))

    # ---- actions -------------------------------------------------------
    def home(self):
        a = self.area()
        return QPointF(a.right() - W - 20, a.bottom() - H)

    def act(self, style=None):
        """Play one short action on the spot."""
        self.style = style or random.choice(
            [x for x in ("hop", "fly", "slide", "spin") if x != self.style])
        self.t, self.dur, self.mode = 0.0, DURATION[self.style], "act"

    def grab_start(self, g):
        self.mode = "held"
        self.offset = g - self.pos_
        self.press, self.dragged = g, False

    def grab_move(self, g):
        if (g - self.press).manhattanLength() > 6:
            self.dragged = True
        if self.dragged:
            self.pos_ = g - self.offset
            self.move(self.pos_.toPoint())

    def grab_end(self):
        if self.dragged:
            self.mode = "return"                  # dropped: glide back to its corner
        else:
            self.act("hop")                       # clicked: hop and open the chat
            print('@@{"cmd":"open_chat"}', flush=True)

    def tick(self):
        now = time.monotonic()
        dt, self.last = min(now - self.last, 0.05), now
        over = self.grip.geometry().translated(self.pos().x(), self.pos().y()).contains(QCursor.pos())
        tilt = spin = thrust = 0.0
        squash = 1.0
        offset = QPointF(0, 0)

        # hover: one action each time the mouse arrives
        if over and not self.was_over and self.mode == "idle" and not self.stay:
            self.act()
        self.was_over = over

        if self.mode == "act":
            self.t = min(1.0, self.t + dt / self.dur)
            arc = math.sin(math.pi * self.t)
            wave = math.sin(4 * math.pi * self.t)
            if self.style == "hop":
                offset = QPointF(0, -60 * arc)
                squash, thrust = 1 + 0.08 * arc, 0.6 * arc
            elif self.style == "fly":
                offset = QPointF(-30 * wave, -130 * arc)
                tilt, thrust = -16 * wave, arc
            elif self.style == "slide":
                offset = QPointF(-90 * arc, 0)
                tilt, thrust = 16 * math.sin(2 * math.pi * self.t), 0.3 * arc
            elif self.style == "spin":
                k = self.t * self.t * (3 - 2 * self.t)
                offset = QPointF(0, -50 * arc)
                spin, thrust = 360 * k, arc
            if self.t >= 1:
                self.mode = "idle"
        elif self.mode == "return":
            self.pos_ += (self.home() - self.pos_) * min(1, dt * 6)
            if (self.home() - self.pos_).manhattanLength() < 2:
                self.pos_, self.mode = self.home(), "idle"

        if self.mode != "held":
            self.move((self.pos_ + offset).toPoint())
        self.tilt += (tilt - self.tilt) * min(1, dt * 12)
        self.js(f"window.pet&&pet.pose({self.tilt:.1f},{spin:.1f},{squash:.3f},{thrust:.2f})")

    # ---- menu and messages ---------------------------------------------
    def js(self, code):
        self.view.page().runJavaScript(code)

    def menu(self, at):
        m = QMenu(self)
        stay = m.addAction("No hover actions")
        stay.setCheckable(True)
        stay.setChecked(self.stay)
        quit_ = m.addAction("Quit pet")
        picked = m.exec(at)
        if picked == stay:
            self.stay = stay.isChecked()
        elif picked == quit_:
            QApplication.quit()

    def on_message(self, line):
        if line == "quit":
            QApplication.quit()
            return
        try:
            m = json.loads(line)
        except ValueError:
            return
        if m.get("t") == "speaking":
            self.js(f"window.avatar&&avatar.setSpeaking({'true' if m.get('v') else 'false'})")


def main():
    app = QApplication(sys.argv)
    pet = Pet()
    bridge = Bridge()
    bridge.message.connect(pet.on_message)

    def read():
        for line in sys.stdin or []:
            bridge.message.emit(line.strip())
        if sys.stdin and not sys.stdin.isatty():
            bridge.message.emit("quit")          # the main app has closed

    threading.Thread(target=read, daemon=True).start()
    pet.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()