"""What the PC HUD's buttons do when clicked. Only this fixed list of actions exists -
the page can't ask for anything else (no commands, no arbitrary programs or paths).
Nothing here needs approval: you clicked it yourself.
"""
import json
import os
import subprocess
import urllib.parse

import pyautogui

import permissions

HOME = os.path.expanduser("~")
JARVIS = os.path.dirname(os.path.abspath(__file__))
CITY = os.getenv("JARVIS_CITY", "Accra")

# Apps, by their name in the Start menu (looked up once, so reinstalls don't break them)
APPS = {"vscode": "Visual Studio Code", "chrome": "Google Chrome", "spotify": "Spotify",
        "whatsapp": "WhatsApp", "instagram": "Instagram", "steam": "Steam", "xbox": "XBOX",
        "settings": "Settings", "taskmgr": "Task Manager"}

FOLDERS = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "music": "Music",
           "pictures": "Pictures", "videos": "Videos", "onedrive": "OneDrive",
           "screenshots": os.path.join("Pictures", "Screenshots"), "home": ""}

PLACES = {"thispc": "shell:MyComputerFolder", "explorer": "shell:Home", "controlpanel": "control",
          "drive_c": "C:\\", "jarvis": JARVIS, "power": "ms-settings:batterysaver"}

SITES = {"gmail": "https://mail.google.com", "youtube": "https://www.youtube.com",
         "facebook": "https://www.facebook.com", "snapchat": "https://web.snapchat.com",
         "maps": "https://maps.google.com", "calendar": "https://calendar.google.com",
         "weather": "https://www.google.com/search?q=" + urllib.parse.quote(f"weather {CITY}")}

_start_menu: dict[str, str] | None = None


def _app_id(name: str) -> str | None:
    global _start_menu
    if _start_menu is None:
        result = subprocess.run(["powershell", "-NoProfile", "-Command",
                                 "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json"],
                                capture_output=True, text=True, timeout=30,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            _start_menu = {a["Name"]: a["AppID"] for a in json.loads(result.stdout or "[]")}
        except (ValueError, TypeError):
            _start_menu = {}
    return _start_menu.get(name)


def run(action: str, value: str = "") -> bool:
    """Do one HUD action. Returns True if the HUD should hide (something opened on screen)."""
    kind, _, key = action.partition(":")
    if permissions.is_blocked(action) or permissions.is_blocked(value):
        return False
    if kind == "app" and key in APPS:
        app_id = _app_id(APPS[key])
        if app_id:
            os.startfile("shell:AppsFolder\\" + app_id)
        return bool(app_id)
    if kind == "folder" and key in FOLDERS:
        path = os.path.join(HOME, FOLDERS[key])
        os.startfile(path if os.path.isdir(path) else HOME)
        return True
    if kind == "place" and key in PLACES:
        os.startfile(PLACES[key])
        return True
    if kind == "site" and key in SITES:
        os.startfile(SITES[key])
        return True
    if action == "project:plan":  # the project panel: open its plan (or the folder)
        import project_tracker
        folder = project_tracker.active_project()
        if folder:
            plan = os.path.join(folder, project_tracker.PLAN_FILE)
            os.startfile(plan if os.path.exists(plan) else folder)
        return bool(folder)
    if kind == "mode":  # keyboard shortcuts and the panels' close buttons (modes.py)
        import modes
        modes.action(key)
        return False
    if kind == "search" and value.strip():
        os.startfile("https://www.google.com/search?q=" + urllib.parse.quote(value.strip()[:300]))
        return True
    if kind == "media" and key in ("playpause", "nexttrack", "prevtrack"):
        pyautogui.press(key)
    elif kind == "volume" and key in ("up", "down"):
        pyautogui.press("volume" + key, presses=2)
    elif action == "desktop":
        pyautogui.hotkey("win", "d")
        return True
    return False
