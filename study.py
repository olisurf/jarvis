"""Study planner: your lecture timetable, your deadlines, and the free time in between -
so Jarvis can plan study sessions that actually fit your week.

Kept in study.json in the Jarvis folder (personal, never uploaded):
    {"timetable": [{"day": "Mon", "start": "08:00", "end": "10:00", "course": "DCIT 201", "venue": "JQB 23"}],
     "deadlines": [{"title": "DCIT 201 assignment", "due": "2026-10-09", "hours": 6, "done": 1.5}],
     "day": {"start": "07:00", "end": "23:00"}}
"""
import datetime
import json
import os
import re
import threading

from anthropic import beta_tool

import messaging

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "study.json")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MIN_BLOCK = 45  # minutes: shorter gaps aren't worth planning a study session into
_lock = threading.Lock()


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("timetable", [])
    data.setdefault("deadlines", [])
    data.setdefault("day", {"start": "07:00", "end": "23:00"})
    return data


def _save(data: dict) -> None:
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# ---------------------------------------------------------------- free time

def _calendar_busy(days: int) -> dict[datetime.date, list[tuple[int, int, str]]]:
    """Timed events from the phone calendar, by date (empty if the phone isn't connected)."""
    busy: dict[datetime.date, list] = {}
    if not messaging.phone_connected():
        return busy
    ok, text = messaging.send_to_phone({"type": "calendar", "days": days})
    if not ok:
        return busy
    year = datetime.date.today().year
    for line in text.splitlines():
        # "Fri 2 Oct 09:00-10:00: Lecture @ JQB"
        found = re.match(r"\w{3} (\d{1,2}) (\w{3}) (\d{2}:\d{2})-(\d{2}:\d{2}): (.+)", line)
        if found:
            day = datetime.datetime.strptime(f"{found.group(1)} {found.group(2)} {year}", "%d %b %Y").date()
            busy.setdefault(day, []).append((_minutes(found.group(3)), _minutes(found.group(4)), found.group(5)))
    return busy


def free_blocks(days: int = 7, use_calendar: bool = True) -> dict[datetime.date, list[tuple[int, int]]]:
    """Free time per day (as minutes-from-midnight ranges): your waking hours, minus
    lectures, minus calendar events, minus what's already past today."""
    data = _load()
    start_of_day, end_of_day = _minutes(data["day"]["start"]), _minutes(data["day"]["end"])
    calendar = _calendar_busy(days) if use_calendar else {}
    now = datetime.datetime.now()
    result = {}
    for offset in range(days):
        date = datetime.date.today() + datetime.timedelta(days=offset)
        busy = [(_minutes(c["start"]), _minutes(c["end"])) for c in data["timetable"]
                if c["day"] == DAYS[date.weekday()]]
        busy += [(a, b) for a, b, _ in calendar.get(date, [])]
        begin = max(start_of_day, now.hour * 60 + now.minute + 15) if offset == 0 else start_of_day
        blocks, cursor = [], begin
        for a, b in sorted(busy):
            if a - cursor >= MIN_BLOCK:
                blocks.append((cursor, min(a, end_of_day)))
            cursor = max(cursor, b + 10)  # 10 minutes to get from one place to the next
        if end_of_day - cursor >= MIN_BLOCK:
            blocks.append((cursor, end_of_day))
        result[date] = [(a, b) for a, b in blocks if b - a >= MIN_BLOCK]
    return result


def free_hours(date: datetime.date) -> float:
    """Free hours on a day from the timetable alone (fast - used by the project estimate)."""
    blocks = free_blocks(days=(date - datetime.date.today()).days + 1, use_calendar=False).get(date, [])
    return sum(b - a for a, b in blocks) / 60


# ---------------------------------------------------------------- tools for the brain

@beta_tool
def set_timetable(classes: list[str]) -> str:
    """Save the user's weekly lecture timetable (replaces the old one). If they send a
    photo of it, read the photo first (get_phone_file) and pass every class here.

    Args:
        classes: One per class, like "Mon 08:00-10:00 DCIT 201 @ JQB 23" (24-hour times,
            "@ venue" optional). Repeat a course once for each weekly slot.
    """
    parsed, problems = [], []
    for line in classes:
        found = re.match(r"\s*(mon|tue|wed|thu|fri|sat|sun)\w*\s+(\d{1,2}[:.]\d{2})\s*-\s*(\d{1,2}[:.]\d{2})\s+(.+)",
                         line, flags=re.I)
        if not found:
            problems.append(line)
            continue
        course, _, venue = found.group(4).partition("@")
        parsed.append({"day": found.group(1).capitalize()[:3],
                       "start": _clock(_minutes(found.group(2).replace(".", ":"))),
                       "end": _clock(_minutes(found.group(3).replace(".", ":"))),
                       "course": course.strip(), "venue": venue.strip()})
    if not parsed:
        return "Couldn't read any classes - use the form \"Mon 08:00-10:00 DCIT 201 @ JQB 23\"."
    with _lock:
        data = _load()
        data["timetable"] = sorted(parsed, key=lambda c: (DAYS.index(c["day"]), c["start"]))
        _save(data)
    note = f" Couldn't read: {problems}" if problems else ""
    return f"Saved {len(parsed)} classes.{note}"


@beta_tool
def show_timetable(day: str = "") -> str:
    """The user's lecture timetable.

    Args:
        day: "Mon".."Sun", "today", "tomorrow", or empty for the whole week.
    """
    data = _load()
    if not data["timetable"]:
        return "No timetable saved yet - ask the user for it (or a photo of it)."
    if day.lower() in ("today", "tomorrow"):
        date = datetime.date.today() + datetime.timedelta(days=day.lower() == "tomorrow")
        day = DAYS[date.weekday()]
    classes = [c for c in data["timetable"] if not day or c["day"].lower() == day[:3].lower()]
    if not classes:
        return f"No classes on {day}."
    return "\n".join(f'{c["day"]} {c["start"]}-{c["end"]} {c["course"]}' + (f' @ {c["venue"]}' if c["venue"] else "")
                     for c in classes)


