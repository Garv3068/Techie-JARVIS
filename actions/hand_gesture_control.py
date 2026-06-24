"""
actions/hand_gesture_control.py
================================
Jarvis integration for the Hand Gesture Mouse Controller.

Gestures
--------
- Index finger only        → Move mouse pointer
- Index + Middle ("peace") → Single click
- Open palm moving up/down → Scroll
- Open palm waving L/R     → Alt+Tab (switch windows)

Called by main.py via:
    hand_gesture_control(parameters={"action": "start"|"stop"|"status"}, player=ui)
"""

import threading
import math
import time
from collections import deque

_gesture_thread: threading.Thread | None = None
_stop_event = threading.Event()
_status = {"running": False}


# ── tuneable constants ────────────────────────────────────────────────────────
CAM_WIDTH, CAM_HEIGHT       = 640, 480
FRAME_REDUCTION             = 100
SMOOTHING                   = 2
CLICK_COOLDOWN              = 1.0
SCROLL_SENSITIVITY          = 2
SCROLL_MOVE_THRESHOLD       = 15
WAVE_THRESHOLD              = 60
WAVE_HISTORY_LEN            = 10
WAVE_COOLDOWN               = 1.5
EXTEND_RATIO                = 1.15
THUMB_EXTEND_MARGIN         = 0.02
GESTURE_STABILITY_FRAMES    = 2

# landmark indices
WRIST = 0
THUMB_TIP, THUMB_IP                   = 4, 3
INDEX_TIP, INDEX_MCP                  = 8, 5
MIDDLE_TIP, MIDDLE_MCP                = 12, 9
RING_TIP, RING_MCP                    = 16, 13
PINKY_TIP, PINKY_MCP                  = 20, 17


# ── helpers ───────────────────────────────────────────────────────────────────
def _dist(a, b):
    return math.hypot(a.x - b.x, a.y - b.y)


def _get_fingers_up(landmarks, handedness_label):
    wrist   = landmarks[WRIST]
    fingers = []

    thumb_tip = landmarks[THUMB_TIP]
    thumb_ip  = landmarks[THUMB_IP]
    if handedness_label == "Right":
        fingers.append((thumb_ip.x - thumb_tip.x) > THUMB_EXTEND_MARGIN)
    else:
        fingers.append((thumb_tip.x - thumb_ip.x) > THUMB_EXTEND_MARGIN)

    for tip_idx, mcp_idx in (
        (INDEX_TIP,  INDEX_MCP),
        (MIDDLE_TIP, MIDDLE_MCP),
        (RING_TIP,   RING_MCP),
        (PINKY_TIP,  PINKY_MCP),
    ):
        tip_dist = _dist(landmarks[tip_idx], wrist)
        mcp_dist = _dist(landmarks[mcp_idx], wrist)
        fingers.append(tip_dist > mcp_dist * EXTEND_RATIO)

    return fingers


def _classify(fingers):
    _, index, middle, ring, pinky = fingers
    if index and middle and not ring and not pinky:
        return "CLICK"
    if index and not middle and not ring and not pinky:
        return "MOVE"
    if index and middle and ring and pinky:
        return "PALM"
    return "NONE"


def _map_to_screen(x, y, frame_w, frame_h, screen_w, screen_h):
    import numpy as np
    x1, y1 = FRAME_REDUCTION, FRAME_REDUCTION
    x2, y2 = frame_w - FRAME_REDUCTION, frame_h - FRAME_REDUCTION
    sx = np.interp(x, (x1, x2), (0, screen_w))
    sy = np.interp(y, (y1, y2), (0, screen_h))
    return sx, sy


