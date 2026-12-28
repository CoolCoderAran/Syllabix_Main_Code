"""Import from Microsoft To Do in headless Chromium, to Microsoft and back (tests/e2e/todo_import.e2e.js)."""
import os
import uuid

from werkzeug.security import generate_password_hash

from calendar_providers import base
from support.microsoft_todo import FakeToDo
from support.node import E2E, checks_from, run_node


def test_a_student_brings_their_tasks_along(node, playwright_node, live_server, make_user, sql, monkeypatch):
    sql("DELETE FROM auth_throttle")
    for name in "MS_CLIENT_ID", "MS_CLIENT_SECRET":
        monkeypatch.setenv(name, "x")
    todo = FakeToDo()
    todo.add("Lab report", "Biology", due="2030-05-20", importance="high", steps=["Collect the data", "Draw the graph"],
             note='<div>Two pages.</div><div><a href="https://school.example/rubric">The rubric</a></div>')
    todo.add("Vocabulary", "Spanish", due="2030-05-20", recurrence={"pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["monday"]}})
    todo.add("Pay rent", due="2030-06-01", recurrence={"pattern": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 1}})
    todo.add("Call grandma")
    monkeypatch.setattr(base.http, "request", todo.request)
    email, password = f"todo-{uuid.uuid4().hex[:8]}@e2e.test", "Str0ng-Passw0rd!"
    student = make_user("America/New_York", email=email, password_hash=generate_password_hash(password), email_verified=True)
    code, stdout, stderr = run_node(node, os.path.join(E2E, "todo_import.e2e.js"), [live_server, email, password], env=playwright_node, timeout=120)
    passed, failed = checks_from(stdout)
    assert code == 0 and not failed, "\n".join(failed) + "\n" + stderr[-1500:]
    assert len(passed) >= 14, f"only {len(passed)} checks ran:\n{stdout[-1500:]}"
    assert sql.scalar("SELECT COUNT(*) FROM planner_tasks WHERE user_id = %s AND is_deleted = 0", student) == 6
