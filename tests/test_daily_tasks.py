"""Daily Tasks on Dashboard (Haroon 2026-12-15)."""
import sys
from pathlib import Path

import pytest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))

from core import tasks as tasks_module  # noqa: E402


def test_grouping_today_overdue_upcoming():
    store_tasks = [
        tasks_module.make_task("Old undone", "2026-12-14"),
        tasks_module.make_task("Old done", "2026-12-14"),
        tasks_module.make_task("Today B", "2026-12-15", "18:00"),
        tasks_module.make_task("Today A", "2026-12-15", "09:00"),
        tasks_module.make_task("Tomorrow", "2026-12-16"),
    ]
    store_tasks[1]["done"] = True
    grouped = tasks_module.group_tasks(store_tasks, "2026-12-15")
    assert [t["text"] for t in grouped["overdue"]] == ["Old undone"]
    assert [t["text"] for t in grouped["today"]] == \
        ["Today A", "Today B"]
    assert [t["text"] for t in grouped["upcoming"]] == ["Tomorrow"]
    assert grouped["today_remaining"] == 2
    assert grouped["overdue_count"] == 1


def test_store_add_complete_edit_delete_persists(tmp_path):
    path = tmp_path / "daily_tasks.json"
    store = tasks_module.TaskStore(path)
    task = store.add("Upload Islamic video", "2026-12-15", "20:00")
    # Fresh store instance = app restart, task still there.
    again = tasks_module.TaskStore(path)
    assert [t["text"] for t in again.load()] == \
        ["Upload Islamic video"]
    again.update(task["id"], done=True)
    assert tasks_module.TaskStore(path).load()[0]["done"] is True
    again.update(task["id"], text="Upload Doodle video",
                 date="2026-12-16")
    loaded = tasks_module.TaskStore(path).load()[0]
    assert loaded["text"] == "Upload Doodle video"
    assert loaded["date"] == "2026-12-16"
    assert again.delete(task["id"]) is True
    assert tasks_module.TaskStore(path).load() == []
    assert again.delete(task["id"]) is False


def test_validation_plain_errors():
    with pytest.raises(ValueError):
        tasks_module.make_task("  ", "2026-12-15")
    with pytest.raises(ValueError):
        tasks_module.make_task("X", "15-12-2026")
    with pytest.raises(ValueError):
        tasks_module.make_task("X", "2026-02-30")
    with pytest.raises(ValueError):
        tasks_module.make_task("X", "2026-12-15", "25:99")


def test_dashboard_markup_and_api_wiring():
    html = (CODE / "web" / "index.html").read_text(encoding="utf-8")
    for marker in ("Daily Tasks", "Today's tasks", 'id="taskForm"',
                   'id="taskDate"', 'id="taskToday"',
                   'id="taskOverdue"', 'id="taskUpcoming"',
                   'id="tasksBadge"'):
        assert marker in html
    js = (CODE / "web" / "dashboard.js").read_text(encoding="utf-8")
    assert "/api/tasks" in js
    server = (CODE / "server.py").read_text(encoding="utf-8")
    assert '"/api/tasks"' in server
    assert "daily_tasks.json" in server
    css = (CODE / "web" / "style.css").read_text(encoding="utf-8")
    assert ".task-row" in css and ".tasks-badge" in css


def test_activity_clear_watermark_never_deletes():
    server = (CODE / "server.py").read_text(encoding="utf-8")
    assert '"/api/activity/clear"' in server
    assert "activity_cleared.json" in server
    assert "cleared_at" in server
    html = (CODE / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="activityClear"' in html
    assert "Saved projects and videos stay safe" in html
    js = (CODE / "web" / "dashboard.js").read_text(encoding="utf-8")
    assert "/api/activity/clear" in js
    assert "window.confirm" in js
