"""The planner on the landing page (backend/try_plan.py): it reads and plans like the app, says when something doesn't fit, stores nothing, and
goes with the visitor into an account, a new one or their own."""
import itertools
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from werkzeug.security import generate_password_hash

import db
import mcts_scheduler
import throttle
import try_plan

NEW_YORK = ZoneInfo("America/New_York")
MONDAY = datetime(2027, 1, 11, 16, 10, tzinfo=NEW_YORK)
PASSWORD = "Str0ng-Passw0rd!"
WEEK = {"homework": "Chem lab report thu 11:59pm 3h\nCalc problem set wed 8pm 90 min\nHistory essay sun 4h\nRead Gatsby fri 1h",
        "free_from": "15:00", "busy": "practice mon/wed/fri 3:30-5:30", "timezone": "America/New_York"}


@pytest.fixture(autouse=True)
def limits_start_fresh(sql):
    sql("DELETE FROM auth_throttle")
    try_plan._example.cache_clear()


@pytest.fixture
def ask(app):
    """``ask(browser, **what)``: POST /try-plan as the page does."""
    def send(browser=None, **what):
        browser = browser or app.test_client()
        page = browser.get("/").get_data(as_text=True)
        return browser.post("/try-plan", json={**WEEK, **what}, headers={"X-CSRF-Token": re.search(r'data-csrf="([^"]+)"', page)[1], "X-Requested-With": "XMLHttpRequest"})
    return send


def plan(now=MONDAY, **what):
    asked = try_plan.read({**WEEK, **what}, now)
    option, moved = try_plan.make(asked)
    return try_plan.show(asked, option, moved)


def study(shown):
    return [(day["date"], item) for day in shown["days"] for item in day["items"] if item["kind"] == "study"]


# --------------------------------------------------------------------------- the plan
def test_a_plan_does_what_the_page_says(app):
    with app.app_context():
        shown = plan()
    assert shown["good"] and shown["summary"] == "12 study blocks, 9 h 30 min in total. Every deadline is met."
    assert [(t["title"], t["due"], t["minutes"], t["guessed"]) for t in shown["tasks"]] == [
        ("Chem lab report", "Thu 11:59 PM", "3 h", False), ("Calc problem set", "Wed 8 PM", "1 h 30 min", False), ("History essay", "Sun", "4 h", False), ("Read Gatsby", "Fri", "1 h", False)]
    minutes = {}
    for day in shown["days"]:
        spans = sorted((i["from"], i["to"]) for i in day["items"])
        assert all(end <= begin for (_a, end), (begin, _b) in zip(spans, spans[1:])), day                  # nothing overlaps
        weekday = date.fromisoformat(day["date"]).weekday()
        assert day["school"] == (900 if weekday < 5 else None)
        for item in day["items"]:
            assert item["from"] >= (900 if weekday < 5 else 480) and item["to"] <= 22 * 60 or item["kind"] == "busy"
            if item["kind"] == "study":
                minutes[item["task"]] = minutes.get(item["task"], 0) + item["to"] - item["from"]
                assert item["why"].endswith("before it’s due") and not item["late"]
    assert minutes == {0: 180, 1: 90, 2: 240, 3: 60}
    assert [d["name"] for d in shown["days"] if any(i["title"] == "Practice" for i in d["items"])] == ["Mon", "Wed", "Fri"]


@pytest.mark.parametrize("weekday", range(7))
def test_a_day_off_stays_free_and_nothing_gets_lost(app, weekday):
    now = MONDAY + timedelta(days=weekday)
    due = lambda days: (now + timedelta(days=days)).strftime("%a")  # noqa: E731
    homework = f"Lab {due(4)} 3h\nMath {due(3)} 90 min\nEssay {due(6)} 4h"
    off = [(now + timedelta(days=n)).date().isoformat() for n in (2, 1)]
    with app.app_context():
        before, one, two = plan(now, homework=homework), plan(now, homework=homework, off=off[:1]), plan(now, homework=homework, off=off)
    for shown, free in ((before, []), (one, off[:1]), (two, off)):
        assert {day for day, _i in study(shown)} & set(free) == set() and [d["date"] for d in shown["days"] if d["off"]] == sorted(free)
        if shown["good"]:
            assert sum(i["to"] - i["from"] for _day, i in study(shown)) == 510
    moved = len({(day, i["task"], i["from"]) for day, i in study(one)} - {(day, i["task"], i["from"]) for day, i in study(before)})
    name = date.fromisoformat(off[0]).strftime("%A")
    if one["good"]:
        assert one["summary"].startswith(f"{name} is free. " + (f"{moved} study block" if moved else "Nothing had to move"))


