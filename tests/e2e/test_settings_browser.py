"""The settings page in a real headless browser, and what its settings change on the other pages (tests/e2e/settings.e2e.js)."""
import os
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from werkzeug.security import generate_password_hash

from support.clock import noon_zone
from support.node import E2E, checks_from, run_node

PASSWORD = "Str0ng-Passw0rd!"


@pytest.mark.slow
def test_the_settings_are_easy_to_use_and_count_everywhere(node, playwright_node, live_server, sql):
    sql("DELETE FROM auth_throttle")
    zone, emails = noon_zone(), [f"set-{uuid.uuid4().hex[:8]}@e2e.test" for _ in range(2)]
    user, _on_a_phone = (sql.insert("users", username=email.split("@")[0], email=email, timezone=zone, password_hash=generate_password_hash(PASSWORD),
                                    email_verified=True, onboarding_completed=True) for email in emails)
    now = datetime.now(ZoneInfo(zone))
    for days in range(1, 4):                                    # something for the charts of Analytics
        ended = (now - timedelta(days=days)).astimezone(ZoneInfo("UTC"))
        sql.insert("focus_sessions", user_id=user, status="completed", duration_minutes=50, started_at=(ended - timedelta(minutes=50)).strftime("%Y-%m-%d %H:%M:%S"),
                   completed_at=ended.strftime("%Y-%m-%d %H:%M:%S"))
    code, stdout, stderr = run_node(node, os.path.join(E2E, "settings.e2e.js"), [live_server, *emails, PASSWORD], env=playwright_node, timeout=190)
    passed, failed = checks_from(stdout)
    assert code == 0 and not failed, "\n".join(failed) + "\n" + stderr[-1500:]
    assert len(passed) >= 78, f"only {len(passed)} checks ran:\n{stdout[-1500:]}"
