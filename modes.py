"""Jarvis's modes: the workspace (with live research), Devil mode, the commands card,
backgrounds and the shutdown check. These voice commands are recognised here, instantly,
with no AI call - so they're fast and don't use up the free AI limits.
"""
import re

state = {"devil": False, "background": "classic", "overlay": None}  # overlay: workspace/commands
BACKGROUNDS = ["classic", "nebula"]
_hud = None  # the pop-up HUD, once it exists (set by attach)


def attach(hud) -> None:
    global _hud
    _hud = hud


def address() -> str:
    """What Jarvis calls the user: "sir", or "boss" in Devil mode."""
    return "boss" if state["devil"] else "sir"


def prompt() -> str:
    """Extra instructions for the brain while a mode is on."""
    if not state["devil"]:
        return ""
    return ("\n\nDEVIL MODE IS ON: be sharp, blunt and intense - straight to the point, no "
            "softening, brutally honest opinions when asked (never cruel, never unsafe). "
            'Call the user "boss" instead of "sir". Very short, punchy replies.')


# ---------------------------------------------------------------- recognising commands

_FILLER = re.compile(r"^(hey |ok |okay |yo |so |now |alright |can you |could you |please |"
                     r"jarvis |let me see |show me |i want |i wanna )+")


def _clean(heard: str) -> str:
    # Speech-to-text often turns "Jarvis," into another word ("Asia, switch to..."):
    # drop a short opening phrase that ends in a comma
    heard = re.sub(r"^[^,]{1,15},\s*(?=\w)", "", heard.strip())
    text = re.sub(r"[^a-z0-9' ]", " ", heard.lower())
    text = re.sub(r"\s+", " ", text).strip()
    text = _FILLER.sub("", text).strip()
    return re.sub(r"( please| jarvis| for me)+$", "", text).strip()


# Searched for inside short sentences, so extra or misheard words around them don't matter
# ("Asia, switch to devil mode, devil" still works). Checked in this order.
COMMANDS = [
    (r"back to normal|normal mode|(turn off|deactivate|disable|exit|stop|end|kill) (the )?devil|"
     r"devil('?s)? (mode )?off|calm down", "devil_off"),
    (r"\b(devil|devils|devil's)\b|\bevil mode\b|\bred mode\b|"
     r"(switch|turn|go|change) (on |in)?to (the )?(red|evil|double|devil|level|phone) mode", "devil_on"),
    (r"(let'?s|lets|time to) (get to|go to|get) work|\bget to work\b|\bworkspace\b", "workspace"),
    (r"\bcommands\b|what can you do|what you can do", "commands"),
    # "change the background", or just "...background" in 3 words or fewer ("Tinder background")
    (r"\b(change|switch|next|new)\b.*\bbackground\b|^(\S+ ){0,2}background$|\bwallpaper\b|"
     r"\bnebula\b|\bclassic (view|mode|look|theme)\b|change the theme", "background"),
    (r"back to (the )?(main )?screen|main screen|close (the |that |this )?(workspace|panel|commands|card|that|it)\b|"
     r"hide (the )?(workspace|commands|card)", "close"),
]
_RESEARCH = re.compile(r"^(research|look into|look up|dig into|find out about|investigate)\s+(.{3,})$")
SHORT = 10  # words: longer sentences are real requests for the brain, not mode commands


def recognise(heard: str):
    """("command", value) for a mode command, or None for everything else."""
    text = _clean(heard)
    match = _RESEARCH.match(text)
    if match:
        return "research", match.group(2)
    if len(text.split()) > SHORT:
        return None
    for pattern, command in COMMANDS:
        if re.search(pattern, text):
            value = "nebula" if "nebula" in text else "classic" if "classic" in text else ""
            return command, value
    return None


def shutdown_intent(heard: str) -> str | None:
    """ "now" (just do it), "ask" (check first) or None. "Shut down my computer" is neither:
    that's a request about the PC, not Jarvis."""
    text = _clean(heard)
    off = r"(shut ?down|power down|power off|switch off|turn off|go offline|sign off)"
    if re.fullmatch(rf"({off}( yourself)?|shut yourself down) (right )?now", text):
        return "now"
    if re.fullmatch(rf"{off}( yourself)?|shut yourself down|"
                    rf"(i think |maybe )?(i'?ll |i will |i can |you can |let me |you should |time to |go ahead and )"
                    rf"(let you )?({off}|shut yourself down)( now| for now| for today)?", text):
        return "ask"
    return None


# ---------------------------------------------------------------- doing them

def handle(command: str, value: str, speak) -> None:
    """Carry out a mode command (except research, which research.py runs)."""
    who = address()
    if command == "workspace":
        open_workspace()
        speak(f"Workspace is up, {who}. Say research, and a topic.")
    elif command == "devil_on":
        set_devil(True)
        speak("Devil mode. No more nice guy, boss.")
    elif command == "devil_off":
        set_devil(False)
        speak("Devil mode off. Back to normal, sir.")
    elif command == "commands":
        show_commands()
        speak(f"Here's everything I can do, {who}.")
    elif command == "background":
        name = next_background(value)
        speak(f"{name.capitalize()} background, {who}.")
    elif command == "close":
        close_overlay()
        speak(f"Back to the main screen, {who}.")


def set_devil(on: bool) -> None:
    state["devil"] = on
    _ui("setTheme", {"devil": on, "background": state["background"]})


def next_background(wanted: str = "") -> str:
    current = BACKGROUNDS.index(state["background"])
    state["background"] = wanted if wanted in BACKGROUNDS and wanted != state["background"] \
        else BACKGROUNDS[(current + 1) % len(BACKGROUNDS)]
    _ui("setTheme", {"devil": state["devil"], "background": state["background"]})
    return state["background"]


def open_workspace() -> None:
    state["overlay"] = "workspace"
    _ui("openWorkspace", {"status": f"WORKSPACE IS LIVE, {address().upper()}."})


def show_commands() -> None:
    state["overlay"] = "commands"
    _ui("showCommands", True)


def close_overlay() -> None:
    state["overlay"] = None
    _ui("closeOverlay")


def overlay_closed_on_page() -> None:
    """Esc or ✕ on the HUD closed the panel itself."""
    state["overlay"] = None


def action(key: str) -> None:
    """The HUD's keyboard shortcuts and buttons (via hud_actions.py)."""
    if key == "devil":
        set_devil(not state["devil"])
    elif key == "background":
        next_background()
    elif key == "commands":
        close_overlay() if state["overlay"] == "commands" else show_commands()
    elif key == "workspace":
        close_overlay() if state["overlay"] == "workspace" else open_workspace()
    elif key == "closed":
        overlay_closed_on_page()


def _ui(function: str, *args) -> None:
    if _hud is not None:
        _hud.ui(function, *args)