@pytest.mark.parametrize("weekday", range(7))
def test_a_busy_server_gives_the_same_plan(app, monkeypatch, weekday):
    """What is on the page and what a day off is compared with are planned in two requests. If one of them is cut short, "4 study blocks moved" stands next to 9 that did."""
    now = MONDAY + timedelta(days=weekday)
    homework = "\n".join(f"{title} {(now + timedelta(days=days)).strftime('%a')} {time}" for title, days, time in (("Lab", 4, "3h"), ("Math", 3, "90 min"), ("Essay", 6, "4h")))
    plans = []
    for tick in (0, 0.005):                                 # seconds that pass between two looks at the clock
        monkeypatch.setattr(mcts_scheduler, "_time", SimpleNamespace(perf_counter=lambda ticks=itertools.count(), tick=tick: next(ticks) * tick))
        with app.app_context():
            plans.append(plan(now, homework=homework))
    assert plans[0] == plans[1]


def test_what_does_not_fit_is_said_and_not_hidden(app):
    with app.app_context():
        shown = plan(homework="Finals project tomorrow 20h\nEssay tomorrow 9h\nPoster wed 9h")
    assert not shown["good"] and re.match(r"Not everything fits: \d+ h( \d+ min)? of “Finals project” cannot be done before the deadline\. The same applies to 2 other tasks\.", shown["summary"])


@pytest.mark.parametrize("busy, expected", [
    ("class tue/thu 10am-11:30am", {("Class", "Tue 10:00-11:30"), ("Class", "Thu 10:00-11:30")}),
    ("practice mon wed fri 3:30-5:30", {("Practice", "Mon 15:30-17:30"), ("Practice", "Wed 15:30-17:30"), ("Practice", "Fri 15:30-17:30")}),
    ("practice mon, wed, and fri 4-6pm, church sun 9-11", {("Practice", "Mon 16:00-18:00"), ("Practice", "Wed 16:00-18:00"), ("Practice", "Fri 16:00-18:00"), ("Church", "Sun 09:00-11:00")}),
    ("work sat 10-4", {("Work", "Sat 10:00-16:00")}), ("night shift fri 13:00-15:00", {("Night shift", "Fri 13:00-15:00")}), ("work sat and sun 9 to 5", {("Work", "Sat 09:00-17:00"), ("Work", "Sun 09:00-17:00")}),
    ("job saturday 10am until 4pm", {("Job", "Sat 10:00-16:00")}), ("band wed-fri 7-9pm", {("Band", d + " 19:00-21:00") for d in ("Wed", "Thu", "Fri")}),
    ("dentist tomorrow 2pm to 3pm\ngym sun 11-12", {("Dentist", "Tue 14:00-15:00"), ("Gym", "Sun 11:00-12:00")}), ("", set()),
])
def test_busy_times_as_people_write_them(app, busy, expected):
    with app.app_context():
        asked = try_plan.read({**WEEK, "busy": busy}, MONDAY)
    assert {(title, f"{start:%a %H:%M}-{end:%H:%M}") for title, start, end in asked.busy} == expected and asked.problems == []


def test_what_it_cannot_read_is_said(app):
    with app.app_context():
        asked = try_plan.read({"homework": "essay\n\nfri 2h\n/rule no math\n" + "x 1h\n" * 9, "busy": "no mornings", "timezone": "Not/AZone", "off": ["never", 7, "2020-01-01"], "free_from": "25:00"}, MONDAY)
    assert len(asked.tasks) == try_plan.MAX_TASKS and asked.tasks[0]["guessed"] and asked.off == [] and asked.now.utcoffset() == timedelta(0) and asked.settings["day_hours"] == {}
    assert asked.problems == ["“fri 2h” needs a title, for example “Essay fri 2h”.", "“/rule no math” needs a title, for example “Essay fri 2h”.",
                              "This page plans the first 8. An account has room for all of them.", "“no mornings” needs a start and an end, for example “practice mon/wed 4pm-6pm”."]


@pytest.mark.parametrize("moment", ["2027-03-13T23:58", "2027-03-14T01:30", "2027-11-06T22:00", "2027-11-07T00:30", "2026-12-31T23:59", "2028-02-28T21:45"])
def test_awkward_moments(app, moment):
    now = datetime.fromisoformat(moment).replace(tzinfo=NEW_YORK)
    homework = "\n".join(f"Task {n} {(now + timedelta(days=n)).strftime('%a')} 2h" for n in range(1, 6))
    with app.app_context():
        shown = plan(now, homework=homework, off=[(now + timedelta(days=1)).date().isoformat()])
    assert len(shown["days"]) == 7 and shown["blocks"] >= 10 and shown["days"][0]["today"]


