"""Sends notifications to your phone through the free ntfy app (ntfy.sh).

Your notifications go to a private "topic" - a long random name stored in .env
as NTFY_TOPIC. Only someone who knows that name can see them, so keep it secret.
"""
import json
import os
import urllib.request


def topic() -> str | None:
    return os.getenv("NTFY_TOPIC") or None


def push(title: str, message: str, priority: str = "default", tags: list[str] | None = None,
         actions: list[dict] | None = None) -> bool:
    """Send a notification to the phone. Returns False if it couldn't be sent."""
    if not topic():
        return False
    body = {"topic": topic(), "title": title, "message": message[:3500],
            "priority": {"low": 2, "default": 3, "high": 4, "urgent": 5}[priority],
            "tags": tags or []}
    if actions:
        body["actions"] = actions
    request = urllib.request.Request("https://ntfy.sh/", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except OSError as e:
        print(f"  (couldn't send phone notification: {e})")
        return False
