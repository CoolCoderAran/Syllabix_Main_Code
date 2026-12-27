"""The bell, the devices and the switches over HTTP (backend/notifications.py). Everybody only ever sees and changes their own."""
import json
import re
import time
from datetime import datetime, timedelta, timezone

import pytest
from werkzeug.security import generate_password_hash

import app as application
import notifications
import reminders
import settings_store
import web_push
from auth import same_secret
from support.push import PushService

PASSWORD = "Str0ng-Passw0rd!"
PAGES = ("/dashboard", "/planner", "/calendar", "/ai", "/focus", "/analytics", "/settings", "/weekly-reset")
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"


@pytest.fixture
def service(monkeypatch):
    service = PushService(web_push.public_key())
    monkeypatch.setenv("PUSH_SERVICES", service.url)
    yield service
    service.close()


@pytest.fixture
def turn_on(service):
    """``turn_on(client)``: that browser shows notifications from now on. Returns it as the push service knows it."""
    def on(client, **more):
        browser = service.browser()
        answer = client.post("/api/notifications/devices", {**browser.subscription, **more}, headers={"User-Agent": CHROME})
        assert answer.status_code == 201, answer.json
        return browser
    return on


@pytest.fixture
def notice(sql):
    """``notice(user_id, "Essay is due")``: this student has been told that."""
    def make(user_id, title="Due tomorrow: Essay", minutes=60, **more):
        now = datetime.now(timezone.utc)
        return sql.insert("notifications", **{"user_id": user_id, "kind": "due_tomorrow", "key": f"k-{title}", "title": title, "body": "History", "discreet": "Something",
                                              "url": "/planner?task=7", "until": now + timedelta(minutes=minutes), **more})
    return make


def devices(client):
    return [(d["name"], d["here"]) for d in client.get("/api/notifications/devices").json["devices"]]


def bell_of(client, page="/dashboard"):
    html = client.raw.get(page).get_data(as_text=True)
    [found] = re.findall(r'data-bell="([^"]*)"', html)
    return json.loads(found.replace("&#34;", '"').replace("&quot;", '"'))


# --------------------------------------------------------------------------- the bell
@pytest.mark.parametrize("page", PAGES)
def test_the_bell_is_on_every_page(client, page):
    html = client.raw.get(page).get_data(as_text=True)
    assert html.count('id="bellBtn"') == 1 and html.count("notify.js") == 1
    assert html.index("toast.js") < html.index("notify.js")                                            # (which it needs)
    assert bell_of(client, page) == {"key": web_push.public_key(), "on": False, "student": client.user_id, "newest": 0, "unread": 0}


@pytest.mark.parametrize("page", ("/", "/login", "/signup", "/privacy", "/docs"))
def test_and_not_where_nobody_is_logged_in(anon, page):
    assert 'id="bellBtn"' not in anon.get(page).get_data(as_text=True)


def test_the_list(client, notice):
    first, second = notice(client.user_id, "Essay"), notice(client.user_id, "Quiz")
    notice(client.user_id, "Focus session complete", kind="timer_end")                                 # that is over with the sound
    over = notice(client.user_id, "Biology", minutes=-1)
    found = client.get("/api/notifications").json
    assert [(n["id"], n["title"], n["seen"]) for n in found["notices"]] == [(over, "Biology", True), (second, "Quiz", False), (first, "Essay", False)]
    assert found["unread"] == 2 == bell_of(client)["unread"] and set(found["notices"][0]) == {"id", "kind", "title", "body", "created_at", "seen"}
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", found["notices"][0]["created_at"])


def test_the_list_has_an_end(client, notice):
    for n in range(notifications.SHOWN + 3):
        notice(client.user_id, f"Essay {n}")
    found = client.get("/api/notifications").json["notices"]
    assert len(found) == notifications.SHOWN and found[0]["title"] == f"Essay {notifications.SHOWN + 2}"


