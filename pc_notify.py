"""Your phone's messages and calls, popping up as Windows notifications on the PC - so you
see them without picking the phone up. Set JARVIS_PC_POPUPS in .env:
"full" (sender and text, the default), "sender" (who, not what) or "off".
"""
import os
import threading
import time
from collections import deque

# The newest few, for the HUD's "latest" list: (time, icon, line)
recent: deque = deque(maxlen=8)
FRESH = 120  # seconds: older messages are catch-up after reconnecting, not news


def _mode() -> str:
    return os.getenv("JARVIS_PC_POPUPS", "full").lower()


def _popup(title: str, body: str) -> None:
    if _mode() == "off":
        return

    def show() -> None:
        try:
            from win11toast import notify
            notify(title, body, app_id="J.A.R.V.I.S.")
        except Exception as e:
            print(f"  (couldn't show a PC notification: {e})")

    threading.Thread(target=show, daemon=True).start()


def message(app: str, conversation: str, sender: str, text: str, sent_at: float, group: bool) -> None:
    """A new message arrived on the phone (called by messaging.receive)."""
    if time.time() - sent_at > FRESH:
        return
    who = f"{sender} in {conversation}" if group and sender != conversation else sender
    recent.append((time.time(), "💬", f"{who}: {text}" if _mode() == "full" else who))
    if _mode() == "sender":
        _popup(f"{app}", f"New message from {who}")
    else:
        _popup(f"{app} · {who}", text[:200])


def call(caller: str, state: str) -> None:
    """The phone is ringing ("ringing") or a call was missed ("missed")."""
    if state == "missed":
        recent.append((time.time(), "📵", f"Missed call: {caller}"))
        _popup("Missed call", caller)
    else:
        recent.append((time.time(), "📞", f"{caller} is calling"))
        _popup("📞 Incoming call", f"{caller} is calling your phone")


def latest(count: int = 3) -> list[str]:
    """The newest few lines for the HUD, newest first."""
    return [f"{icon} {line}" for _, icon, line in list(recent)[-count:][::-1]]
