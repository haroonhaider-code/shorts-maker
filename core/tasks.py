"""Daily tasks for the Dashboard (Haroon 2026-12-15).

Pure logic + local JSON storage. Tasks live in one file under the
app storage dir on Haroon's laptop only - no cloud, no account.
A task: {id, text, date (YYYY-MM-DD), time (HH:MM or ""), note,
done (bool), created_at}. Grouping is by the task's own date, so a
task added for a day shows on that day.
"""
import json
import re
import uuid
from datetime import date, datetime
from pathlib import Path

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def valid_date(value):
    if not _DATE_RE.match(str(value or "")):
        return False
    try:
        date.fromisoformat(str(value))
    except ValueError:
        return False
    return True


def make_task(text, day, time="", note=""):
    text = " ".join(str(text or "").split())
    if not text:
        raise ValueError("Write the task first.")
    if len(text) > 200:
        raise ValueError("Task is too long (200 letters max).")
    if not valid_date(day):
        raise ValueError("Pick a valid date.")
    time = str(time or "").strip()
    if time and not _TIME_RE.match(time):
        raise ValueError("Pick a valid time.")
    return {
        "id": uuid.uuid4().hex[:12],
        "text": text,
        "date": str(day),
        "time": time,
        "note": " ".join(str(note or "").split())[:200],
        "done": False,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def group_tasks(tasks, today):
    """Split into overdue / today / upcoming, each sorted by
    date, time (timed first), then creation. Done tasks stay in
    their day group; overdue means past date and not done."""
    groups = {"overdue": [], "today": [], "upcoming": []}
    for task in tasks:
        if task["date"] < today and not task.get("done"):
            groups["overdue"].append(task)
        elif task["date"] == today:
            groups["today"].append(task)
        elif task["date"] > today:
            groups["upcoming"].append(task)
        # past + done: history, not shown on the dashboard
    for items in groups.values():
        items.sort(key=lambda t: (t["date"], t.get("time") or "99:99",
                                  t.get("created_at") or ""))
    groups["today_remaining"] = sum(
        1 for t in groups["today"] if not t.get("done"))
    groups["overdue_count"] = len(groups["overdue"])
    return groups


class TaskStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        tasks = data.get("tasks") if isinstance(data, dict) else data
        out = []
        for t in tasks or []:
            if isinstance(t, dict) and t.get("id") and \
                    t.get("text") and valid_date(t.get("date")):
                out.append({
                    "id": str(t["id"]), "text": str(t["text"])[:200],
                    "date": str(t["date"]),
                    "time": str(t.get("time") or ""),
                    "note": str(t.get("note") or "")[:200],
                    "done": bool(t.get("done")),
                    "created_at": str(t.get("created_at") or ""),
                })
        return out

    def save(self, tasks):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tasks": tasks}, ensure_ascii=False,
                                  indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, text, day, time="", note=""):
        tasks = self.load()
        task = make_task(text, day, time, note)
        tasks.append(task)
        self.save(tasks)
        return task

    def update(self, task_id, **fields):
        tasks = self.load()
        for task in tasks:
            if task["id"] == task_id:
                if "done" in fields:
                    task["done"] = bool(fields["done"])
                if "text" in fields:
                    text = " ".join(str(fields["text"]).split())
                    if not text:
                        raise ValueError("Write the task first.")
                    task["text"] = text[:200]
                if "date" in fields:
                    if not valid_date(fields["date"]):
                        raise ValueError("Pick a valid date.")
                    task["date"] = str(fields["date"])
                if "time" in fields:
                    time = str(fields["time"] or "").strip()
                    if time and not _TIME_RE.match(time):
                        raise ValueError("Pick a valid time.")
                    task["time"] = time
                if "note" in fields:
                    task["note"] = " ".join(
                        str(fields["note"] or "").split())[:200]
                self.save(tasks)
                return task
        return None

    def delete(self, task_id):
        tasks = self.load()
        kept = [t for t in tasks if t["id"] != task_id]
        if len(kept) == len(tasks):
            return False
        self.save(kept)
        return True