def test_seen_up_to_one(client, notice, sql):
    first, second = notice(client.user_id, "Essay"), notice(client.user_id, "Quiz")
    assert client.post("/api/notifications/read", {"id": first}).json == {"success": True}
    assert [n["seen"] for n in client.get("/api/notifications").json["notices"]] == [False, True]
    seen_at = sql.scalar("SELECT read_at FROM notifications WHERE id = %s", first)
    client.post("/api/notifications/read", {"id": second})
    assert client.get("/api/notifications").json["unread"] == 0 and sql.scalar("SELECT read_at FROM notifications WHERE id = %s", first) == seen_at


@pytest.mark.parametrize("body", [{}, {"id": None}, {"id": "all"}, {"id": [1]}])
def test_seen_up_to_which(client, body):
    answer = client.post("/api/notifications/read", body)
    assert (answer.status_code, answer.json["code"]) == (400, "VALIDATION_ERROR")


def test_a_tap_goes_where_it_belongs(client, notice, sql):
    one = notice(client.user_id)
    answer = client.raw.get(f"/notifications/{one}")
    assert (answer.status_code, answer.headers["Location"]) == (302, "/planner?task=7")
    assert sql.scalar("SELECT read_at IS NOT NULL FROM notifications WHERE id = %s", one)
    assert client.raw.get("/notifications/999999999").headers["Location"] == "/dashboard"


def test_a_tap_when_logged_out(anon, notice, client):
    assert anon.get(f"/notifications/{notice(client.user_id)}").headers["Location"].endswith("/login")


def test_the_page_finds_what_is_new_by_itself(client, seed, sql):
    """No device, no mail: whoever has Syllabix open hears about it all the same."""
    now = datetime.now(timezone.utc)
    begins = now + timedelta(minutes=5)
    seed.event(client.user_id, "Biology", *((begins + timedelta(hours=h)).strftime("%Y-%m-%d %H:%M:%S") for h in (0, 1)), created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1))
    sql("UPDATE users SET preferences = '{\"quiet_hours\": false}' WHERE id = %s", client.user_id)
    for _ in range(2):
        found = client.get("/api/notifications").json
        assert [n["kind"] for n in found["notices"] if n["kind"] == "events"] == ["events"]
    assert sql.scalar("SELECT count(*) FROM notification_outbox o JOIN notifications n ON n.id = o.notification_id WHERE n.user_id = %s", client.user_id) == 0


def test_what_the_page_finds_goes_to_the_phone_as_well(client, seed, sql, turn_on):
    now = datetime.now(timezone.utc)
    turn_on(client.other_device())
    seed.event(client.user_id, "Biology", *((now + timedelta(minutes=m)).strftime("%Y-%m-%d %H:%M:%S") for m in (5, 60)), created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1))
    sql("UPDATE users SET preferences = '{\"quiet_hours\": false, \"notify_morning\": false}' WHERE id = %s", client.user_id)
    client.get("/api/notifications")
    assert sql.scalar("SELECT count(*) FROM notification_outbox o JOIN notifications n ON n.id = o.notification_id WHERE n.user_id = %s", client.user_id) == 1


def test_nobody_touches_the_notices_of_somebody_else(client, make_client, notice, sql):
    mine, other = notice(client.user_id), make_client()
    assert other.raw.get(f"/notifications/{mine}").headers["Location"] == "/dashboard"
    other.post("/api/notifications/read", {"id": mine})
    assert other.get("/api/notifications").json == {"notices": [], "unread": 0}
    assert sql.scalar("SELECT read_at FROM notifications WHERE id = %s", mine) is None


# --------------------------------------------------------------------------- devices
def test_turning_a_device_on(client, turn_on, sql):
    browser = turn_on(client)
    assert devices(client) == [("Chrome on Windows", True)] and bell_of(client)["on"] is True
    row = sql.one("SELECT * FROM push_devices WHERE user_id = %s", client.user_id)
    assert (row["endpoint"], row["p256dh"], row["auth"]) == (browser.endpoint, *browser.subscription["keys"].values()) and row["failing_since"] is None
    other = client.other_device()
    assert devices(other) == [("Chrome on Windows", False)] and bell_of(other)["on"] is False


def test_the_same_browser_twice_is_one_device(client, service, sql):
    browser = service.browser()
    ids = {client.post("/api/notifications/devices", browser.subscription).json["devices"][0]["id"] for _ in range(3)}
    assert len(ids) == 1 and len(devices(client)) == 1


