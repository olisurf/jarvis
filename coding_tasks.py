"""Hands long coding jobs to Claude Code, which works on them in the background.

Claude Code runs on your claude.ai subscription (not API credits) and only works
inside the project folder you give it. Jarvis announces when each job finishes.
"""
import datetime
import json
import os
import queue
import shutil
import subprocess
import threading
import time

import psutil
from anthropic import beta_tool

import notify
import permissions

TASKS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasks")
TASKS_FILE = os.path.join(TASKS_DIR, "tasks.json")

# Finished-job messages waiting to be announced (text mode prints them, voice mode speaks them)
announcements: queue.Queue = queue.Queue()

UNATTENDED_NOTE = """

You are working unattended - the user is away and cannot answer questions.
Make sensible decisions yourself and finish the whole task. Run the project's
build/tests if it has them and fix what breaks. Do not push to any remote,
deploy, or delete anything outside this task. End with a short plain-English
summary (2-4 sentences) of what you changed and anything the user must check."""


def _load() -> list[dict]:
    try:
        with open(TASKS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return []


def _save(tasks: list[dict]) -> None:
    os.makedirs(TASKS_DIR, exist_ok=True)
    with open(TASKS_FILE, "w", encoding="utf-8") as f:
        json.dump(tasks, f, indent=2)


def _git_root(folder: str) -> str | None:
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=folder,
                            capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return os.path.normcase(os.path.abspath(result.stdout.strip())) if result.returncode == 0 else None


def _is_finished(task: dict) -> bool:
    """Done once Claude Code has written its result (it does so as it exits) or has stopped."""
    try:
        wrote_result = os.path.getsize(task["output_file"]) > 0
    except OSError:
        wrote_result = False
    return wrote_result or not _pid_alive(task["pid"])


def _pid_alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _read_result(task: dict) -> dict:
    try:
        with open(task["output_file"], encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"is_error": True, "result": "Claude Code stopped without a result. See " + task["error_file"]}


# ---------------------------------------------------------------- tools

@beta_tool
def start_coding_task(project_folder: str, task: str) -> str:
    """Hand a coding job to Claude Code, which works on it in the background (it can take
    minutes to hours). Use for building features, fixing bugs, refactoring - real project work.
    Jarvis announces when it's done. The user must approve first.

    Args:
        project_folder: Full path of the project folder Claude Code should work in.
        task: A complete, detailed description of what to build or fix and what "done" means.
    """
    claude = shutil.which("claude")
    if not claude:
        return "Claude Code isn't installed on this computer (the 'claude' command wasn't found)."
    folder = os.path.abspath(project_folder)
    if not os.path.isdir(folder):
        return f"The folder {folder} doesn't exist."

    root = _git_root(folder)
    if root == os.path.normcase(folder):
        safety = "Changes are tracked by git, so they can be reviewed and undone."
    else:
        safety = ("WARNING: this folder has no git history of its own, so changes will be "
                  "hard to undo. Suggest the user runs 'git init' and commits first.")

    name = os.path.basename(folder)
    if not permissions.ask(
            f"Jarvis wants Claude Code to work unattended in {folder}:\n     {task}\n     {safety}",
            spoken=f"I'd like Claude Code to work on the {name} project while you're away"):
        return "The user declined."

    os.makedirs(TASKS_DIR, exist_ok=True)
    task_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    output_file = os.path.join(TASKS_DIR, f"{task_id}.json")
    error_file = os.path.join(TASKS_DIR, f"{task_id}.log")
    # Remove Jarvis's API key so Claude Code uses the claude.ai subscription, not API credits
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")}
    with open(output_file, "w", encoding="utf-8") as out, open(error_file, "w", encoding="utf-8") as err:
        process = subprocess.Popen(
            [claude, "-p", "--permission-mode", "auto", "--output-format", "json",
             "--name", f"Jarvis: {name}"],
            stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=folder, env=env,
            text=True, encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    process.stdin.write(task + UNATTENDED_NOTE)
    process.stdin.close()

    tasks = _load()
    tasks.append({"id": task_id, "folder": folder, "task": task, "pid": process.pid,
                  "started": time.time(), "output_file": output_file,
                  "error_file": error_file, "announced": False})
    _save(tasks)
    return (f"Started Claude Code on {name} (job {task_id}). It's working in the background; "
            f"I'll announce when it finishes. {safety}")


@beta_tool
def check_coding_tasks() -> str:
    """See the status and results of coding jobs handed to Claude Code."""
    tasks = _load()
    if not tasks:
        return "No coding jobs have been started."
    lines = []
    for t in tasks[-10:]:
        minutes = (time.time() - t["started"]) / 60
        name = os.path.basename(t["folder"])
        if not _is_finished(t):
            lines.append(f"- {name}: still working ({minutes:.0f} min so far). Task: {t['task'][:100]}")
            continue
        result = _read_result(t)
        status = "FAILED" if result.get("is_error") else "done"
        lines.append(f"- {name}: {status}. Task: {t['task'][:100]}\n  Result: {result.get('result', '')[:1500]}")
    return "\n".join(lines)


CODING_TOOLS = [start_coding_task, check_coding_tasks]


# ---------------------------------------------------------------- announcements

def _watch() -> None:
    """Background loop: when a job finishes, queue an announcement (once)."""
    while True:
        tasks = _load()
        changed = False
        for t in tasks:
            if not t["announced"] and _is_finished(t):
                result = _read_result(t)
                name = os.path.basename(t["folder"])
                if result.get("is_error"):
                    message = f"Sir, the coding job on {name} ran into a problem. Ask me to check coding tasks for details."
                else:
                    message = f"Sir, Claude Code has finished the job on {name}. {result.get('result', '')}"
                announcements.put(message)
                notify.push(f"Coding job {'failed' if result.get('is_error') else 'finished'}: {name}",
                            message.removeprefix("Sir, "), tags=["computer"])
                t["announced"] = changed = True
        if changed:
            _save(tasks)
        time.sleep(15)


def start_watcher() -> None:
    threading.Thread(target=_watch, daemon=True).start()
