"""What each setting changes, asked where a student would notice it: after the login, on the dashboard, in plans, in reviews and in what
Syllabix AI is told. (What the scripts of the pages do with theirs is in tests/e2e/settings.e2e.js, study hours in test_pages_agree.)"""
import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest

import ai
import db
import settings_store
import telemetry_engine
import weekly_reset
from support.fakes import completion


def save(client, **changes):
    answer = client.post("/api/settings", json={"changes": changes})
    assert answer.status_code == 200, answer.get_json()
    return answer.get_json()["settings"]


def page(client, url):
    answer = client.get(url, xhr=False)
    assert answer.status_code == 200
    return answer.get_data(as_text=True)


# --------------------------------------------------------------------------- general
@pytest.mark.parametrize("start", settings_store.SETTINGS["start_page"]["choices"])
def test_the_page_after_logging_in(client, start):
    save(client, start_page=start)
    for way in ("/", "/login", "/signup"):
        answer = client.get(way, xhr=False)
        assert (answer.status_code, answer.headers["Location"]) == (302, f"/{start}"), way
    assert client.get(f"/{start}", xhr=False).status_code == 200


def test_the_app_on_a_home_screen_opens_the_same_page(client, anon):
    start = json.loads(client.get("/static/site.webmanifest").get_data(as_text=True))["start_url"]
    save(client, start_page="calendar")
    assert client.get(start, xhr=False).headers["Location"] == "/calendar"
    assert anon.get(start).status_code == 200                                               # and nobody who isn't logged in ends nowhere


def test_the_shortcuts_can_be_switched_off(client):
    assert 'data-keyboard-shortcuts="true"' in page(client, "/planner") and "Turn them on" not in page(client, "/planner")
    save(client, keyboard_shortcuts=False)
    html = page(client, "/planner")
    assert 'data-keyboard-shortcuts="false"' in html and 'href="/settings#keyboard_shortcuts">Turn them on</a>' in html
    assert "(? for shortcuts)" not in html and "Press <kbd>?</kbd> on any page" not in page(client, "/docs")


@pytest.mark.parametrize("key, value, attribute", [("theme", "auto", "data-theme"), ("night_theme", "glass", "data-night-theme"), ("accent", "pink", "data-accent"),
                                                   ("typeface", "readable", "data-typeface"), ("interface_size", "xlarge", "data-interface-size"),
                                                   ("high_contrast", True, "data-high-contrast"), ("reduce_motion", True, "data-reduce-motion")])
def test_the_look_is_in_every_page_from_the_start(client, key, value, attribute):
    save(client, **{key: value})
    for url in ("/dashboard", "/planner", "/calendar", "/ai", "/focus", "/analytics", "/settings", "/docs", "/weekly-reset"):
        assert f'{attribute}="{json.dumps(value) if value is True else value}"' in re.search(r"<html[^>]*>", page(client, url)).group(0), url


# --------------------------------------------------------------------------- dashboard
METRICS = ("pending", "focus_today", "streak", "events_today", "completed")                 # from left to right
PANEL = {"energy": 'id="energy"', "pressure": 'id="pressure"', "pacing": 'data-slot="pacing"', "velocity": 'data-slot="focus-velocity"', "next_up": 'id="nextUp"'}


def hidden_parts(html):
    """The parts of the dashboard that are there but not shown."""
    metrics = re.findall(r'<div class="metric"( hidden)?>', html)
    assert len(metrics) == len(METRICS)
    return {part for part, hidden in zip(METRICS, metrics) if hidden} | \
           {part for part, mark in PANEL.items() if re.search(rf"<section [^>]*{mark}[^>]* hidden>", html)}


@pytest.mark.parametrize("part", (*METRICS, *PANEL))
def test_a_part_of_the_dashboard_can_be_hidden(client, part):
    assert hidden_parts(page(client, "/dashboard")) == set()
    save(client, **{f"dashboard_show_{part}": False})
    assert hidden_parts(page(client, "/dashboard")) == {part}
    assert bool(re.search(r'id="energyNudge"[^>]* hidden>', page(client, "/dashboard"))) == (part == "energy")      # the way there as well


def test_the_suggestion_of_syllabix_ai_can_be_hidden(client):
    assert 'id="suggestion"' in page(client, "/dashboard")
    save(client, dashboard_show_ai_tip=False)
    assert 'id="suggestion"' not in page(client, "/dashboard")


