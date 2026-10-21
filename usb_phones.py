"""Phones plugged into this PC by USB, controlled with adb (Android's debugging tool).

This is separate from the phone link (remote.py / Jarvis Link), which works over the
network. adb can do things no app can, like typing the PIN to unlock the phone.

Each phone needs, once: Settings > About phone > tap "Build number" 7 times, then
Developer options > USB debugging on, then plug it in and tap "Allow" on the phone.
To unlock, put the PIN in .env: PHONE_PIN=1234 (or PHONE_PIN_<serial>=... per phone).
"""
import os
import re
import shlex
import shutil
import subprocess
import time
import urllib.parse

from anthropic import beta_tool

import permissions


def _adb_path() -> str | None:
    found = shutil.which("adb")
    if found:
        return found
    sdk = os.getenv("ANDROID_HOME") or r"C:\Android\sdk"
    path = os.path.join(sdk, "platform-tools", "adb.exe")
    return path if os.path.exists(path) else None


def _adb(*args: str, serial: str | None = None, timeout: int = 15) -> str:
    command = [_adb_path() or "adb"] + (["-s", serial] if serial else []) + list(args)
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return (result.stdout + result.stderr).strip()


def _shell(serial: str, command: str, timeout: int = 15) -> str:
    """Run a command on the phone. adb joins the words into one shell line on the phone,
    so anything from outside must be quoted with shlex.quote first."""
    return _adb("shell", command, serial=serial, timeout=timeout)


def connected() -> list[dict]:
    """Phones adb can see: serial, model, and state ("device" = ready)."""
    phones = []
    for line in _adb("devices", "-l").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or parts[0] == "*":
            continue
        model = next((p.split(":", 1)[1] for p in parts if p.startswith("model:")), parts[0])
        phones.append({"serial": parts[0], "state": parts[1], "model": model.replace("_", " ")})
    return phones


def _pick(which: str) -> tuple[list[dict], str]:
    """The ready phones matching `which` ("all", a model name or a serial), or a problem."""
    if not _adb_path():
        return [], "adb isn't installed (Android SDK platform-tools)."
    phones = connected()
    if not phones:
        return [], "No phones are plugged in by USB (or USB debugging is off)."
    waiting = [p["model"] for p in phones if p["state"] == "unauthorized"]
    ready = [p for p in phones if p["state"] == "device"]
    if which.strip().lower() not in ("", "all", "every", "both"):
        ready = [p for p in ready if which.lower() in (p["model"] + " " + p["serial"]).lower()]
    if not ready:
        if waiting:
            return [], f"Tap \"Allow USB debugging\" on: {', '.join(waiting)}."
        return [], f"No ready phone matches \"{which}\"."
    return ready, ""


def _locked(serial: str) -> bool | None:
    """Is the lock screen showing? None if this phone doesn't say (it varies by brand)."""
    window = _shell(serial, "dumpsys window")
    for pattern in (r"mDreamingLockscreen=(true|false)", r"isKeyguardShowing=(true|false)",
                    r"mShowingLockscreen=(true|false)", r"KeyguardShowing=(true|false)"):
        found = re.search(pattern, window)
        if found:
            return found.group(1) == "true"
    return None


def _screen_size(serial: str) -> tuple[int, int]:
    sizes = re.findall(r"(\d+)x(\d+)", _shell(serial, "wm size"))
    w, h = sizes[-1] if sizes else ("1080", "2400")  # an override size, if set, comes last
    return int(w), int(h)


