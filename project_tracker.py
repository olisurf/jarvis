"""Project progress: which project is open in VS Code, how far along its plan is, and
whether it will be done by the deadline at your current pace.

Each project's plan is a PLAN.md checklist in its folder, which Jarvis writes when you
say "plan this project" (you can edit it by hand too):

    # Plan: My website
    Deadline: 2026-10-15
    - [x] Set up the project
    - [ ] Build the home page

Your pace is learned from how quickly items get ticked, recorded once a day in
tasks/progress.json, so estimates improve the longer a project runs.
"""
import datetime
import json
import os
import re
import subprocess
import threading
import urllib.parse

from anthropic import beta_tool

import permissions

PLAN_FILE = "PLAN.md"
HISTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasks", "progress.json")
VSCODE_STATE = os.path.expandvars(r"%APPDATA%\Code\User\globalStorage\storage.json")
_lock = threading.Lock()


# ---------------------------------------------------------------- finding the project

def active_project() -> str | None:
    """The folder open in the VS Code window used most recently (None if VS Code is closed)."""
    import pygetwindow as gw
    if not any(t.endswith("Visual Studio Code") for t in gw.getAllTitles()):
        return None
    try:
        with open(VSCODE_STATE, encoding="utf-8") as f:
            uri = json.load(f)["windowsState"]["lastActiveWindow"]["folder"]
    except (OSError, ValueError, KeyError):
        return None
    path = urllib.parse.unquote(urllib.parse.urlparse(uri).path).lstrip("/")
    return os.path.normpath(path) if os.path.isdir(path) else None


# ---------------------------------------------------------------- reading the plan

def read_plan(folder: str) -> dict | None:
    try:
        with open(os.path.join(folder, PLAN_FILE), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    items = re.findall(r"^\s*[-*] \[( |x|X)\] (.+)$", text, flags=re.M)
    deadline = re.search(r"^Deadline:\s*(\d{4}-\d{2}-\d{2})", text, flags=re.M)
    title = re.search(r"^#\s*(?:Plan:\s*)?(.+)$", text, flags=re.M)
    return {
        "title": title.group(1).strip() if title else os.path.basename(folder),
        "deadline": datetime.date.fromisoformat(deadline.group(1)) if deadline else None,
        "done": sum(1 for mark, _ in items if mark.lower() == "x"),
        "total": len(items),
        "next": next((step.strip() for mark, step in items if mark == " "), None),
    }


def _git(folder: str, *args: str) -> str:
    try:
        result = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)  # no flashing black window
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _git_state(folder: str) -> dict:
    # Only count the project's own repo, not one that happens to contain it (e.g. the home folder)
    root = _git(folder, "rev-parse", "--show-toplevel")
    if not root or os.path.normcase(os.path.normpath(root)) != os.path.normcase(folder):
        return {}
    last = _git(folder, "log", "-1", "--format=%s|%cr")
    message, _, when = last.partition("|")
    return {"branch": _git(folder, "branch", "--show-current"),
            "last_commit": message, "last_commit_when": when,
            "changed_files": len([l for l in _git(folder, "status", "--porcelain").splitlines() if l.strip()])}


# ---------------------------------------------------------------- pace and estimate

def _record(folder: str, done: int, total: int) -> list[dict]:
    """Keep one progress reading per day per project; returns that project's history."""
    today = datetime.date.today().isoformat()
    with _lock:
        try:
            with open(HISTORY, encoding="utf-8") as f:
                history = json.load(f)
        except (OSError, ValueError):
            history = {}
        days = history.setdefault(folder, [])
        if days and days[-1]["date"] == today:
            days[-1].update(done=done, total=total)
        else:
            days.append({"date": today, "done": done, "total": total})
        del days[:-60]
        os.makedirs(os.path.dirname(HISTORY), exist_ok=True)
        with open(HISTORY, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=1)
        return days


