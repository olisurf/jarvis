"""The pop-up HUD: a borderless, always-on-top window that appears when Jarvis is called."""
import ctypes
import json
import os
import threading
import time

import webview

HUD_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "hud.html")


class _PageApi:
    """Functions the HUD page's JavaScript can call: Esc to hide, and its buttons."""
    def __init__(self, on_hide, on_esc, on_gestures) -> None:
        self._on_hide = on_hide
        self._on_esc = on_esc
        self._on_gestures = on_gestures

    def hide(self) -> None:
        self._on_esc()

    def gestures(self) -> None:
        """The HUD's GESTURES button: turn hand tracking on or off."""
        self._on_gestures()

    def act(self, action: str, value: str = "") -> None:
        """A button on the HUD was clicked (see hud_actions.py for what each does)."""
        import hud_actions
        try:
            if hud_actions.run(str(action), str(value)):
                self._on_hide()  # something opened: get out of its way
        except Exception as e:
            print(f"  (HUD button {action}: {e})")


class Hud:
    def __init__(self) -> None:
        width, height = 1100, 619  # same shape as the 1366x768 background image
        x, y = _centred(width, height)
        self.window = webview.create_window(
            "J.A.R.V.I.S.", url=HUD_PAGE, width=width, height=height, x=x, y=y,
            frameless=True, on_top=True, hidden=True, easy_drag=False,  # drag by the J.A.R.V.I.S. badge
            background_color="#05080c", js_api=_PageApi(self.hide, self.closed_by_user, self.toggle_gestures),
        )
        self.visible = False
        self.on_closed_by_user = None  # gestures.py's demo quits when you press Esc
        from gestures import Gestures
        self.gestures = Gestures(self._send_hands)
        self.window.events.loaded += lambda: threading.Thread(target=self._keep_info_fresh, daemon=True).start()

    def run(self, main_loop) -> None:
        """Start the window system. Blocks; `main_loop` runs alongside in its own thread."""
        webview.start(main_loop)

    def _keep_info_fresh(self) -> None:
        """Weather, battery, what's playing... (hud_info.py): every 5 s while showing, else 30 s."""
        import hud_info
        while True:
            try:
                self.window.evaluate_js(f"setInfo({json.dumps(hud_info.snapshot())})")
            except Exception as e:
                print(f"  (HUD info: {e})")
            time.sleep(5 if self.visible else 30)

    def set(self, state: str, you: str | None = None, reply: str | None = None) -> None:
        """Show the HUD (if hidden) and update it. state: listening/thinking/speaking/question."""
        if not self.visible:
            self.window.evaluate_js("clearText()")
            self.window.show()
            self.visible = True
        self.window.evaluate_js(f"setState({json.dumps(state)}, {json.dumps(you)}, {json.dumps(reply)})")

    def ui(self, function: str, *args) -> None:
        """Call one of the page's mode functions (modes.py / research.py), showing the HUD."""
        if not self.visible:
            self.set("standby", "", "")
        self.window.evaluate_js(f"{function}({', '.join(json.dumps(a) for a in args)})")

    # ---- gesture mode (gestures.py): the HUD stays up while your hands are in charge

    def start_gestures(self) -> str:
        result = self.gestures.start()
        if not self.visible:
            self.set("standby", "", "")
        self.window.evaluate_js("gestureMode(true)")
        return result

    def stop_gestures(self) -> None:
        self.gestures.stop()  # the page hears gestureMode(false) once the camera has closed

    def toggle_gestures(self) -> None:
        if self.gestures.running:
            self.stop_gestures()
        else:
            self.start_gestures()

    def _send_hands(self, hands) -> None:
        try:
            self.window.evaluate_js(f"setHands({json.dumps(hands)})" if hands is not None
                                    else "gestureMode(false)")
        except Exception:
            pass  # window closing

    def closed_by_user(self) -> None:
        """Esc: stop gestures too, and really hide."""
        self.stop_gestures()
        self.hide(force=True)
        if self.on_closed_by_user:
            self.on_closed_by_user()

    def hide(self, force: bool = False) -> None:
        import modes
        if (self.gestures.running or modes.state["overlay"]) and not force:
            # Jarvis finished talking, but you're still playing with the orb or reading the
            # workspace: stay up (Esc closes the panel, then hides)
            self.window.evaluate_js("setState('standby', null, null)")
            return
        if not self.visible:
            return
        self.window.evaluate_js("document.body.classList.remove('visible')")
        time.sleep(0.35)  # let the fade-out animation play
        self.window.hide()
        self.visible = False

    def close(self) -> None:
        self.window.destroy()


def _centred(width: int, height: int) -> tuple[int, int]:
    """Top-left corner that centres the window. Window positions are in scaled units
    (e.g. at 125% display scaling, 1920 real pixels = 1536 units)."""
    user32 = ctypes.windll.user32
    user32.SetProcessDPIAware()
    screen_w, screen_h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    scale = user32.GetDpiForSystem() / 96
    return int((screen_w / scale - width) / 2), int((screen_h / scale - height) / 2)


class NoHud:
    """Stand-in when running in a terminal without the pop-up window."""
    def set(self, *_args, **_kwargs) -> None: pass
    def ui(self, *_args) -> None: pass
    def hide(self) -> None: pass
    def close(self) -> None: pass
