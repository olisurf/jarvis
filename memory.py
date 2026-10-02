"""Jarvis's long-term memory: facts you ask it to remember ("my sister is Ama",
"I have lectures on Mondays at 8"). Kept in memory.json in the Jarvis folder, shared by
the PC and the phone, and added to every request so Jarvis can use them.
"""
import json
import os
import re
import threading

from anthropic import beta_tool

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory.json")
MAX_FACTS = 100
_lock = threading.Lock()


def facts() -> list[str]:
    with _lock:
        try:
            with open(FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []


def _save(items: list[str]) -> None:
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=1, ensure_ascii=False)


def prompt() -> str:
    """The memory, as a section to add to the system prompt ("" if there's nothing yet)."""
    known = facts()
    if not known:
        return ""
    return "\n\nThings the user has asked you to remember:\n" + "\n".join(f"- {f}" for f in known)


# Words that start with a capital letter but aren't names
_NOT_NAMES = {"My", "The", "His", "Her", "Our", "Their", "When", "Every", "Monday", "Tuesday",
              "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "January", "February",
              "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December", "She", "He", "They", "We", "You", "Jarvis"}


def names() -> list[str]:
    """People and places mentioned in the memory - helps speech-to-text spell them right."""
    found = re.findall(r"\b[A-Z][a-zA-Z]{1,}\b", " ".join(facts()))
    return list(dict.fromkeys(n for n in found if n not in _NOT_NAMES))


@beta_tool
def remember(fact: str) -> str:
    """Save a fact about the user for the future (people, routines, preferences, plans).
    Use when the user says "remember...", or tells you something clearly worth keeping.

    Args:
        fact: One short, self-contained sentence, e.g. "The user's sister is called Ama."
    """
    fact = " ".join(fact.split())[:300]
    if not fact:
        return "Nothing to remember."
    with _lock:
        try:
            with open(FILE, encoding="utf-8") as f:
                items = json.load(f)
        except (OSError, ValueError):
            items = []
        if fact in items:
            return "I already knew that."
        items.append(fact)
        _save(items[-MAX_FACTS:])
    return "Remembered."


@beta_tool
def forget(about: str) -> str:
    """Delete remembered facts that mention something (when the user says "forget...",
    or a fact has changed - then remember the new version).

    Args:
        about: A word or phrase from the fact(s) to delete, e.g. "sister".
    """
    with _lock:
        try:
            with open(FILE, encoding="utf-8") as f:
                items = json.load(f)
        except (OSError, ValueError):
            items = []
        kept = [f for f in items if about.lower() not in f.lower()]
        if len(kept) == len(items):
            return f"I didn't have anything remembered about {about}."
        _save(kept)
    return f"Forgot {len(items) - len(kept)} thing(s) about {about}."


MEMORY_TOOLS = [remember, forget]