def _unlock(phone: dict) -> str:
    serial, name = phone["serial"], phone["model"]
    if _locked(serial) is False:
        _shell(serial, "input keyevent KEYCODE_WAKEUP")
        return f"{name}: already unlocked."
    pin = os.getenv(f"PHONE_PIN_{serial}") or os.getenv("PHONE_PIN", "")
    if pin and not pin.isalnum():
        return f"{name}: the PIN in .env should be just letters and numbers."
    w, h = _screen_size(serial)
    _shell(serial, "input keyevent KEYCODE_WAKEUP")
    time.sleep(0.5)
    _shell(serial, f"input swipe {w // 2} {int(h * 0.8)} {w // 2} {int(h * 0.3)} 250")  # swipe up
    time.sleep(0.8)
    if pin:
        _shell(serial, f"input text {shlex.quote(pin)}")
        time.sleep(0.3)
        _shell(serial, "input keyevent KEYCODE_ENTER")
    time.sleep(1.2)
    locked = _locked(serial)
    if locked is False:
        return f"{name}: unlocked."
    if locked is None:
        return f"{name}: woke it and entered the PIN, but this phone won't say if it's unlocked."
    return f"{name}: still locked" + ("" if pin else " - add PHONE_PIN to .env so I can type the PIN") + "."


@beta_tool
def usb_phones(action: str, phones: str = "all", value: str = "") -> str:
    """Control Android phones plugged into this PC by USB (not the user's phone link).
    Actions:
    "list" - which phones are plugged in;
    "unlock" - wake them and type the PIN (asks the user first);
    "lock" - turn their screens off;
    "youtube" (value = what to play) - play the top YouTube result on them;
    "open" (value = a web address) - open a link on them;
    "app" (value = package name, e.g. "com.whatsapp") - open an app on them.

    Args:
        action: One of the actions above.
        phones: "all", or part of a phone's model name or serial.
        value: What to play, the link, or the app's package name.
    """
    action = action.lower().strip()
    if action == "list":
        if not _adb_path():
            return "adb isn't installed (Android SDK platform-tools)."
        found = connected()
        return "\n".join(f"{p['model']} ({p['serial']}): "
                         + {"device": "ready", "unauthorized": "tap Allow on the phone"}.get(p["state"], p["state"])
                         for p in found) or "No phones are plugged in by USB."
    targets, problem = _pick(phones)
    if problem:
        return problem
    names = ", ".join(p["model"] for p in targets)
    try:
        if action == "unlock":
            if not permissions.ask(f"Jarvis wants to unlock by USB: {names}",
                                   spoken=f"Shall I unlock {len(targets)} phone{'s' if len(targets) > 1 else ''}?"):
                return "The user declined."
            return "\n".join(_unlock(p) for p in targets)
        if action == "lock":
            for p in targets:
                _shell(p["serial"], "input keyevent KEYCODE_SLEEP")
            return f"Screens off: {names}."
        if action in ("youtube", "open"):
            if action == "youtube":
                import media
                found = media.from_history(value) or None
                if found:
                    video, title = found["id"], found["title"]
                else:
                    top = media.youtube_top(value)
                    if not top:
                        return f"Nothing on YouTube matched \"{value}\"."
                    video, title = top
                url, what = f"https://www.youtube.com/watch?v={video}", title
            else:
                if urllib.parse.urlparse(value).scheme not in ("http", "https"):
                    return "Give a full web address starting with http:// or https://."
                url, what = value, value
            results = []
            for p in targets:
                out = _shell(p["serial"], f"am start -a android.intent.action.VIEW -d {shlex.quote(url)}")
                results.append(p["model"] + (": couldn't open it" if "Error" in out else ""))
            return f"Opened {what} on: " + ", ".join(results)
        if action == "app":
            if not re.fullmatch(r"[\w.]+", value) or permissions.is_blocked(value):
                return permissions.BLOCKED_REPLY if permissions.is_blocked(value) else "Give the app's package name, e.g. com.whatsapp."
            results = []
            for p in targets:
                out = _shell(p["serial"], f"monkey -p {value} -c android.intent.category.LAUNCHER 1")
                results.append(p["model"] + (": not installed" if "No activities" in out else ""))
            return f"Opened {value} on: " + ", ".join(results)
    except subprocess.TimeoutExpired:
        return "A phone stopped answering over USB - try unplugging it and plugging it back in."
    return f"Unknown action \"{action}\"."


USB_TOOLS = [usb_phones]