def test_a_browser_with_a_new_address_is_still_one_device(client, turn_on):
    turn_on(client)
    turn_on(client)
    assert len(devices(client)) == 1


def test_a_browser_belongs_to_whoever_is_logged_in(client, make_client, service, sql):
    browser, other = service.browser(), make_client()
    client.post("/api/notifications/devices", browser.subscription)
    other.post("/api/notifications/devices", browser.subscription)
    assert devices(client) == [] and len(devices(other)) == 1


def test_no_more_than_ten(client, turn_on, sql):
    first = client.other_device()
    turn_on(first)
    sql("UPDATE push_devices SET created_at = now() - interval '9 days', last_ok_at = now() - interval '1 minute' WHERE user_id = %s", client.user_id)
    old = client.other_device()
    turn_on(old)
    sql("UPDATE push_devices SET created_at = now() - interval '8 days' WHERE user_id = %s AND last_ok_at IS NULL", client.user_id)
    for _ in range(notifications.MOST_DEVICES - 1):
        last = client.other_device()
        turn_on(last)
    assert len(devices(last)) == notifications.MOST_DEVICES
    assert bell_of(first)["on"] and bell_of(last)["on"] and not bell_of(old)["on"]                       # the quiet one went, not the one that was turned on first


@pytest.mark.parametrize("sent, message", [
    ({}, "doesn’t know where"), ({"endpoint": "https://evil.example/x"}, "doesn’t know where"), ({"endpoint": 5}, "doesn’t know where"),
    ({"endpoint": "https://fcm.googleapis.com/fcm/send/x"}, "keys can’t be read"), ({"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": ["a", "b"]}, "keys can’t be read"),
    ({"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "AAAA", "auth": 7}}, "keys can’t be read"),
])
def test_what_no_browser_would_send(client, sent, message, sql):
    answer = client.post("/api/notifications/devices", sent)
    assert (answer.status_code, answer.json["code"]) == (400, "NO_PUSH_SERVICE") and message in answer.json["error"] and devices(client) == []


def test_removing_one(client, turn_on):
    phone = client.other_device()
    turn_on(phone)
    turn_on(client)
    [ids] = [[d["id"] for d in client.get("/api/notifications/devices").json["devices"]]]
    left = client.post(f"/api/notifications/devices/{ids[0]}/remove", {}).json["devices"]
    assert [d["here"] for d in left] == [True] and bell_of(phone)["on"] is False
    client.post(f"/api/notifications/devices/{ids[1]}/remove", {})
    assert devices(client) == [] and bell_of(client)["on"] is False


def test_nobody_removes_the_device_of_somebody_else(client, make_client, turn_on, sql):
    turn_on(client)
    mine = sql.scalar("SELECT id FROM push_devices WHERE user_id = %s", client.user_id)
    assert make_client().post(f"/api/notifications/devices/{mine}/remove", {}).json == {"devices": []} and len(devices(client)) == 1


@pytest.mark.parametrize("agent, touch, name", [
    (CHROME, False, "Chrome on Windows"), (CHROME.replace("Safari/537.36", "Safari/537.36 Edg/143.0.0.0"), False, "Edge on Windows"), (CHROME + " OPR/120.0", False, "Opera on Windows"),
    ("Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36", True, "Chrome on Android phone"),
    ("Mozilla/5.0 (Linux; Android 15; SM-X910) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/28.0 Chrome/130.0.0.0 Safari/537.36", True, "Samsung Internet on Android tablet"),
    ("Mozilla/5.0 (Android 16; Mobile; rv:145.0) Gecko/145.0 Firefox/145.0", True, "Firefox on Android phone"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1", True, "Safari on iPhone"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148", True, "Syllabix app on iPhone"),        # from the Home Screen
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Safari/605.1.15", False, "Safari on Mac"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Safari/605.1.15", True, "Safari on iPad"),
    ("Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36", False, "Chrome on Chromebook"),
    ("Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0", False, "Firefox on Linux"), ("", False, "Browser"), ("curl/8.0", False, "Browser"),
])
def test_a_name_to_find_it_again(agent, touch, name):
    assert notifications.device_name(agent, touch) == name


# --------------------------------------------------------------------------- logging in and out
@pytest.fixture
def account(app, sql, make_user):
    """``account()`` -> (user id, a function that logs a browser in to it)."""
    user = make_user(password_hash=generate_password_hash(PASSWORD), email_verified=True)
    email = sql.scalar("SELECT email FROM users WHERE id = %s", user)
    sql("DELETE FROM auth_throttle")

    def log_in(browser):
        browser.get("/login")
        with browser.session_transaction() as session:
            token = session["csrf_token"]
        assert browser.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token}).status_code == 302
        with browser.session_transaction() as session:
            return {"X-CSRF-Token": session["csrf_token"], "X-Requested-With": "XMLHttpRequest"}
    return user, log_in