# ── main capture loop (runs in its own daemon thread) ─────────────────────────
def _run_gesture_loop(player):
    import cv2
    import numpy as np
    import pyautogui

    pyautogui.FAILSAFE = False
    SCREEN_W, SCREEN_H = pyautogui.size()

    # late import for compatibility
    try:
        import mediapipe as mp
        mp_hands   = mp.solutions.hands
        mp_drawing = mp.solutions.drawing_utils
    except AttributeError:
        from mediapipe.python.solutions import hands as mp_hands
        from mediapipe.python.solutions import drawing_utils as mp_drawing

    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH,  CAM_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_HEIGHT)

    if not cap.isOpened():
        _log(player, "SYS: ✋ Gesture: webcam not found.")
        _status["running"] = False
        return

    hands_detector = mp_hands.Hands(
        max_num_hands=1,
        min_detection_confidence=0.7,
        min_tracking_confidence=0.7,
    )

    prev_x, prev_y    = 0.0, 0.0
    last_click_time   = 0.0
    last_palm_y       = None
    palm_x_history    = deque(maxlen=WAVE_HISTORY_LEN)
    last_wave_time    = 0.0
    gesture_history   = deque(maxlen=GESTURE_STABILITY_FRAMES)
    prev_frame_time   = 0.0

    _log(player, "SYS: ✋ Gesture control active. Show hand to camera.")

    while not _stop_event.is_set():
        ok, frame = cap.read()
        if not ok:
            break

        frame      = cv2.flip(frame, 1)
        frame_h, frame_w, _ = frame.shape
        rgb        = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results    = hands_detector.process(rgb)

        raw_gesture = "NONE"
        landmarks   = None

        # active-region rectangle
        cv2.rectangle(
            frame,
            (FRAME_REDUCTION, FRAME_REDUCTION),
            (frame_w - FRAME_REDUCTION, frame_h - FRAME_REDUCTION),
            (255, 0, 0), 2,
        )

        if results.multi_hand_landmarks and results.multi_handedness:
            hl    = results.multi_hand_landmarks[0]
            label = results.multi_handedness[0].classification[0].label
            landmarks = hl.landmark
            mp_drawing.draw_landmarks(frame, hl, mp_hands.HAND_CONNECTIONS)
            fingers     = _get_fingers_up(landmarks, label)
            raw_gesture = _classify(fingers)

        # debounce
        gesture_history.append(raw_gesture)
        if (
            len(gesture_history) == GESTURE_STABILITY_FRAMES
            and len(set(gesture_history)) == 1
        ):
            gesture = gesture_history[0]
        else:
            gesture = "NONE"

        if landmarks is not None:
            index_x = int(landmarks[INDEX_TIP].x  * frame_w)
            index_y = int(landmarks[INDEX_TIP].y  * frame_h)
            palm_x  = int(landmarks[WRIST].x * frame_w)
            palm_y  = int(landmarks[WRIST].y * frame_h)

            if gesture == "MOVE":
                tx, ty = _map_to_screen(
                    index_x, index_y, frame_w, frame_h, SCREEN_W, SCREEN_H
                )
                curr_x = prev_x + (tx - prev_x) / SMOOTHING
                curr_y = prev_y + (ty - prev_y) / SMOOTHING
                pyautogui.moveTo(curr_x, curr_y)
                prev_x, prev_y = curr_x, curr_y
                cv2.circle(frame, (index_x, index_y), 10, (0, 255, 0), cv2.FILLED)
                last_palm_y = None
                palm_x_history.clear()

            elif gesture == "CLICK":
                now = time.time()
                cv2.circle(frame, (index_x, index_y), 12, (0, 0, 255), cv2.FILLED)
                if now - last_click_time > CLICK_COOLDOWN:
                    pyautogui.click()
                    last_click_time = now
                    cv2.putText(frame, "CLICK", (50, 150),
                                cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)
                last_palm_y = None
                palm_x_history.clear()

            elif gesture == "PALM":
                palm_x_history.append(palm_x)
                if last_palm_y is not None:
                    dy = palm_y - last_palm_y
                    if abs(dy) > SCROLL_MOVE_THRESHOLD:
                        pyautogui.scroll(int(-dy * SCROLL_SENSITIVITY))
                        cv2.putText(
                            frame,
                            "SCROLL " + ("UP" if dy < 0 else "DOWN"),
                            (50, 150), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 255), 2,
                        )
                last_palm_y = palm_y

                if len(palm_x_history) == WAVE_HISTORY_LEN:
                    x_range = max(palm_x_history) - min(palm_x_history)
                    now = time.time()
                    if x_range > WAVE_THRESHOLD and now - last_wave_time > WAVE_COOLDOWN:
                        pyautogui.hotkey("alt", "tab")
                        last_wave_time = now
                        palm_x_history.clear()
                        cv2.putText(frame, "WINDOW SWITCH", (50, 190),
                                    cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 0, 255), 2)
            else:
                last_palm_y = None
                palm_x_history.clear()
        else:
            last_palm_y = None
            palm_x_history.clear()

        # HUD
        now = time.time()
        fps = 1 / (now - prev_frame_time) if prev_frame_time else 0
        prev_frame_time = now
        cv2.putText(
            frame,
            f"Gesture: {gesture} (raw: {raw_gesture})",
            (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 0), 2,
        )
        cv2.putText(
            frame,
            f"FPS: {int(fps)}  |  Q = quit",
            (10, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2,
        )

        cv2.imshow("JARVIS — Gesture Control", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()
    hands_detector.close()
    _status["running"] = False
    _log(player, "SYS: ✋ Gesture control stopped.")


def _log(player, msg: str):
    try:
        if player and hasattr(player, "write_log"):
            player.write_log(msg)
    except Exception:
        print(msg)


# ── public entry point called by Jarvis ──────────────────────────────────────
def hand_gesture_control(parameters: dict, player=None) -> str:
    """
    parameters:
        action : "start" | "stop" | "status"
    """
    global _gesture_thread

    action = parameters.get("action", "start").lower()

    if action == "status":
        state = "active" if _status["running"] else "inactive"
        return f"Hand gesture control is currently {state}."

    if action == "stop":
        if not _status["running"]:
            return "Gesture control is not running."
        _stop_event.set()
        if _gesture_thread:
            _gesture_thread.join(timeout=3)
        _status["running"] = False
        return "Gesture control stopped."

    # default: start
    if _status["running"]:
        return "Gesture control is already running. Say 'stop gesture control' to end it."

    _stop_event.clear()
    _status["running"] = True

    _gesture_thread = threading.Thread(
        target=_run_gesture_loop,
        args=(player,),
        daemon=True,
        name="JarvisGestureThread",
    )
    _gesture_thread.start()

    return (
        "Gesture control activated. "
        "Point one finger to move the mouse, "
        "two fingers to click, "
        "open palm to scroll or wave to switch windows. "
        "Press Q in the camera window to stop."
    )
