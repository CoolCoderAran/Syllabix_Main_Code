"""Reminders in a real browser: allowing them, getting one, tapping it, and what the settings lock (tests/e2e/notifications.e2e.js)."""
import os
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from werkzeug.security import generate_password_hash

import reminder_clock
import web_push
from support.clock import noon_zone
from support.node import E2E, checks_from, run_node
from support.push import PushService

PASSWORD = "Str0ng-Passw0rd!"


@pytest.mark.slow
def test_a_reminder_reaches_every_device_that_wants_it(node, playwright_node, live_server, app, sql, seed, monkeypatch):
    service = PushService(web_push.public_key())
    monkeypatch.setenv("PUSH_SERVICES", service.url)
    sql("DELETE FROM auth_throttle")
    sql("UPDATE reminder_clock SET look_at = '2999-01-01'")
    zone, emails = noon_zone(), [f"bell-{uuid.uuid4().hex[:8]}@e2e.test" for _ in range(2)]
    students = [sql.insert("users", username=email.split("@")[0], email=email, timezone=zone, password_hash=generate_password_hash(PASSWORD),
                           email_verified=True, onboarding_completed=True) for email in emails]
    now = datetime.now(ZoneInfo(zone))
    day = [(now + timedelta(days=n)).date().isoformat() for n in range(6)]
    for student in students:
        for title, course, due in ("Essay outline", "History", 1), ("Lab report", "Biology", 1), ("Read chapter 7", "History", 2), ("Term paper", "English", 4):
            seed.task(student, title, subject=course, due_date=day[due], due_time="23:59")
        evening = [(now + timedelta(hours=h)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") for h in (3, 4)]
        seed.event(student, "Biology", *evening)

    def tick(at):
        sql("UPDATE reminder_clock SET look_at = '2000-01-01' WHERE user_id = ANY(%s)", students)
        return reminder_clock.tick(app, datetime.fromisoformat(at.replace("Z", "+00:00"))).sent

    def soon():
        begins, long_ago = datetime.now(timezone.utc) + timedelta(minutes=4), datetime.now(timezone.utc) - timedelta(days=1)
        return seed.event(students[1], "Study group", *((begins + timedelta(hours=h)).strftime("%Y-%m-%d %H:%M:%S") for h in (0, 1)),
                          created_at=long_ago, updated_at=long_ago)

    service.commands.update(tick=tick, soon=soon)
    try:
        code, stdout, stderr = run_node(node, os.path.join(E2E, "notifications.e2e.js"),
                                        [live_server, service.url, *emails, PASSWORD, now.replace(hour=12, minute=0, second=0, microsecond=0).isoformat()],
                                        env=playwright_node, timeout=190)
    finally:
        service.close()
    passed, failed = checks_from(stdout)
    assert code == 0 and not failed, "\n".join(failed) + "\n" + stderr[-1500:]
    assert not service.refused
    assert len(passed) >= 45, f"only {len(passed)} checks ran:\n{stdout[-1500:]}"