def test_logging_out_ends_it_on_this_device_only(app, account, service, sql):
    user, log_in = account
    shared, phone = app.test_client(), app.test_client()
    for browser in shared, phone:
        headers = log_in(browser)
        assert browser.post("/api/notifications/devices", json=service.browser().subscription, headers=headers).status_code == 201
        kept = headers if browser is shared else kept                                                    # noqa: F821
    assert shared.post("/logout", data={"csrf_token": kept["X-CSRF-Token"]}).status_code == 302
    assert sql.scalar("SELECT count(*) FROM push_devices WHERE user_id = %s", user) == 1
    with shared.session_transaction() as session:
        assert "device" not in session


def test_logging_in_over_somebody_else_ends_it_too(app, account, make_user, service, sql, monkeypatch):
    """Two tabs: "Continue with Google" has begun in one of them, then somebody else logs in in the other. When Google answers, the browser changes
    hands, and must not go on with the reminders of the one before."""
    user, log_in = account
    browser, other = app.test_client(), make_user(email_verified=True)
    assert browser.post("/api/notifications/devices", json=service.browser().subscription, headers=log_in(browser)).status_code == 201
    claims = {"email": sql.scalar("SELECT email FROM users WHERE id = %s", other), "email_verified": True, "sub": f"google-{other}"}
    monkeypatch.setattr(application, "_google_claims", lambda *_args: claims)
    for name in "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET":
        monkeypatch.setenv(name, "x")
    with browser.session_transaction() as session:
        session["google_signin"] = {"state": "abc", "verifier": "v", "nonce": "n", "tz": "UTC", "ts": time.time()}
    browser.get("/auth/google/callback?code=c&state=abc")
    with browser.session_transaction() as session:
        assert session["user_id"] == other and "device" not in session
    assert sql("SELECT * FROM push_devices WHERE user_id = %s", user) == []


def test_a_device_that_gets_nothing_any_more_is_offered_again(client, turn_on, sql):
    turn_on(client)
    sql("UPDATE push_devices SET session_version = session_version - 1 WHERE user_id = %s", client.user_id)
    assert bell_of(client)["on"] is False and devices(client) == []


def test_a_new_password_ends_it_on_all_others(app, account, service, sql):
    user, log_in = account
    here, there = app.test_client(), app.test_client()
    for browser in there, here:
        headers = log_in(browser)
        browser.post("/api/notifications/devices", json=service.browser().subscription, headers=headers)
    answer = here.post("/api/settings/password", json={"current_password": PASSWORD, "new_password": PASSWORD + "2", "confirm_password": PASSWORD + "2"}, headers=headers)
    assert answer.status_code == 200, answer.json
    assert [d["here"] for d in here.get("/api/notifications/devices", headers=headers).json["devices"]] == [True]
    good = sql("SELECT d.id FROM push_devices d JOIN users u ON u.id = d.user_id AND u.session_version = d.session_version WHERE u.id = %s", user)
    assert len(good) == 1                                                                                # (the clock sends to no other)


def test_logging_out_everywhere_else(client, turn_on, sql):
    other = client.other_device()
    turn_on(other)
    turn_on(client)
    assert client.post("/api/settings/sessions/revoke", {}).status_code == 200
    assert devices(client) == [("Chrome on Windows", True)]


