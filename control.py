"""Jarvis - Phase 2: seeing the screen and controlling mouse, keyboard, windows and media."""
import base64
import ctypes
import io
import time

import psutil
import pyautogui
import pygetwindow as gw
import pyperclip
from anthropic import beta_tool

import permissions

# Use real pixel coordinates even when Windows display scaling is on (125%, 150%...)
ctypes.windll.shcore.SetProcessDpiAwareness(2)

# Emergency stop: slam the mouse into any screen corner to abort Jarvis's control
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.1

# Screenshots are shrunk to this width before sending (smaller = cheaper and faster).
# Claude answers in screenshot coordinates, so we scale clicks back up by SCALE.
SHOT_WIDTH = 1280
SCALE = pyautogui.size().width / SHOT_WIDTH

# Mouse/keyboard control needs one "yes" per request; jarvis.py resets this each message
control_allowed = False


def allow_control() -> bool:
    """Ask once per request before Jarvis takes over the mouse and keyboard."""
    global control_allowed
    if not control_allowed:
        control_allowed = permissions.ask(
            "Jarvis wants to control your mouse and keyboard for this request."
            "\n     (Move the mouse into a screen corner to stop it.)",
            spoken="I need to use your mouse and keyboard for this")
    return control_allowed


def to_screen(x: int, y: int) -> tuple[int, int]:
    return round(x * SCALE), round(y * SCALE)


# ---------------------------------------------------------------- seeing

@beta_tool
def take_screenshot() -> list:
    """Take a screenshot of the whole screen so you can see what's on it.
    Use this before clicking, and again afterwards to check it worked.
    Coordinates for click/scroll tools are in this screenshot's pixels."""
    time.sleep(0.5)  # let the screen finish updating
    img = pyautogui.screenshot()
    img = img.resize((SHOT_WIDTH, round(img.height / SCALE)))
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    data = base64.standard_b64encode(buffer.getvalue()).decode()
    return [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
        {"type": "text", "text": f"Screenshot is {img.width}x{img.height} pixels."},
    ]


@beta_tool
def list_windows() -> str:
    """List the titles of all open windows."""
    titles = [t for t in gw.getAllTitles() if t.strip() and not permissions.is_blocked(t)]
    return "\n".join(titles) or "No open windows."


@beta_tool
def focus_window(title_contains: str) -> str:
    """Bring a window to the front (e.g. before typing into it).

    Args:
        title_contains: Part of the window title, e.g. "Notepad" or "WhatsApp".
    """
    if permissions.is_blocked(title_contains):
        return permissions.BLOCKED_REPLY
    matches = [w for w in gw.getAllWindows()
               if title_contains.lower() in w.title.lower() and not permissions.is_blocked(w.title)]
    if not matches:
        return f"No window found with '{title_contains}' in its title."
    window = matches[0]
    if window.isMinimized:
        window.restore()
    try:
        window.activate()
    except gw.PyGetWindowException:
        # Windows sometimes refuses; clicking the window's title bar always works
        pyautogui.click(window.left + window.width // 2, window.top + 10)
    return f"Focused: {window.title}"


# ---------------------------------------------------------------- mouse

@beta_tool
def click(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Click at a point on the screen (screenshot coordinates).

    Args:
        x: Horizontal position in the latest screenshot.
        y: Vertical position in the latest screenshot.
        button: "left" or "right".
        double: True for a double-click.
    """
    if not allow_control():
        return "The user declined."
    sx, sy = to_screen(x, y)
    pyautogui.click(sx, sy, clicks=2 if double else 1, button=button)
    return f"Clicked at ({x}, {y})."


@beta_tool
def scroll(amount: int, x: int = -1, y: int = -1) -> str:
    """Scroll the mouse wheel.

    Args:
        amount: Positive scrolls up, negative scrolls down (5 is about one page chunk).
        x: Optional position to scroll at (screenshot coordinates); -1 means current mouse spot.
        y: Optional position to scroll at (screenshot coordinates); -1 means current mouse spot.
    """
    if not allow_control():
        return "The user declined."
    if x >= 0 and y >= 0:
        pyautogui.moveTo(*to_screen(x, y))
    pyautogui.scroll(amount * 100)
    return f"Scrolled {amount}."


# ---------------------------------------------------------------- keyboard

@beta_tool
def type_text(text: str) -> str:
    """Type text into whatever is focused, like the user typing it.

    Args:
        text: The text to type. Supports emoji and any language.
    """
    if not allow_control():
        return "The user declined."
    # Paste via clipboard - faster than key-by-key and handles emoji/accents
    old_clipboard = pyperclip.paste()
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.2)
    pyperclip.copy(old_clipboard)
    return "Typed the text."


@beta_tool
def press_keys(keys: str) -> str:
    """Press a key or a shortcut.

    Args:
        keys: One key or a combo joined by "+", e.g. "enter", "tab", "esc", "ctrl+c",
              "alt+tab", "win+d", "ctrl+shift+esc".
    """
    if not allow_control():
        return "The user declined."
    parts = [k.strip().lower() for k in keys.split("+")]
    pyautogui.hotkey(*parts)
    return f"Pressed {keys}."


@beta_tool
def read_clipboard() -> str:
    """Get whatever text is currently copied to the clipboard."""
    return pyperclip.paste() or "(clipboard is empty)"


# ---------------------------------------------------------------- media & apps

@beta_tool
def media_control(action: str, steps: int = 5) -> str:
    """Control volume and music/video playback.

    Args:
        action: One of "volume_up", "volume_down", "mute", "play_pause", "next", "previous".
        steps: For volume only - how many steps to change (each step is 2%).
    """
    keys = {
        "volume_up": "volumeup", "volume_down": "volumedown", "mute": "volumemute",
        "play_pause": "playpause", "next": "nexttrack", "previous": "prevtrack",
    }
    if action not in keys:
        return f"Unknown action. Use one of: {', '.join(keys)}"
    presses = steps if action.startswith("volume_") else 1
    pyautogui.press(keys[action], presses=presses)
    return f"Done: {action}."


@beta_tool
def list_running_apps() -> str:
    """List the apps currently running (name and memory use)."""
    apps: dict[str, float] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            name, mem = p.info["name"], p.info["memory_info"].rss / 1e6
        except (psutil.Error, AttributeError, TypeError):
            continue
        if not permissions.is_blocked(name):
            apps[name] = apps.get(name, 0) + mem
    top = sorted(apps.items(), key=lambda a: -a[1])[:40]
    return "\n".join(f"{name}  ({mem:.0f} MB)" for name, mem in top)


@beta_tool
def close_app(process_name: str) -> str:
    """Close an app completely. The user must approve (unsaved work may be lost).

    Args:
        process_name: The process name from list_running_apps, e.g. "notepad.exe".
    """
    if permissions.is_blocked(process_name):
        return permissions.BLOCKED_REPLY
    targets = [p for p in psutil.process_iter(["name"])
               if (p.info["name"] or "").lower() == process_name.lower()]
    if not targets:
        return f"No running app called {process_name}."
    if not permissions.ask(f"Jarvis wants to close {process_name} (unsaved work may be lost).",
                           spoken=f"I'd like to close {process_name.removesuffix('.exe')}"):
        return "The user declined."
    for p in targets:
        try:
            p.terminate()
        except psutil.Error:
            pass
    return f"Closed {process_name}."


CONTROL_TOOLS = [
    take_screenshot, list_windows, focus_window, click, scroll,
    type_text, press_keys, read_clipboard, media_control,
    list_running_apps, close_app,
]