# --------------------------------------------------------------------------- over HTTP
def test_the_page_offers_an_example_that_can_be_planned(ask, anon):
    page = anon.get("/").get_data(as_text=True)
    assert re.findall(r'<th scope="row">([^<]+)</th><td>([^<]+)</td><td class="lp-start"><span>Not set</span></td>', page) == try_plan.example_rows() and len(try_plan.example_rows()) == 4
    assert all(f"{title} {due.split()[0]}" in try_plan.example() for title, due in try_plan.example_rows())        # the opening and the planner are about the same
    assert try_plan.example() in page and f'value="{try_plan.EXAMPLE["busy"]}"' in page and '<option value="15:00" selected>3:00 PM</option>' in page
    answer = ask(homework=try_plan.example(), **try_plan.EXAMPLE).get_json()
    assert answer["success"] and answer["good"] and len(answer["tasks"]) == 4 and answer["problems"] == []


@pytest.mark.parametrize("day", range(7))
@pytest.mark.parametrize("hour", [0, 5, 12, 23])
@pytest.mark.parametrize("place", ["America/Los_Angeles", "America/New_York", "UTC", "Asia/Tokyo", "Pacific/Kiritimati"])
def test_the_example_always_works_out(app, day, hour, place):
    """It is the first thing that people see, at every time of the week. In the evening in America it is tomorrow on the server: "Sun" was then today."""
    now = datetime(2027, 1, 11, hour, 50, tzinfo=timezone.utc) + timedelta(days=day)
    with app.app_context():
        shown = plan(now, homework=try_plan.example(now.date()), **try_plan.EXAMPLE, timezone=place)
    assert shown["good"] and shown["blocks"] == 13 and shown["problems"] == [] and all(t["due"].split()[0] not in ("today", "tomorrow") or place.startswith(("Asia", "Pacific")) for t in shown["tasks"])


def test_nothing_is_stored_or_logged(ask, sql, caplog):
    caplog.set_level("DEBUG")
    count = """SELECT (SELECT count(*) FROM planner_tasks) + (SELECT count(*) FROM events) + (SELECT count(*) FROM users)"""
    before = sql.scalar(count)
    assert ask(homework="Zebra essay fri 2h", busy="xylophone mon 4pm-5pm").status_code == 200 and ask(homework="Zebra essay fri 2h", keep=True).status_code == 200
    assert sql.scalar(count) == before and "ebra" not in caplog.text and "ylophone" not in caplog.text


def test_nothing_to_plan_and_strange_requests(ask):
    r = ask(homework="  \n ")
    assert (r.status_code, r.get_json()["error"]) == (400, "Enter at least one assignment.")
    assert ask(homework="fri 2h").get_json()["error"] == "“fri 2h” needs a title, for example “Essay fri 2h”."
    for what in ({"homework": None}, {"homework": ["a"]}, {"homework": "x\x00y 1h", "busy": {"a": 1}}, {"off": "today"}, {"off": [None] * 50}, {"timezone": 5}, {"homework": "A " * 5000, "busy": "," * 5000},
                 {"homework": "Essay fri 99999999h"}, {"homework": "Essay in 99999 days 2h"}, {"busy": "x mon 11pm-1am"}):
        assert ask(**what).status_code in (200, 400), what


def test_a_class_can_open_the_page_together_and_nobody_can_wear_it_out(ask, app, monkeypatch):
    monkeypatch.setattr(try_plan, "LIMITS", ((3, 60),))
    example = {"homework": try_plan.example(), **try_plan.EXAMPLE}
    assert [ask(**example).status_code for _ in range(8)] == [200] * 8                       # everybody's first plan
    answers = [ask(homework=f"Essay {n} fri 2h") for n in range(4)]
    assert [r.status_code for r in answers] == [200, 200, 200, 429] and answers[3].get_json()["error"].startswith("Many plans have been requested from here. Please try again in")
    monkeypatch.setattr(try_plan, "LIMITS", ((100, 60),))
    monkeypatch.setattr(throttle, "visitor", lambda: uuid.uuid4().hex)
    monkeypatch.setattr(try_plan, "ALL", (5, 60))
    assert [ask(homework=f"Essay {n} fri 2h").status_code for n in range(3)] == [200, 200, 429]    # from many places