# --------------------------------------------------------------------------- a try, and a new address
def test_a_try(client, turn_on, sql):
    sql("DELETE FROM auth_throttle")
    assert client.post("/api/notifications/devices/test", {}).json["code"] == "NO_DEVICE"
    browser = turn_on(client)
    assert client.post("/api/notifications/devices/test", {}).json == {"success": True}
    [message] = browser.messages
    assert (message["title"], message["body"], message["silent"], message["unread"]) == ("It works", "This is how Syllabix reminds you.", False, 0)
    assert message["url"] == message["page"] == message["navigate"] == "/settings#notifications"          # (nobody has said where this server is)
    codes = [client.post("/api/notifications/devices/test", {}).status_code for _ in range(notifications.TESTS[0])]
    assert codes == [200] * (notifications.TESTS[0] - 1) + [429]


@pytest.mark.parametrize("status, code, left", [(410, "GONE", 0), (403, "NOT_SENT", 1), (503, "NOT_SENT", 1)])
def test_a_try_that_fails_says_so(client, turn_on, service, sql, status, code, left):
    sql("DELETE FROM auth_throttle")
    browser = turn_on(client)
    service.answer(browser, status)
    answer = client.post("/api/notifications/devices/test", {})
    assert answer.json["code"] == code and answer.status_code in (409, 502) and len(devices(client)) == left


def test_a_browser_renews_its_address_without_anybody_logged_in(anon, client, turn_on, service, sql):
    sql("DELETE FROM auth_throttle")
    before, after = turn_on(client), service.browser()
    sent = {**after.subscription, "old": before.endpoint, "secret": before.subscription["keys"]["auth"]}
    assert anon.post("/api/notifications/devices/renew", json=sent).json == {"success": True}
    assert sql.one("SELECT endpoint, p256dh FROM push_devices WHERE user_id = %s", client.user_id) == {"endpoint": after.endpoint, "p256dh": after.subscription["keys"]["p256dh"]}
    assert bell_of(client)["on"] is True
    assert anon.post("/api/notifications/devices/renew", json=sent).status_code == 404                      # the old one is history


def test_only_the_browser_itself_can(anon, client, turn_on, service, sql):
    sql("DELETE FROM auth_throttle")
    before, thief = turn_on(client), service.browser()
    for wrong in {"secret": "guessed"}, {"secret": None}, {"old": "https://fcm.googleapis.com/fcm/send/x"}, {"old": None}, {"endpoint": "https://evil.example/x"}:
        sent = {**thief.subscription, "old": before.endpoint, "secret": before.subscription["keys"]["auth"], **wrong}
        answer = anon.post("/api/notifications/devices/renew", json=sent)
        assert (answer.status_code, answer.json["code"]) == (404, "NO_DEVICE"), wrong
    assert sql.scalar("SELECT endpoint FROM push_devices WHERE user_id = %s", client.user_id) == before.endpoint
    for _ in range(notifications.RENEWALS[0]):
        last = anon.post("/api/notifications/devices/renew", json={})
    assert last.status_code == 429 and same_secret(last.json["code"], "RATE_LIMITED")


def test_a_new_address_that_is_known_already(client, make_client, turn_on, service, sql, anon):
    sql("DELETE FROM auth_throttle")
    before, after = turn_on(client), turn_on(make_client())
    sent = {**after.subscription, "old": before.endpoint, "secret": before.subscription["keys"]["auth"]}
    assert anon.post("/api/notifications/devices/renew", json=sent).status_code == 200
    assert sql("SELECT user_id FROM push_devices WHERE endpoint = %s", after.endpoint) == [{"user_id": client.user_id}]


# --------------------------------------------------------------------------- switches
def test_turning_a_name_off_and_on(client):
    assert client.post("/api/notifications/mute", {"name": " Chess \n club ", "muted": True}).json == {"success": True, "muted": ["Chess club"]}
    assert client.post("/api/notifications/mute", {"name": "Biology", "muted": True}).json["muted"] == ["Biology", "Chess club"]
    assert client.post("/api/notifications/mute", {"name": "BIOLOGY", "muted": True}).json["muted"] == ["BIOLOGY", "Chess club"]
    assert client.post("/api/notifications/mute", {"name": "chess club", "muted": False}).json["muted"] == ["BIOLOGY"]
    assert client.post("/api/notifications/mute", {"name": "nothing", "muted": False}).json["muted"] == ["BIOLOGY"]
    assert client.get("/api/settings").json["settings"]["notify_muted"] == ["BIOLOGY"]


