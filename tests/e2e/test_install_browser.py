"""Syllabix as an app in a real browser: the card that offers it on phones, installing it, and a page without a connection (tests/e2e/install.e2e.js)."""
import os
import uuid
from datetime import date, timedelta

import pytest
from werkzeug.security import generate_password_hash

from support.node import E2E, checks_from, run_node

PASSWORD = "Str0ng-Passw0rd!"


@pytest.mark.slow
def test_syllabix_is_an_app_on_every_phone(node, playwright_node, live_server, sql, seed):
    sql("DELETE FROM auth_throttle")
    email = f"app-{uuid.uuid4().hex[:8]}@e2e.test"
    student = sql.insert("users", username=email.split("@")[0], email=email, timezone="America/New_York", password_hash=generate_password_hash(PASSWORD),
                         email_verified=True, onboarding_completed=True)
    for title in "Essay outline", "Lab report", "Read chapter 7":
        seed.task(student, title, due_date=(date.today() + timedelta(days=3)).isoformat())
    code, stdout, stderr = run_node(node, os.path.join(E2E, "install.e2e.js"), [live_server, email, PASSWORD], env=playwright_node, timeout=170)
    passed, failed = checks_from(stdout)
    assert code == 0 and not failed, "\n".join(failed) + "\n" + stderr[-1500:]
    assert len(passed) >= 96, f"only {len(passed)} checks ran:\n{stdout[-1500:]}"