def test_the_example_is_the_same_plan_with_and_without_the_shortcut(app):
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    now = now.replace(minute=now.minute // 5 * 5)
    with app.app_context():
        assert try_plan._example("America/New_York", now) == plan(now, homework=try_plan.example(now.date()), **try_plan.EXAMPLE)
        asked = {**try_plan.EXAMPLE, "homework": try_plan.example()}
        assert try_plan.answer_to_the_example({**asked, "timezone": "UTC"})["good"]
        for other in ({"keep": True}, {"off": ["2027-01-12"]}, {"busy": ""}, {"timezone": "No/Where"}, {"timezone": "posix/UTC"}):
            assert try_plan.answer_to_the_example({"timezone": "UTC", **asked, **other}) is None, other


# --------------------------------------------------------------------------- into an account
def sign_up(browser, address=None, path="/signup"):
    with browser.session_transaction() as s:
        token = s["csrf_token"]
    address = address or f"{uuid.uuid4().hex[:12]}@school.edu"
    r = browser.post(path, data={"email": address, "password": PASSWORD, "timezone": "America/New_York"}, headers={"X-CSRF-Token": token, "X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    return address


def at(row, key):
    return datetime.fromisoformat(str(row[key])).replace(tzinfo=timezone.utc).astimezone(NEW_YORK)


def test_the_plan_comes_along_into_a_new_account(app, ask, sql):
    browser, today = app.test_client(), datetime.now(NEW_YORK).date()
    what = {"homework": try_plan.example(today), "off": [(today + timedelta(days=1)).isoformat()]}
    shown = ask(browser, **what).get_json()
    kept = ask(browser, **what, keep=True)
    assert kept.get_json() == {"success": True, "redirect": "/signup"} and len(kept.headers["Set-Cookie"]) < 4000
    page = browser.get("/signup").get_data(as_text=True)
    assert f"Your plan will be added to your account: 4 tasks and {shown['blocks']} study blocks." in page
    address = sign_up(browser)
    uid = sql.scalar("SELECT id FROM users WHERE email = %s", address)

    tasks = sql("SELECT id, title, estimated_minutes, due_date, due_time, subject, priority FROM planner_tasks WHERE user_id = %s ORDER BY id", uid)
    assert [(t["title"], t["estimated_minutes"], t["subject"]) for t in tasks] == [("Calculus problem set", 120, "General"), ("Chemistry lab report", 180, "General"), ("Literature reading", 60, "General"), ("History essay draft", 240, "General")]
    assert str(tasks[0]["due_time"])[:5] == "20:00" and str(tasks[1]["due_date"]) == (today + timedelta(days=3)).isoformat()
    number = {t["id"]: n for n, t in enumerate(tasks)}
    blocks = {(at(r, "start_time").date().isoformat(), number[r["planner_task_id"]], at(r, "start_time").hour * 60 + at(r, "start_time").minute)
              for r in sql("SELECT planner_task_id, start_time FROM events WHERE user_id = %s AND planner_task_id IS NOT NULL", uid)}
    assert {(day, i["task"], i["from"]) for day, i in study(shown)} <= blocks and len(blocks) == shown["blocks"]        # the very plan they saw
    others = {r["title"] for r in sql("SELECT DISTINCT title FROM events WHERE user_id = %s AND planner_task_id IS NULL", uid)}
    assert others == {"Practice", "Keep free"}
    row = sql.one("SELECT onboarding_completed, preferences FROM users WHERE id = %s", uid)
    assert row["onboarding_completed"] is True and row["preferences"]["day_hours"] == {str(d): ["15:00", "22:00"] for d in range(5)}

    # The app agrees with it: no welcome steps in front, everything planned, and one press takes the plan back.
    assert "data-onboarding=\"done\"" in browser.get("/dashboard").get_data(as_text=True)
    history = browser.get("/api/intelligence/revisions").get_json()["revisions"]
    assert len(history) == 1 and "front page" in json.dumps(history[0], ensure_ascii=False)
    with browser.session_transaction() as s:
        assert "kept_plan" not in s


def test_somebody_with_an_account_only_gets_the_tasks(app, ask, make_user, sql):
    address = f"{uuid.uuid4().hex[:12]}@school.edu"
    uid = make_user(email=address, password_hash=generate_password_hash(PASSWORD), preferences=json.dumps({"day_hours": {"0": ["18:00", "20:00"]}}))
    browser = app.test_client()
    ask(browser, homework="Essay fri 2h", keep=True)
    sign_up(browser, address, "/login")
    assert [r["title"] for r in sql("SELECT title FROM planner_tasks WHERE user_id = %s", uid)] == ["Essay"] and sql("SELECT 1 FROM events WHERE user_id = %s", uid) == []
    assert sql.scalar("SELECT preferences FROM users WHERE id = %s", uid) == {"day_hours": {"0": ["18:00", "20:00"]}}


def test_the_next_person_at_a_shared_computer_does_not_get_it(app, ask, sql, monkeypatch):
    browser = app.test_client()
    ask(browser, homework="Essay fri 2h", keep=True)
    assert "Your plan will be added to your account: 1 task and" in browser.get("/signup").get_data(as_text=True) and "Your plan will be added to your account: 1 task." in browser.get("/login").get_data(as_text=True)
    monkeypatch.setattr(try_plan, "KEPT_MINUTES", 0)
    assert "will be added" not in browser.get("/signup").get_data(as_text=True) + browser.get("/login").get_data(as_text=True)
    uid = sql.scalar("SELECT id FROM users WHERE email = %s", sign_up(browser))
    assert sql("SELECT 1 FROM planner_tasks WHERE user_id = %s", uid) == []


def test_only_some_days_can_stay_free(app):
    with app.app_context():
        shown = plan(homework="Essay sun 1h", off=[(MONDAY + timedelta(days=n)).date().isoformat() for n in (4, 1, 2, 3)])
    assert [d["name"] for d in shown["days"] if d["off"]] == ["Tue", "Wed", "Fri"] and "This page keeps up to 3 days free." in shown["problems"][0]


def test_without_a_plan_nothing_changes(app, sql):
    browser = app.test_client()
    assert "will be added" not in browser.get("/signup").get_data(as_text=True)
    uid = sql.scalar("SELECT id FROM users WHERE email = %s", sign_up(browser))
    assert sql.one("SELECT onboarding_completed FROM users WHERE id = %s", uid)["onboarding_completed"] is False and sql("SELECT 1 FROM planner_tasks WHERE user_id = %s", uid) == []


def test_all_day_is_an_answer_that_comes_along(app, ask, sql):
    """Otherwise "Plan my week" would ask once more."""
    browser = app.test_client()
    ask(browser, homework="Essay fri 2h", free_from="", keep=True)
    assert sql.scalar("SELECT preferences -> 'day_hours' FROM users WHERE email = %s", sign_up(browser)) == {}
    assert 'id="askHours"' not in browser.get("/dashboard").get_data(as_text=True)


def test_a_plan_that_cannot_come_along_keeps_nobody_out(app, ask, sql, monkeypatch, caplog):
    browser = app.test_client()
    ask(browser, homework="Essay fri 2h", keep=True)
    monkeypatch.setattr(try_plan.rebalance, "write_changes", lambda *_a: 1 / 0)
    uid = sql.scalar("SELECT id FROM users WHERE email = %s", sign_up(browser))
    assert "Could not bring the plan" in caplog.text and sql("SELECT 1 FROM planner_tasks WHERE user_id = %s", uid) == [] and browser.get("/dashboard").status_code == 200


def test_a_plan_from_last_week_leaves_out_what_is_over(app, make_user, sql):
    """The cookie lasts as long as the browser is open."""
    uid = make_user(tz="America/New_York")
    now = datetime.now(timezone.utc) - timedelta(days=4)
    with app.app_context():
        asked = try_plan.read({**WEEK, "homework": "Essay in 6 days 9h"}, now)
        kept = json.loads(json.dumps(try_plan.pack(asked, try_plan.make(asked)[0])))
        conn = db.get_db()
        try_plan.bring_along(conn, uid, kept, new=True)
        conn.commit()
    assert sql.scalar("SELECT count(*) FROM planner_tasks WHERE user_id = %s", uid) == 1
    assert sql.scalar("SELECT count(*) FROM events WHERE user_id = %s AND end_time < %s", uid, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")) == 0


@pytest.mark.parametrize("busy", ["a mon-sun 8am-9am, b mon-sun 10am-11am, c mon-sun 12pm-1pm, d mon-sun 2pm-2:30pm"])
def test_the_biggest_plan_fits_into_a_cookie(app, ask, busy):
    browser = app.test_client()
    day = lambda n: (datetime.now(NEW_YORK) + timedelta(days=n)).strftime("%a")  # noqa: E731
    r = ask(browser, homework="\n".join(f"{chr(65 + n) * 40} {uuid.uuid4().hex[:12]} {day(n % 6 + 1)} 6h" for n in range(8)), busy=busy, keep=True)
    assert r.status_code == 200 and len(r.headers["Set-Cookie"]) < 4000, len(r.headers["Set-Cookie"])
    assert "Your plan will be added to your account: 8 tasks" in browser.get("/signup").get_data(as_text=True)