@pytest.mark.parametrize("body, status", [({}, 400), ({"name": "  "}, 400), ({"name": "x" * 256, "muted": True}, 400)])
def test_a_name_that_is_none(client, body, status):
    answer = client.post("/api/notifications/mute", body)
    assert (answer.status_code, answer.json["code"]) == (status, "VALIDATION_ERROR")


def test_two_tabs_turn_something_off_at_the_same_time(client, at_once):
    at_once(*[lambda name=name: client.other_device().post("/api/notifications/mute", {"name": name, "muted": True}) for name in "ABCDEF"])
    assert client.get("/api/settings").json["settings"]["notify_muted"] == list("ABCDEF")


def test_no_more_than_a_hundred_names(client):
    names = [f"Event {n:03}" for n in range(100)]
    assert client.post("/api/settings", {"changes": {"notify_muted": names}}).status_code == 200
    answer = client.post("/api/notifications/mute", {"name": "One more", "muted": True})
    assert answer.status_code == 400 and answer.json["error"] == "That’s more than 100 names."


def test_a_task_without_reminders(client, seed, sql):
    task = seed.task(client.user_id, "Essay", due_date="2027-05-05")
    step, own = seed.task(client.user_id, "Outline", parent_id=task), seed.task(client.user_id, "Draft", parent_id=task, remind=False)
    remind = lambda: {r["title"]: r["remind"] for r in sql("SELECT title, remind FROM planner_tasks WHERE user_id = %s", client.user_id)}            # noqa: E731
    answer = client.post(f"/planner/update/{task}", {"remind": False}).json
    assert answer["task"]["remind"] is False and remind() == {"Essay": False, "Outline": False, "Draft": False} and step != own
    client.post("/planner/undo", answer["undo"])
    assert remind() == {"Essay": True, "Outline": True, "Draft": False}                                  # exactly as it was
    client.post(f"/planner/update/{task}", {"title": "Term paper"})
    assert remind()["Term paper"] is True


def test_a_new_step_and_the_next_turn_are_as_quiet_as_their_task(client, seed, sql):
    task = seed.task(client.user_id, "Vocabulary", due_date="2027-05-03", recurrence="weekly:mon", remind=False)
    client.post("/planner/subtask/add", {"parent_id": task, "title": "Unit 1"})
    client.post(f"/planner/toggle/{task}", {"completed": True})
    assert [r["remind"] for r in sql("SELECT remind FROM planner_tasks WHERE user_id = %s", client.user_id)] == [False] * 4


def test_the_planner_and_the_calendar_know_who_is_quiet(client, seed):
    task = seed.task(client.user_id, "Essay", subject="History", due_date="2027-05-05", due_time="15:00", remind=False)
    seed.event(client.user_id, "Essay", "2027-05-04 15:00:00", "2027-05-04 16:00:00", source="syllabix", planner_task_id=task)
    seed.event(client.user_id, "Meeting", "2027-05-04 17:00:00", "2027-05-04 18:00:00", planner_task_id=task)
    seed.event(client.user_id, "Lab", "2027-05-04 19:00:00", "2027-05-04 20:00:00", category="Biology")
    assert client.get("/planner/view").json["tasks"][0]["remind"] is False
    feed = client.get("/api/calendar/feed?start=2027-05-01&end=2027-05-10").json["feed"]
    assert {(e["title"], e["entity_type"]): e["remind"] for e in feed} == {
        ("Essay", "event"): False, ("Meeting", "event"): None, ("Lab", "event"): None, ("Essay", "task"): False}
    # The course that would silence it if the student turned it off: of a study block that of its task, and "General" is none.
    assert {e["title"]: e["course"] for e in feed if e["entity_type"] == "event"} == {"Essay": "History", "Meeting": None, "Lab": "Biology"}


def test_the_break_of_the_focus_timer(client, sql):
    ends = lambda: sql.scalar("SELECT break_ends_at FROM reminder_clock WHERE user_id = %s", client.user_id)      # noqa: E731
    assert client.post("/api/notifications/break", {"seconds": 300}).json == {"success": True}
    assert abs((ends() - datetime.now(timezone.utc)).total_seconds() - 300) < 5
    assert client.post("/api/notifications/break", {"seconds": None}).status_code == 200 and ends() is None


