r"""Hand gestures: the webcam watches your hands and the HUD's energy orb follows them.

MediaPipe finds 21 points on each hand. For each hand the HUD gets where your thumb and
index fingertip meet, and how close together they are (a pinch). The HUD (assets/hud.html)
turns that into grabbing, stretching and throwing the orb.

Try it on its own:  .venv\Scripts\python gestures.py
"""
import math
import os
import threading
import time

from anthropic import beta_tool

MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "hand_landmarker.task")
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/latest/hand_landmarker.task")

# Landmark numbers (see MediaPipe's hand diagram)
WRIST, THUMB_TIP, INDEX_TIP, MIDDLE_BASE = 0, 4, 8, 9
FINGER_TIPS = (8, 12, 16, 20)


def _hand(points, side: str) -> dict:
    """What the HUD needs to know about one hand. Positions are 0-1 across the camera image."""
    def dist(a, b):
        return math.hypot(points[a].x - points[b].x, points[a].y - points[b].y)

    size = dist(WRIST, MIDDLE_BASE) or 1e-6  # so the numbers don't change with distance from the camera
    thumb, index = points[THUMB_TIP], points[INDEX_TIP]
    return {
        "side": side,
        "x": round((thumb.x + index.x) / 2, 4),
        "y": round((thumb.y + index.y) / 2, 4),
        "pinch": round(dist(THUMB_TIP, INDEX_TIP) / size, 3),  # under ~0.35 = pinching
        "open": round(sum(dist(t, WRIST) for t in FINGER_TIPS) / 4 / size, 3),  # under ~1.1 = a fist
    }


def _download_model() -> bool:
    """The hand model (8 MB) isn't in the repository; fetch it the first time."""
    import httpx
    print("  (gestures: downloading the hand model...)")
    try:
        data = httpx.get(MODEL_URL, follow_redirects=True, timeout=60).raise_for_status().content
    except httpx.HTTPError as e:
        print(f"  (gestures: couldn't download the hand model: {e})")
        return False
    os.makedirs(os.path.dirname(MODEL), exist_ok=True)
    with open(MODEL, "wb") as f:
        f.write(data)
    return True


class Gestures:
    """Runs the camera and hand tracker on a background thread while gesture mode is on."""

    def __init__(self, send) -> None:
        self._send = send  # called with a list of hands each frame, then None when it stops
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.problem = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> str:
        if self.running:
            return "Gesture mode is already on."
        self._stop.clear()
        self.problem = ""
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return "Gesture mode on: pinch the orb to grab it, use both hands to stretch it."

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        if not os.path.exists(MODEL) and not _download_model():
            self._send(None)
            return
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=MODEL),
            running_mode=vision.RunningMode.VIDEO, num_hands=2,
            min_hand_detection_confidence=0.6, min_tracking_confidence=0.5,
        )
        camera = cv2.VideoCapture(int(os.getenv("JARVIS_CAMERA", "0")), cv2.CAP_MSMF)  # 30 fps; DirectShow gives 15
        camera.set(cv2.CAP_PROP_FPS, 30)
        try:
            with vision.HandLandmarker.create_from_options(options) as tracker:
                started, last_ms = time.monotonic(), -1
                while not self._stop.is_set():
                    ok, frame = camera.read()
                    if not ok:
                        self.problem = "I can't read the webcam - is another app using it?"
                        print(f"  (gestures: {self.problem})")
                        break
                    frame = cv2.flip(frame, 1)  # mirror, so moving your hand right moves the orb right
                    image = mp.Image(image_format=mp.ImageFormat.SRGB,
                                     data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    last_ms = max(last_ms + 1, int((time.monotonic() - started) * 1000))
                    found = tracker.detect_for_video(image, last_ms)
                    self._send([_hand(points, sides[0].category_name)
                                for points, sides in zip(found.hand_landmarks, found.handedness)])
        except Exception as e:
            self.problem = str(e)
            print(f"  (gestures: {e})")
        finally:
            camera.release()
            self._send(None)


# ---------------------------------------------------------------- tool

_hud = None


def attach(hud) -> None:
    """Called by jarvis.py in --hud mode, so the tool can reach the HUD window."""
    global _hud
    _hud = hud


@beta_tool
def gesture_mode(action: str) -> str:
    """Turn hand-gesture mode on or off. The webcam tracks the user's hands and they can
    grab, stretch and throw the energy orb on the HUD with pinches.

    Args:
        action: "on" or "off".
    """
    if _hud is None:
        return "Gesture mode needs the pop-up HUD - start Jarvis with --hud."
    if action.lower().strip() in ("off", "stop", "false"):
        _hud.stop_gestures()
        return "Gesture mode off."
    return _hud.start_gestures()


GESTURE_TOOLS = [gesture_mode]


if __name__ == "__main__":
    from hud import Hud

    hud = Hud()

    def demo() -> None:
        time.sleep(1.5)  # let the page load
        print(hud.start_gestures(), "Press Esc in the HUD to quit.")

    hud.on_closed_by_user = lambda: hud.close()
    hud.run(demo)