def _finish_date(today: datetime.date, typical_days: float) -> datetime.date:
    """When `typical_days` of work will be done, going by your timetable: a day packed with
    lectures counts as less working time, a free day as more. Without a timetable every
    day counts the same."""
    try:
        import study
        ahead = [study.free_hours(today + datetime.timedelta(days=i)) for i in range(1, 15)]
    except Exception:
        ahead = []
    usual = sorted(ahead)[len(ahead) // 2] if ahead else 0
    if usual < 0.5:  # no timetable (or no free time at all): plain calendar days
        return today + datetime.timedelta(days=round(typical_days + 0.49))
    import study
    done, day = 0.0, today
    while done < typical_days and (day - today).days < 365:
        day += datetime.timedelta(days=1)
        done += min(study.free_hours(day) / usual, 1.5)
    return day


def status(folder: str) -> dict:
    """Everything the HUD and Jarvis need about one project."""
    plan = read_plan(folder)
    info = {"name": os.path.basename(folder), "folder": folder, "plan": plan is not None, **_git_state(folder)}
    if not plan or not plan["total"]:
        return info
    done, total = plan["done"], plan["total"]
    info.update(title=plan["title"], done=done, total=total, next=plan["next"],
                percent=round(100 * done / total))
    today = datetime.date.today()
    if plan["deadline"]:
        info["deadline"] = plan["deadline"].isoformat()
        info["days_left"] = (plan["deadline"] - today).days

    # Pace: items ticked per day, over up to the last 14 days of readings
    days = _record(folder, done, total)
    start = next((d for d in days if (today - datetime.date.fromisoformat(d["date"])).days <= 14), days[0])
    elapsed = (today - datetime.date.fromisoformat(start["date"])).days
    gained = done - start["done"]
    remaining = total - done
    if remaining == 0:
        info["verdict"] = "Complete"
    elif elapsed >= 2 and gained > 0:
        per_day = gained / elapsed
        finish = _finish_date(today, remaining / per_day)
        info["eta"] = finish.isoformat()
        info["eta_days"] = (finish - today).days
        if plan["deadline"]:
            behind = (finish - plan["deadline"]).days
            info["verdict"] = "On track" if behind <= 0 else f"{behind} day{'s' if behind != 1 else ''} behind"
    else:
        info["verdict"] = "Learning your pace"  # needs a couple of days of ticked items
    if plan["deadline"] and info.get("days_left", 0) < 0 and remaining:
        info["verdict"] = "Overdue"
    return info


def hud_status() -> dict | None:
    folder = active_project()
    return status(folder) if folder else None


# ---------------------------------------------------------------- tools for the brain

def _folder(project_folder: str) -> str | None:
    folder = os.path.normpath(project_folder) if project_folder else active_project()
    return folder if folder and os.path.isdir(folder) else None


@beta_tool
def project_status(project_folder: str = "") -> str:
    """How a coding project is going: plan progress, deadline, estimated finish, git state.

    Args:
        project_folder: Full path of the project. Leave empty for the one open in VS Code.
    """
    folder = _folder(project_folder)
    if not folder:
        return "No project is open in VS Code - give me the project folder."
    s = status(folder)
    lines = [f"Project: {s.get('title', s['name'])} ({folder})"]
    if s["plan"] and s.get("total"):
        lines.append(f"Progress: {s['done']} of {s['total']} steps ({s['percent']}%). Next: {s.get('next') or 'nothing - all done'}")
        if s.get("deadline"):
            lines.append(f"Deadline: {s['deadline']} ({s['days_left']} days left)")
        if s.get("eta"):
            lines.append(f"At your pace you'll finish around {s['eta']}.")
        lines.append(f"Status: {s.get('verdict', '')}")
    else:
        lines.append("No PLAN.md yet - offer to make one with plan_project.")
    if s.get("branch") is not None and "last_commit" in s:
        lines.append(f"Git: branch {s['branch']}, last commit \"{s['last_commit']}\" {s['last_commit_when']}, "
                     f"{s['changed_files']} uncommitted file(s)")
    return "\n".join(lines)


@beta_tool
def plan_project(project_folder: str, title: str, steps: list[str], deadline: str = "") -> str:
    """Write a project's plan (PLAN.md checklist) so Jarvis can track progress and time
    left. Look at the project first so the steps are concrete. The user must approve.

    Args:
        project_folder: Full path of the project ("" = the one open in VS Code).
        title: The project's name.
        steps: 5-15 concrete steps, in order, each small enough for a session or two.
        deadline: When it must be done, as "YYYY-MM-DD" ("" if none).
    """
    folder = _folder(project_folder)
    if not folder:
        return "No project is open in VS Code - give me the project folder."
    if deadline:
        try:
            datetime.date.fromisoformat(deadline)
        except ValueError:
            return 'Error: deadline must look like "2026-10-15".'
    path = os.path.join(folder, PLAN_FILE)
    old = read_plan(folder)
    if not permissions.ask(f"Jarvis wants to {'replace' if old else 'create'} {path} with {len(steps)} steps"
                           + (f", due {deadline}" if deadline else ""),
                           spoken=f"I'd like to write a {len(steps)} step plan for {title}"):
        return "The user declined."
    text = f"# Plan: {title}\n" + (f"Deadline: {deadline}\n" if deadline else "") + "\n"
    text += "".join(f"- [ ] {s.strip()}\n" for s in steps if s.strip())
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return f"Plan saved to {path}. Tick items by changing [ ] to [x], or ask me to."


@beta_tool
def tick_project_step(step: str, project_folder: str = "") -> str:
    """Mark a step of a project's plan as done.

    Args:
        step: Words from the step to tick off.
        project_folder: Full path of the project ("" = the one open in VS Code).
    """
    folder = _folder(project_folder)
    path = os.path.join(folder, PLAN_FILE) if folder else ""
    if not folder or not os.path.exists(path):
        return "That project has no PLAN.md yet."
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines(keepends=True)
    for i, line in enumerate(lines):
        if re.match(r"^\s*[-*] \[ \] ", line) and step.lower() in line.lower():
            lines[i] = line.replace("[ ]", "[x]", 1)
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines)
            return f"Ticked off: {line.split('] ', 1)[1].strip()}"
    return f"No unticked step mentions \"{step}\"."


PROJECT_TOOLS = [project_status, plan_project, tick_project_step]