@pytest.mark.parametrize("seconds", [0, -5, "soon", 3 * 3600 + 1, [5], True and "1e3"])
def test_a_break_has_a_length(client, seconds):
    assert client.post("/api/notifications/break", {"seconds": seconds}).status_code == 400


# --------------------------------------------------------------------------- settings
def test_the_settings_know_the_courses(client, seed):
    for title, course, more in (("Essay", "History", {}), ("Lab", "Biology", {}), ("Quiz", "biology", {}), ("Old", "Latin", {"completed": 1}), ("None", "", {})):
        seed.task(client.user_id, title, subject=course, **more)
    client.post("/api/notifications/mute", {"name": "Chess club", "muted": True})
    page = client.raw.get("/settings").get_data(as_text=True)
    [box] = re.findall(r'<div class="checks" id="f-notify_muted".*?</div>', page, re.S)
    assert [name.casefold() for name in re.findall(r'value="([^"]*)"', box)] == ["biology", "chess club", "history"]
    assert 'id="noCourses" hidden' in page


@pytest.mark.parametrize("value, stored, error", [
    ([" Lab ", "biology", "Biology", ""], ["biology", "Lab"], None), ([], [], None), ("Biology", None, "Send a list of names."), ([1], None, "Send a list of names."),
    (["x" * 256], None, "Keep this under 255 characters."), (["a\x00b"], ["ab"], None),
])
def test_a_list_of_names(value, stored, error):
    assert settings_store._coerce("notify_muted", value) == (stored, error)


@pytest.mark.parametrize("changes, error", [
    ({"quiet_start": "22:00", "quiet_end": "22:00"}, {"quiet_end": "That would be the whole day."}), ({"quiet_end": "22:00"}, {"quiet_end": "That would be the whole day."}),
    ({"quiet_start": "23:30"}, None), ({"quiet_start": "13:00", "quiet_end": "15:00"}, None), ({"quiet_start": "25:00", "quiet_end": "22:00"}, {"quiet_start": "Enter a time like 09:30."}),
    ({"due_tomorrow_at": ""}, {"due_tomorrow_at": "Enter a time like 09:30."}), ({"due_soon_minutes": "7"}, {"due_soon_minutes": "Pick one of the available options."}),
])
def test_what_can_be_set(client, changes, error):
    answer = client.post("/api/settings", {"changes": changes})
    assert (answer.json.get("fields") == error and answer.status_code == 400) if error else answer.status_code == 200


def test_pages_only_know_what_they_need(client):
    page = client.raw.get("/dashboard").get_data(as_text=True)
    known = json.loads(re.findall(r'id="app-prefs">(.*?)</script>', page, re.S)[0])
    assert {key for key in known if key.startswith("notify")} == {"notify", "notify_due_tomorrow", "notify_due_soon", "notify_blocks", "notify_events", "notify_connected",
                                                                 "notify_timer_end", "notify_sound", "notify_muted"}


def test_the_download_has_them(client, turn_on, notice):
    turn_on(client)
    notice(client.user_id, "=Essay")
    export = client.get("/settings/export?format=json").json
    assert [n["title"] for n in export["notifications"]] == ["=Essay"] and [d["name"] for d in export["devices"]] == ["Chrome on Windows"]
    assert "p256dh" not in json.dumps(export) and "/push/" not in json.dumps(export)
    sheet = client.get("/settings/export?format=csv").get_data(as_text=True)
    assert "NOTIFICATIONS (UTC)" in sheet and "'=Essay" in sheet and "DEVICES WITH NOTIFICATIONS (UTC)" in sheet


def test_an_account_that_is_deleted_takes_everything_with_it(make_client, turn_on, notice, sql):
    client = make_client(password_set=False)
    turn_on(client)
    notice(client.user_id)
    sql.insert("reminder_clock", returning="user_id", user_id=client.user_id)
    assert client.post("/api/settings/delete-account", {"confirmation": "DELETE"}).status_code == 200
    for table in "push_devices", "notifications", "reminder_clock":
        assert sql(f"SELECT 1 FROM {table} WHERE user_id = %s", client.user_id) == []


