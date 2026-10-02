"""Your phone's own data, through the Jarvis Link app: sleep, calendar, battery, location,
app usage, photos and files.

Sleep is estimated on the phone from when its screen was off at night - no watch needed.
Files copied from the phone land in Downloads > From phone on this PC.
"""
import base64
import datetime
import io
import os
import re

from anthropic import beta_tool
from PIL import Image

import messaging
import permissions
from messaging import send_to_phone

FROM_PHONE = os.path.join(os.path.expanduser("~"), "Downloads", "From phone")
MAX_UPLOAD = 200 * 1024 * 1024  # bytes
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif", ".bmp")


@beta_tool
def get_sleep(days: int = 7) -> str:
    """How the user has slept recently: bedtime, wake time and hours for each night, plus
    averages. Estimated from when their phone screen was off overnight.

    Args:
        days: How many recent nights to look at (1-10).
    """
    return send_to_phone({"type": "sleep", "days": max(1, min(int(days), 10))})[1]


@beta_tool
def get_calendar(days: int = 1) -> str:
    """List the events on the user's phone calendar, starting today.

    Args:
        days: How many days to show, starting today (1 = just today, 7 = this week).
    """
    return send_to_phone({"type": "calendar", "days": max(1, min(int(days), 31))})[1]


@beta_tool
def add_calendar_event(title: str, start: str, duration_minutes: int = 60, notes: str = "") -> str:
    """Add an event to the user's phone calendar. The user must approve first.

    Args:
        title: What the event is, e.g. "Gym" or "Study: maths".
        start: When it starts, as "YYYY-MM-DD HH:MM" in 24-hour local time.
        duration_minutes: How long it lasts.
        notes: Optional extra details.
    """
    try:
        begins = datetime.datetime.strptime(start.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        return 'Error: start must look like "2026-10-02 14:30".'
    ends = begins + datetime.timedelta(minutes=max(5, int(duration_minutes)))
    when = f"{begins:%a %d %b, %H:%M}-{ends:%H:%M}"
    if not permissions.ask(f'Jarvis wants to add "{title}" to your calendar on {when}',
                           spoken=f"Add {title} to your calendar on {begins:%A at %H:%M}?"):
        return "The user declined."
    return send_to_phone({"type": "calendar_add", "title": title, "notes": notes,
                          "start": int(begins.timestamp() * 1000),
                          "end": int(ends.timestamp() * 1000)})[1]


@beta_tool
def phone_status() -> str:
    """The phone's battery level and charging, free storage, connection (Wi-Fi or mobile
    data) and screen time today."""
    return send_to_phone({"type": "status"})[1]


@beta_tool
def phone_location() -> str:
    """Where the user's phone is right now: street address, coordinates and a map link."""
    return send_to_phone({"type": "location"})[1]


@beta_tool
def phone_app_usage(days: int = 1) -> str:
    """Which apps the user has spent the most time in on their phone.

    Args:
        days: 1 for today, 7 for the past week.
    """
    return send_to_phone({"type": "app_usage", "days": max(1, min(int(days), 14))})[1]


@beta_tool
def list_phone_photos(count: int = 10) -> str:
    """List the newest photos and screenshots on the phone (newest first), with their paths.

    Args:
        count: How many to list (up to 50).
    """
    return send_to_phone({"type": "photos", "count": max(1, min(int(count), 50))})[1]


@beta_tool
def find_phone_files(name_contains: str) -> str:
    """Search the phone's storage (Downloads, Documents, WhatsApp media...) for files by name.

    Args:
        name_contains: Part of the file name, e.g. "invoice" or ".pdf".
    """
    return send_to_phone({"type": "find_files", "query": name_contains})[1]


@beta_tool
def get_phone_file(path: str):
    """Copy a file from the phone to this PC (into Downloads > From phone). Photos are also
    shown to you, so you can describe them.

    Args:
        path: The phone path, as listed by list_phone_photos or find_phone_files.
    """
    ok, result = send_to_phone({"type": "fetch_file", "path": path}, timeout=300)
    if not ok:
        return result
    if not result.lower().endswith(IMAGE_TYPES) or not os.path.exists(result):
        return f"Copied to {result}"
    try:
        image = Image.open(result)
        image.thumbnail((1024, 1024))  # small enough to keep requests cheap
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="JPEG", quality=80)
    except Exception:
        return f"Copied to {result} (couldn't open it as a picture)"
    data = base64.standard_b64encode(buffer.getvalue()).decode()
    return [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}},
        {"type": "text", "text": f"Copied to {result}"},
    ]


def save_upload(command_id: str, name: str, stream, length: int) -> bool:
    """The phone sent a file Jarvis asked for (remote.py calls this). Saves it, then
    tells the waiting get_phone_file where it went."""
    if not 0 < length <= MAX_UPLOAD:
        return False
    os.makedirs(FROM_PHONE, exist_ok=True)
    name = re.sub(r'[\\/:*?"<>|]', "_", os.path.basename(name)).strip() or "file"
    base, ext = os.path.splitext(name)
    path = os.path.join(FROM_PHONE, name)
    n = 1
    while os.path.exists(path):  # never overwrite an earlier copy
        path = os.path.join(FROM_PHONE, f"{base} ({n}){ext}")
        n += 1
    remaining = length
    with open(path, "wb") as f:
        while remaining:
            block = stream.read(min(remaining, 1 << 20))
            if not block:
                break
            f.write(block)
            remaining -= len(block)
    if remaining:
        os.remove(path)
        return False
    messaging.report({"id": command_id, "ok": True, "message": path})
    return True


@beta_tool
def open_phone_app(app_name: str) -> str:
    """Open an app on the user's phone, e.g. "Snapchat", "WhatsApp" or "Camera".

    Args:
        app_name: The app's name as it appears on the phone.
    """
    if permissions.is_blocked(app_name):
        return permissions.BLOCKED_REPLY
    return send_to_phone({"type": "open_app", "name": app_name})[1]


@beta_tool
def phone_control(action: str, value: str = "") -> str:
    """Control the phone. Actions:
    "torch" (value "on"/"off"), "dnd" (Do Not Disturb, value "on"/"off"),
    "volume" (value 0-100, or "up"/"down"), "music" (value "play", "pause", "next", "previous"),
    "alarm" (value "HH:MM", 24-hour) to set one, "alarms" to say when the next alarm is,
    "show_alarms" to open the Clock app's alarm list, "cancel_alarm" (value "HH:MM") to turn
    one off, "timer" (value = minutes). These work over the phone link - no USB needed.

    Args:
        action: One of the actions above.
        value: The setting for that action.
    """
    return send_to_phone({"type": "control", "action": action, "value": str(value)})[1]


@beta_tool
def set_reminder(text: str, when: str) -> str:
    """Remind the user with a phone notification at a set time.

    Args:
        text: What to remind them about, e.g. "Call Mum".
        when: "YYYY-MM-DD HH:MM" in 24-hour local time.
    """
    try:
        at = datetime.datetime.strptime(when.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        return 'Error: when must look like "2026-10-02 18:30".'
    if at < datetime.datetime.now():
        return "That time has already passed."
    return send_to_phone({"type": "reminder", "text": text, "at": int(at.timestamp() * 1000)})[1]


LIFE_TOOLS = [phone_control, set_reminder, open_phone_app, get_sleep, get_calendar, add_calendar_event, phone_status, phone_location,
              phone_app_usage, list_phone_photos, find_phone_files, get_phone_file]
