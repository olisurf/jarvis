"""One place that asks the user yes/no before Jarvis does something risky.

Text mode asks in the terminal. Voice mode swaps in a spoken question (see voice.py).
Requests sent from the phone ask on the phone instead (see remote.py).
"""
import threading


def _ask_in_terminal(question: str, spoken: str) -> bool:
    answer = input(f"\n  ⚠  {question} (y/n) ")
    return answer.strip().lower() in ("y", "yes")


_asker = _ask_in_terminal
_this_thread = threading.local()  # lets one request (e.g. from the phone) ask its own way


def set_asker(fn) -> None:
    """Replace how questions are asked, e.g. by voice."""
    global _asker
    _asker = fn


def set_asker_for_this_thread(fn) -> None:
    """Ask a different way, only for requests handled on the current thread."""
    _this_thread.asker = fn


# Apps Jarvis must never open, read or control - on the PC or the phone
BLOCKED_APPS = ("telegram",)
BLOCKED_REPLY = "That app is off-limits to Jarvis."


def is_blocked(text: str) -> bool:
    """True if a name, path or window title belongs to an off-limits app."""
    return any(app in str(text).lower() for app in BLOCKED_APPS)


# ---------------------------------------------------------------- locked phone
# "Hey Jarvis" on a locked phone may only use tools that reveal nothing private.
# Everything else refuses (and the phone then asks for an unlock and tries again).
LOCKED_ALLOWED = {"get_current_time", "web_search", "read_webpage", "phone_status", "phone_control"}
LOCKED_REPLY = ("Not available: the user's phone is locked. Tell them this needs the phone "
                "unlocked - don't guess or use other tools to work around it.")


def set_phone_locked(locked: bool) -> None:
    """Mark requests on the current thread as coming from a locked phone (remote.py)."""
    _this_thread.locked = locked
    _this_thread.blocked = False


def phone_locked() -> bool:
    return getattr(_this_thread, "locked", False)


def blocked_while_locked() -> bool:
    """True if this request tried something that needs the phone unlocked."""
    return getattr(_this_thread, "blocked", False)


def guard_for_locked_phone(tools: list) -> list:
    """Wrap every private tool so it refuses while the phone is locked. This is enforced
    here, in code - not left to the AI's judgement."""
    for tool in tools:
        if not hasattr(tool, "call") or tool.name in LOCKED_ALLOWED:
            continue

        def call(args, _original=tool.call):
            if phone_locked():
                _this_thread.blocked = True
                return LOCKED_REPLY
            return _original(args)

        tool.call = call
    return tools


def ask(question: str, spoken: str | None = None) -> bool:
    """question: full detail shown on screen. spoken: short version for voice mode."""
    asker = getattr(_this_thread, "asker", None) or _asker
    return asker(question, spoken or question)