# --------------------------------------------------------------------------- the demo, mail links, the service worker
def test_a_guest_sees_the_bell_but_no_device(start_demo, service, sql):
    guest = start_demo()
    assert bell_of(guest, "/planner")["key"] == ""
    answer = guest.post("/api/notifications/devices", service.browser().subscription)
    assert (answer.status_code, answer.json["code"]) == (403, "NOT_IN_DEMO")
    assert guest.get("/api/notifications").status_code == 200
    assert sql("SELECT 1 FROM reminder_clock WHERE user_id = %s", guest.user_id) == []                    # nothing for the clock to do


def test_the_sample_semester_reminds_a_guest_but_nobody_else(app, start_demo, sql, make_user):
    import db
    import sample_seeder
    guest, student = start_demo().user_id, make_user("America/New_York")
    with app.app_context():
        sample_seeder.seed_sample_week(student, "balanced", conn=db.get_db(), semester=True)
        tomorrow = datetime.now(timezone.utc) + timedelta(hours=20)
        users, found = notifications._rows(db.get_db(), [guest, student], tomorrow)
        about = {u["id"]: notifications._student(db.get_db(), u, found, tomorrow)[0] for u in users}
    assert about[guest].tasks and about[guest].events and not (about[student].tasks or about[student].events or about[student].blocks)


@pytest.mark.parametrize("token", ["x", "x.y.z", "é"])
def test_a_link_that_was_changed(anon, token):
    for method in anon.get, anon.post:
        page = method(f"/reminders/stop/{token}")
        assert page.status_code == 400 and "This link isn’t valid" in page.get_data(as_text=True)


def test_a_link_for_one_thing_does_nothing_else(app, anon, client, sql):
    import email_service
    with app.app_context():
        wrong = email_service._serializer(email_service.UNSUBSCRIBE_SALT).dumps(client.user_id)
    assert anon.post(f"/reminders/stop/{wrong}").status_code == 400


def test_the_service_worker_looks_after_every_page_and_is_never_old(anon):
    answer = anon.get("/service-worker.js")
    assert answer.status_code == 200 and answer.mimetype == "text/javascript" and answer.headers["Cache-Control"] == "no-cache"
    assert "addEventListener(\"push\"" in answer.get_data(as_text=True) and "fetch\", event" not in answer.get_data(as_text=True)      # no page goes through it


def test_the_app_can_be_put_on_a_home_screen(anon):
    """What an iPhone needs before it lets Syllabix show notifications."""
    app = json.loads(anon.get("/static/site.webmanifest").get_data(as_text=True))
    assert app["display"] == "standalone" and app["name"] == "Syllabix" and app["start_url"] == app["id"] == "/login"
    assert {icon["sizes"] for icon in app["icons"]} == {"192x192", "512x512"}
    for name in "icon-192.png", "badge-96.png":
        assert anon.get(f"/static/{name}").mimetype == "image/png"


def test_kinds_and_words_are_the_same_in_the_page_and_on_the_server():
    """static/notify.js has an icon for every kind that the bell shows, and static/study.js says at the end of a session what the server says."""
    import os
    static = os.path.join(os.path.dirname(notifications.__file__), "..", "static")
    with open(os.path.join(static, "notify.js"), encoding="utf-8") as file:
        [icons] = re.findall(r"const ICONS = \{(.*?)\}", file.read())
    assert set(re.findall(r"(\w+):", icons)) == set(reminders.KINDS) - {"timer_end"}
    with open(os.path.join(static, "study.js"), encoding="utf-8") as file:
        page = re.findall(r'SPNotify\.show\("([^"]*)", "([^"]*)", ', file.read())
    now = datetime(2027, 1, 4, 12, tzinfo=timezone.utc)
    settings = settings_store.defaults()
    server = [reminders.plan(reminders.Student(timezone.utc, settings, **{what: value}), now)[0] for what, value in
              (("session", reminders.Session(1, now)), ("break_ends_at", now))]
    assert page == [(notice.title, notice.body) for notice in server]