def test_the_events_can_be_hidden(client, seed):
    now = datetime.now(timezone.utc).replace(hour=10, minute=0, second=0, microsecond=0)
    seed.event(client.user_id, "Violin lesson", now.strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"))
    assert "Violin lesson" in page(client, "/dashboard")
    save(client, dashboard_show_events=False)
    html = page(client, "/dashboard")
    assert "Violin lesson" not in html and 'href="/settings#dashboard">Settings → Dashboard</a>' in html


def test_the_weekly_reset_can_be_hidden(client, monkeypatch):
    monkeypatch.setattr(weekly_reset, "card", lambda *_args: {"headline": "Last week: a quiet one", "left": 2})
    assert 'id="resetCard"' in page(client, "/dashboard")
    save(client, dashboard_show_reset=False)
    assert 'id="resetCard"' not in page(client, "/dashboard")


# --------------------------------------------------------------------------- planner
def test_after_how_many_days_a_late_task_steps_aside(client, seed):
    """On the dashboard and in the Planner, by the same rule."""
    def waiting():                                                                          # noqa: E306
        view = client.get("/planner/view").get_json()
        listed = [task["title"] for task in view["tasks"] if task["id"] in view["waiting"]]
        behind_one_line = re.search(r'<div class="waiting">(.*?)</details>', page(client, "/dashboard"), re.S)
        assert sorted(set(re.findall(r"\d days late", behind_one_line.group(1) if behind_one_line else ""))) == sorted(listed)
        return sorted(listed)
    today = datetime.now(timezone.utc).date()
    for days in (2, 5):
        seed.task(client.user_id, f"{days} days late", due_date=(today - timedelta(days=days)).isoformat())
    assert waiting() == ["5 days late"]
    save(client, late_days=2)
    assert waiting() == ["2 days late", "5 days late"]
    save(client, late_days=6)
    assert waiting() == []


def test_a_new_task_starts_with_the_defaults(client):
    save(client, default_priority=1, default_task_minutes=45, default_due_time="18:00", default_subject="Homework")
    task = client.post("/planner/add", json={"title": "Read chapter 4", "due_date": (date.today() + timedelta(days=3)).isoformat()}).get_json()["task"]
    assert (task["priority"], task["estimated_minutes"], task["due_time"], task["subject"]) == (1, 45, "18:00", "Homework")


# --------------------------------------------------------------------------- scheduling
@pytest.fixture
def slow(client, sql, seed):
    """Somebody whose calculus takes them twice as long as they think, who studies about an hour a day, best at seven in the evening."""
    now = datetime.now(timezone.utc)
    for days in range(1, 11):
        ended = (now - timedelta(days=days)).replace(hour=20, minute=0, second=0, microsecond=0)
        done = seed.task(client.user_id, f"Problem set {days}", subject="Calculus", estimated_minutes=30, completed=1, completed_at=ended)
        seed.focus_session(client.user_id, task_id=done, est_minutes=30, planned_minutes=60, duration_minutes=60,
                           started_at=(ended - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"), completed_at=ended.strftime("%Y-%m-%d %H:%M:%S"))
    client.task = seed.task(client.user_id, "Problem set 11", subject="Calculus", estimated_minutes=60, due_date=(now + timedelta(days=6)).date().isoformat())
    return client


def test_plans_learn_from_focus_sessions_only_if_they_may(slow, app):
    def learned():                                                                          # noqa: E306
        with app.app_context():
            profile = telemetry_engine.get_profile(db.get_db(), slow.user_id)
            db.get_db().commit()
        details = slow.get(f"/planner/task/{slow.task}/details").get_json()["calibration"]
        plan = slow.post("/api/intelligence/rebalance", json={"time_budget_ms": 250}).get_json()
        insights = slow.get("/api/analytics/summary?range=30d").get_json()["calibration"]["insights"]
        return {"longer": details["minutes"] > 80, "planned": sum(b["minutes"] for b in plan["options"][0]["blocks"] if b["task_id"] == slow.task) > 80,
                "hours": profile.relative_energy() is not None, "pace": profile.sustainable_daily_minutes is not None and "usual" in plan["pace"], "says so": bool(insights)}
    assert learned() == dict.fromkeys(("longer", "planned", "hours", "pace", "says so"), True)
    save(slow, learn_from_sessions=False)
    assert learned() == dict.fromkeys(("longer", "planned", "hours", "pace", "says so"), False)
    calibration = slow.get(f"/planner/task/{slow.task}/details").get_json()["calibration"]
    assert (calibration["minutes"], calibration["text"]) == (60, "Plans use your own estimate, as you’ve set it.")
    save(slow, learn_from_sessions=True)
    assert learned()["longer"]                                                              # nothing was forgotten meanwhile


def test_how_much_to_remember_decides_when_a_review_is_due(client, seed, sql):
    """A new target moves what is being learned already as well, and never what waits for its first review."""
    def days_to_go(task):                                                                   # noqa: E306
        row = sql.one("SELECT next_review_at - last_reviewed_at AS gap, desired_retention FROM fsrs_states WHERE task_id = %s", task)
        return row["gap"] and row["gap"].total_seconds() / 86400, row["desired_retention"]
    old, fresh, later, rated = (seed.task(client.user_id, title, subject="Biology") for title in ("Cells", "Genes", "Enzymes", "Tissue"))
    for task in (old, fresh):
        client.post("/api/fsrs/units", json={"task_id": task, "enabled": True})
    client.post("/api/fsrs/review", json={"task_id": old, "rating": "good"})
    usual, share = days_to_go(old)
    waits = sql.scalar("SELECT next_review_at FROM fsrs_states WHERE task_id = %s", fresh)
    assert share == pytest.approx(0.9) and usual > 1
    save(client, review_target=95)
    more, share = days_to_go(old)
    assert share == pytest.approx(0.95) and more == pytest.approx(usual * 0.46, rel=0.02)   # “about twice as often” on the page
    assert sql.scalar("SELECT next_review_at FROM fsrs_states WHERE task_id = %s", fresh) == waits
    client.post("/api/fsrs/units", json={"task_id": later, "enabled": True})
    assert days_to_go(later) == (None, pytest.approx(0.95))                                  # and new ones start with it,
    client.post("/api/fsrs/review", json={"task_id": rated, "rating": "good"})
    assert days_to_go(rated) == (pytest.approx(more, rel=0.02), pytest.approx(0.95))         # also one that begins with a rating
    save(client, review_target=90)
    assert days_to_go(old)[0] == pytest.approx(usual)


def test_a_new_target_leaves_the_reviews_of_others_alone(client, make_client, seed, sql):
    other = make_client()
    task = seed.task(other.user_id, "Cells")
    other.post("/api/fsrs/review", json={"task_id": task, "rating": "good"})
    before = sql.one("SELECT next_review_at, desired_retention FROM fsrs_states WHERE task_id = %s", task)
    save(client, review_target=97)
    assert sql.one("SELECT next_review_at, desired_retention FROM fsrs_states WHERE task_id = %s", task) == before


# --------------------------------------------------------------------------- Syllabix AI
def told(client, use_ai, query="Plan my week"):
    """What Syllabix AI is told with a message."""
    fake = use_ai(completion(parsed=ai.TerraReply(message="Sure.", suggested_actions=["Go on"], proposed_tasks=None, proposed_schedule=[])))
    assert client.post("/api/ai/chat", json={"query": query}).status_code == 200
    return fake.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize("changes, words", [
    ({"ai_tone": "strict"}, ai.TONE_INSTRUCTIONS["strict"]), ({"ai_detail": "concise"}, ai.DETAIL_INSTRUCTIONS["concise"]),
    ({"ai_about": "I play violin."}, "I play violin."), ({"ai_language": "es"}, "'suggested_actions' in Spanish"),
    ({"ai_language": "tl"}, "'suggested_actions' in Filipino"), ({"max_daily_minutes": 150}, "at most 2 h 30 min of study a day"), ({"block_minutes": 35}, "blocks of about 35 min"),
])
def test_syllabix_ai_is_told_how_the_student_wants_it(client, use_ai, changes, words):
    assert words not in told(client, use_ai)
    save(client, **changes)
    assert words in told(client, use_ai)


def test_every_language_on_the_page_has_a_name_for_syllabix_ai():
    assert set(settings_store.SETTINGS["ai_language"]["choices"]) == {"auto", *ai.LANGUAGES}


@pytest.fixture
def busy(client, seed):
    now = datetime.now(timezone.utc)
    client.task = seed.task(client.user_id, "Enzyme lab report", subject="Biology 201", due_date=(now + timedelta(days=1)).date().isoformat(), estimated_minutes=90)
    seed.event(client.user_id, "Swim practice", (now + timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(hours=22)).strftime("%Y-%m-%d %H:%M:%S"))
    seed.focus_session(client.user_id, duration_minutes=37, started_at=now.strftime("%Y-%m-%d %H:%M:%S"), completed_at=now.strftime("%Y-%m-%d %H:%M:%S"))
    return client


SEEN = {"tasks": ("Enzyme lab report", "Biology 201", "Due in the next 72 hours", "open tasks"), "week": ("scheduled events remain", ), "focus": ("37 of 120 min today",)}


@pytest.mark.parametrize("off", [(), ("tasks",), ("week",), ("focus",), ("tasks", "week"), ("tasks", "week", "focus")])
def test_what_syllabix_ai_may_not_see_is_not_sent(busy, use_ai, off):
    save(busy, **{f"ai_sees_{what}": what not in off for what in SEEN})
    prompt = told(busy, use_ai)
    for what, marks in SEEN.items():
        for mark in marks:
            assert (mark in prompt) == (what not in off), (off, mark)
    assert ("Deadline pressure" in prompt) == (not {"tasks", "week"} & set(off))            # it is made of both
    assert ("has chosen not to show you" in prompt) == bool(off)
    assert "Swim practice" not in prompt                                    # of events it only learns how full they make the week, also of those from Google


def test_a_sentence_that_syllabix_ai_reads_has_no_courses_if_it_may_not_see_tasks(busy, use_ai):
    from planner_view import ParsedTask
    def asked():                                                                            # noqa: E306
        fake = use_ai(completion(parsed=ParsedTask(**{**dict.fromkeys(ParsedTask.model_fields), "title": "Read", "depends_on_titles": []})))
        assert busy.post("/planner/parse/ai", json={"text": "read something for bio after the lab report"}).status_code == 200
        return json.dumps(fake.calls[0]["messages"])
    assert "Biology 201" in asked() and "Enzyme lab report" in asked()
    save(busy, ai_sees_tasks=False)
    assert "Biology 201" not in asked() and "Enzyme lab report" not in asked()


# --------------------------------------------------------------------------- how long chats stay
@pytest.fixture
def chats(sql, make_client):
    """A student with a conversation from today and older ones, and what is left of them."""
    def make(**columns):                                                                    # noqa: E306
        student = make_client(**columns)
        for days in (0, 6, 8, 29, 31, 400):
            thread = sql.insert("chat_threads", user_id=student.user_id, title=f"{days} days old", updated_at=datetime.now(timezone.utc) - timedelta(days=days))
            sql.insert("chat_messages", thread_id=thread, user_id=student.user_id, role="user", content="Hello")
        student.left = lambda: [int(row["title"].split()[0]) for row in sql("SELECT title FROM chat_threads WHERE user_id = %s ORDER BY updated_at DESC", student.user_id)]
        return student
    return make


def test_chats_stay_until_the_student_wants_something_else(chats, sql):
    student, other = chats(), chats()
    page(student, "/ai")
    assert student.left() == [0, 6, 8, 29, 31, 400]
    save(student, ai_keep_days="30")
    assert student.left() == [0, 6, 8, 29] and other.left() == [0, 6, 8, 29, 31, 400]       # at once, and only theirs
    save(other, ai_keep_days="90")
    sql("UPDATE chat_threads SET updated_at = updated_at - interval '65 days' WHERE user_id = %s", other.user_id)
    save(student, ai_keep_days="7")
    assert student.left() == [0, 6] and other.left() == [0, 6, 8, 29, 31]                    # (what is due there goes when they come)
    save(student, ai_keep_days="forever")
    assert student.left() == [0, 6]


def test_chats_that_have_become_too_old_go_when_the_chat_is_opened(chats, sql):
    student = chats()
    save(student, ai_keep_days="90")
    sql("UPDATE chat_threads SET updated_at = updated_at - interval '65 days' WHERE user_id = %s", student.user_id)
    assert student.left() == [0, 6, 8, 29, 31]
    page(student, "/ai")
    assert student.left() == [0, 6, 8]
    assert sql.scalar("SELECT COUNT(*) FROM chat_messages WHERE user_id = %s", student.user_id) == 3
    assert [t["title"] for t in student.get("/api/ai/threads").get_json()["threads"]] == ["0 days old", "6 days old", "8 days old"]


def test_they_also_go_when_the_server_starts_for_somebody_who_never_comes_back(chats, app):
    gone, forever = chats(), chats()
    save(gone, ai_keep_days="7")
    with app.app_context():
        db.get_db().execute("UPDATE chat_threads SET updated_at = updated_at - interval '7 days' WHERE user_id = %s", (gone.user_id,))
        db.get_db().commit()
    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code == 0, result.output
    assert gone.left() == [] and forever.left() == [0, 6, 8, 29, 31, 400]


def test_the_server_also_starts_if_that_is_not_possible_now(app, monkeypatch, caplog):
    monkeypatch.setattr(ai, "forget_old_chats", lambda conn: conn.execute("SELECT no_such_column FROM chat_threads"))
    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code == 0 and "Chats that students no longer want to keep stay for now" in caplog.text


def test_a_number_of_days_that_makes_no_sense_deletes_nothing(chats, sql):
    student = chats()
    for nonsense in ('"soon"', '""', "null", '"-5"', "[]", '"99999999999"'):
        sql("UPDATE users SET preferences = jsonb_build_object('ai_keep_days', %s::jsonb) WHERE id = %s", nonsense, student.user_id)
        page(student, "/ai")
        assert student.left() == [0, 6, 8, 29, 31, 400], nonsense