@beta_tool
def set_study_day(wake: str, sleep: str) -> str:
    """When the user's day starts and ends, so study is never planned while they sleep.

    Args:
        wake: Earliest study time, "HH:MM".
        sleep: Latest study time, "HH:MM".
    """
    with _lock:
        data = _load()
        data["day"] = {"start": _clock(_minutes(wake)), "end": _clock(_minutes(sleep))}
        _save(data)
    return f"Study day set to {data['day']['start']}-{data['day']['end']}."


@beta_tool
def add_deadline(title: str, due: str, hours_needed: float) -> str:
    """Track an assignment, exam or other deadline.

    Args:
        title: e.g. "DCIT 201 assignment" or "UGRC 150 exam".
        due: "YYYY-MM-DD".
        hours_needed: The user's estimate of the work left, in hours.
    """
    try:
        datetime.date.fromisoformat(due)
    except ValueError:
        return 'Error: due must look like "2026-10-09".'
    with _lock:
        data = _load()
        data["deadlines"] = [d for d in data["deadlines"] if d["title"].lower() != title.lower()]
        data["deadlines"].append({"title": title, "due": due, "hours": float(hours_needed), "done": 0.0})
        _save(data)
    return f"Tracking {title}, due {due} ({hours_needed} h of work)."


@beta_tool
def log_study(title: str, hours: float = 0, finished: bool = False) -> str:
    """Record work done on a deadline, or mark it finished (it then stops being planned).

    Args:
        title: Words from the deadline's title.
        hours: Hours just studied for it.
        finished: True if it's completely done.
    """
    with _lock:
        data = _load()
        match = next((d for d in data["deadlines"] if title.lower() in d["title"].lower()), None)
        if not match:
            return f'No deadline matches "{title}".'
        if finished:
            data["deadlines"].remove(match)
            _save(data)
            return f"{match['title']} is done - well done."
        match["done"] = round(match["done"] + float(hours), 2)
        _save(data)
        left = max(match["hours"] - match["done"], 0)
    return f"{match['title']}: {match['done']} h done, about {left:g} h left."


@beta_tool
def study_overview(days: int = 7) -> str:
    """Deadlines, and the user's free time over the next days (after lectures, calendar
    events and sleep). Use this to plan study sessions, then suggest a plan before
    adding anything (add_study_sessions).

    Args:
        days: How many days ahead to look (1-14).
    """
    days = max(1, min(int(days), 14))
    data = _load()
    today = datetime.date.today()
    lines = ["DEADLINES:"]
    for d in sorted(data["deadlines"], key=lambda d: d["due"]):
        due = datetime.date.fromisoformat(d["due"])
        left = max(d["hours"] - d["done"], 0)
        free = sum(free_hours(today + datetime.timedelta(days=i)) for i in range((due - today).days + 1)) if due >= today else 0
        status = "OVERDUE" if due < today else ("tight" if free < left * 2 else "ok")
        lines.append(f"- {d['title']}: due {due:%a %d %b} ({(due - today).days} days), "
                     f"~{left:g} h of work left, ~{free:.0f} free h before then [{status}]")
    if len(lines) == 1:
        lines.append("- none tracked (ask what's coming up and add_deadline)")
    if not data["timetable"]:
        lines.append("(No timetable saved - free time below ignores lectures. Ask for the timetable.)")
    lines.append(f"FREE TIME (study day {data['day']['start']}-{data['day']['end']}, gaps of {MIN_BLOCK}+ min):")
    for date, blocks in free_blocks(days).items():
        spans = ", ".join(f"{_clock(a)}-{_clock(b)}" for a, b in blocks) or "none"
        lines.append(f"- {date:%a %d %b}: {spans}")
    return "\n".join(lines)


@beta_tool
def add_study_sessions(sessions: list[str]) -> str:
    """Put agreed study sessions in the phone calendar - all at once, with one approval.
    Only after the user has agreed to the plan.

    Args:
        sessions: One per session, like "2026-10-03 14:00 90 DCIT 201 assignment"
            (date, start time, minutes, what to study).
    """
    import permissions
    parsed = []
    for line in sessions:
        found = re.match(r"\s*(\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})\s+(\d+)\s+(.+)", line)
        if found:
            start = datetime.datetime.strptime(f"{found.group(1)} {found.group(2)}", "%Y-%m-%d %H:%M")
            parsed.append((start, int(found.group(3)), found.group(4).strip()))
    if not parsed:
        return 'Couldn\'t read the sessions - use "2026-10-03 14:00 90 DCIT 201 assignment".'
    summary = "; ".join(f"{s:%a %H:%M} {m}min {t}" for s, m, t in parsed)
    if not permissions.ask(f"Jarvis wants to add {len(parsed)} study sessions to your calendar: {summary}",
                           spoken=f"Shall I add these {len(parsed)} study sessions to your calendar?"):
        return "The user declined."
    added = 0
    for start, minutes, topic in parsed:
        ok, _ = messaging.send_to_phone({"type": "calendar_add", "title": f"Study: {topic}", "notes": "Planned by Jarvis",
                                         "start": int(start.timestamp() * 1000),
                                         "end": int((start + datetime.timedelta(minutes=minutes)).timestamp() * 1000)})
        added += ok
    return f"Added {added} of {len(parsed)} study sessions to the calendar."


STUDY_TOOLS = [set_timetable, show_timetable, set_study_day, add_deadline, log_study,
               study_overview, add_study_sessions]
