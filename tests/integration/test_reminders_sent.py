"""Reminders on their way: from what a student has in the database to the phone in their pocket (backend/notifications.py and
reminder_clock.py), with a push service of our own that is as strict as Apple's (tests/support/push.py). When there is something to tell is
in tests/unit/test_reminders.py; here it is about what is read from the database, who gets it, and that everybody gets it exactly once.

``at(18)`` is 6 PM the day after tomorrow, where the student lives: later than everything that a test puts into the database."""
import json
import logging
import smtplib
import threading
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest
import resend
from resend.exceptions import ResendError

import db
import email_service
import notifications
import reminder_clock
import reminders
import web_push
from support.push import PushService

TZ = "America/New_York"
DAY = datetime.now(ZoneInfo(TZ)).date() + timedelta(days=2)
SITE = "https://planner.example.com"


def at(hour, minute=0, day=0, tz=TZ):
    return datetime.combine(DAY + timedelta(days=day), time(hour, minute), tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)


def text(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def date_of(day):
    return (DAY + timedelta(days=day)).isoformat()


@pytest.fixture
def service(monkeypatch):
    service = PushService(web_push.public_key())
    monkeypatch.setenv("PUSH_SERVICES", service.url)
    yield service
    service.close()
    assert not service.refused


@pytest.fixture
def tick(app, sql):
    """``tick(at(18))``: the clock of the server looks at that moment, also at a student whom it has only meant to look at later.
    Nobody else has anything coming up, whatever other tests have left behind."""
    sql("DELETE FROM notification_outbox")
    sql("UPDATE reminder_clock SET look_at = '2999-01-01'")

    def look(moment, again=True):
        if again:
            sql("UPDATE reminder_clock SET look_at = '2000-01-01' WHERE look_at < '2900-01-01'")
        return reminder_clock.tick(app, moment)
    return look


@pytest.fixture
def student(make_client, sql, service, tick):
    """``student("due_tomorrow", quiet_start="23:00")`` -> a signed-in client with a phone that shows notifications. With names of kinds
    only those are on. ``phone=False``: without one."""
    def make(*kinds, phone=True, tz=TZ, account=None, **settings):
        chosen = {**({f"notify_{kind}": kind in kinds for kind in reminders.KINDS} if kinds else {}), **settings}
        client = make_client(tz, preferences=json.dumps(chosen), **(account or {}))
        client.phone = service.browser()
        if phone:
            answer = client.post("/api/notifications/devices", client.phone.subscription)
            assert answer.status_code == 201, answer.json
        sql("INSERT INTO reminder_clock (user_id, look_at) VALUES (%s, '2000-01-01') ON CONFLICT (user_id) DO UPDATE SET look_at = '2000-01-01'", client.user_id)
        return client
    return make


@pytest.fixture
def mails(monkeypatch, resend_fake):
    """A server that can send mail -> what it has sent."""
    for name, value in (("RESEND_API_KEY", "re_test"), ("EMAIL_FROM", "Syllabix <hi@example.com>"), ("APP_BASE_URL", SITE)):
        monkeypatch.setenv(name, value)
    return resend_fake.emails


def titles(client):
    return [message["title"] for message in client.phone.messages]


def due_tomorrow(seed, client, title="Essay outline", **more):
    return seed.task(client.user_id, title, **{"subject": "History", "due_date": date_of(1), "due_time": "15:00", **more})


# --------------------------------------------------------------------------- the whole way
def test_what_is_due_tomorrow_comes_in_the_evening_and_only_once(student, seed, tick, sql, service, monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", SITE + "/")
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    assert tick(at(17, 59)).sent == 0
    assert tick(at(18)).sent == 1
    [received] = service.received
    notice = sql.one("SELECT * FROM notifications WHERE user_id = %s", s.user_id)
    address = f"/notifications/{notice['id']}"
    assert received.message == {"web_push": 8030, "mutable": True, "notification": {                    # (a format that Safari can show by itself)
        "title": "Due tomorrow: Essay outline", "body": "History · by 3:00 PM", "navigate": SITE + address, "tag": f"syllabix-{notice['id']}", "silent": False,
        "data": {"url": address, "page": notice["url"], "unread": 1}}}
    assert notice["until"] == at(0, day=1) and notice["read_at"] is None
    assert tick(at(18, 1)).sent == tick(at(21)).sent == 0
    assert sql("SELECT * FROM notification_outbox") == []


def test_what_the_push_service_is_told(student, seed, tick, service):
    s = student("due_tomorrow", "calendars")
    due_tomorrow(seed, s)
    tick(at(18))
    [received] = service.received
    assert (received.headers["TTL"], received.headers["Urgency"], received.headers.get("Topic")) == (str(6 * 3600), "high", None)         # until midnight


def test_a_device_that_is_removed_at_that_moment(student, seed, tick, sql, monkeypatch):
    """The row for it couldn't be written, so the other devices had to wait for an hour as well."""
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    gone, plan = sql.insert("push_devices", user_id=s.user_id, session_version=0, endpoint="https://push.example/gone", p256dh="x", auth="x", name="Old phone"), reminders.plan

    def removed_meanwhile(*args):
        sql("DELETE FROM push_devices WHERE id = %s", gone)
        return plan(*args)
    monkeypatch.setattr(reminders, "plan", removed_meanwhile)
    assert tick(at(18)).sent == 1 and titles(s) == ["Due tomorrow: Essay outline"]


def test_every_kind_from_the_database(student, seed, sql, tick, monkeypatch):
    """The clock only looks when it has meant to: from one moment to the next that brings something."""
    monkeypatch.setattr(notifications, "WITH_DEVICE", timedelta(days=1))
    s = student()
    uid, touched = s.user_id, {"created_at": text(at(0)), "updated_at": text(at(0))}
    essay = due_tomorrow(seed, s, **touched)
    seed.task(uid, "Form", due_date=date_of(0), due_time="13:00", **touched)
    seed.event(uid, "Essay outline", text(at(16)), text(at(16, 50)), source="ai", planner_task_id=essay, **touched)
    seed.event(uid, "Biology", text(at(10)), text(at(10, 50)), location="Room 204", **touched)
    words = seed.task(uid, "Vocabulary", subject="Latin", **touched)
    sql.insert("fsrs_states", user_id=uid, task_id=words, next_review_at=at(9), updated_at=at(0))
    sql.insert("calendar_connections", user_id=uid, provider="google", status="needs_reauth", display_name="Google Calendar", last_error_at=text(at(8)), last_synced_at=text(at(1)))
    said, now, looks = {}, at(7), 0
    while now < at(19):
        tick(now, again=False)
        said.update({title: now.astimezone(ZoneInfo(TZ)).strftime("%-H:%M") for title in titles(s) if title not in said})
        now, looks = sql.scalar("SELECT look_at FROM reminder_clock WHERE user_id = %s", uid), looks + 1
    seed.focus_session(uid, status="active", started_at=text(at(19)), planned_minutes=25, total_paused_seconds=60, task_id=essay)
    assert tick(at(19)).sent == 0 and sql.scalar("SELECT look_at FROM reminder_clock WHERE user_id = %s", uid) == at(19, 26)
    tick(at(19, 26))
    said[titles(s)[-1]] = "19:26"
    assert looks < 14
    assert said == {"Today: 1 deadline, 1 study block, 1 event": "7:30", "Google Calendar needs you": "8:00", "At 10:00 AM: Biology": "9:45", "Due at 1:00 PM: Form": "11:00",
                    "At 4:00 PM: Essay outline": "15:50", "1 review is due": "16:00", "Due tomorrow: Essay outline": "18:00", "Focus session complete": "19:26"}


def test_the_weekly_reset(student, seed, tick, sql):
    s = student("weekly")
    sunday = (6 - DAY.weekday()) % 7
    seed.task(s.user_id, "Old poem", due_date=date_of(sunday - 3), due_time="17:00")
    seed.focus_session(s.user_id, started_at=text(at(10, day=sunday - 2)), completed_at=text(at(11, day=sunday - 2)), duration_minutes=60)
    assert tick(at(16, 59, day=sunday)).sent == 0 and tick(at(17, day=sunday)).sent == 1
    assert s.phone.messages[0]["title"] == "A minute for your Weekly Reset"
    assert s.phone.messages[0]["body"] == "Last week: 1 h of focus. 1 task from before is still open." and s.phone.messages[0]["page"] == "/weekly-reset"


def test_the_weekly_reset_that_is_done_or_has_nothing_to_show(student, seed, tick):
    sunday, s = (6 - DAY.weekday()) % 7, student("weekly")
    assert tick(at(17, day=sunday)).sent == 0
    seed.focus_session(s.user_id, started_at=text(at(10, day=sunday - 2)), completed_at=text(at(11, day=sunday - 2)), duration_minutes=60)
    assert tick(at(17, 5, day=sunday)).sent == 1 and s.phone.messages[0]["body"] == "Last week: 1 h of focus."


# --------------------------------------------------------------------------- what counts
def test_only_what_is_open_and_wanted_counts(student, seed, tick):
    s = student("due_tomorrow", notify_muted=["biology"])
    due_tomorrow(seed, s, "Done", completed=1)
    due_tomorrow(seed, s, "Deleted", is_deleted=1)
    due_tomorrow(seed, s, "No reminders", remind=False)
    due_tomorrow(seed, s, "Sample", is_sample=True)
    due_tomorrow(seed, s, "Muted course", subject="Biology")
    due_tomorrow(seed, s, "Not a day", due_date="2026-99-99")
    assert tick(at(18)).sent == 0
    due_tomorrow(seed, s, "Real")
    assert tick(at(18)).sent == 1 and titles(s) == ["Due tomorrow: Real"]


def test_steps_only_count_when_they_are_due_at_another_time(student, seed, tick):
    s = student("due_tomorrow")
    paper = due_tomorrow(seed, s, "Term paper")
    due_tomorrow(seed, s, "Proofread", parent_id=paper)
    due_tomorrow(seed, s, "Print it", parent_id=paper, due_time="08:00")
    later = seed.task(s.user_id, "Project", due_date=date_of(9), due_time="23:59")
    due_tomorrow(seed, s, "First draft", parent_id=later, due_time="23:59")
    tick(at(18))
    assert s.phone.messages[0]["body"] == "Print it, Term paper and First draft"


def test_events_that_do_not_count(student, seed, sql, tick):
    s = student("events", notify_muted=["Chess  Club"])
    uid = s.user_id
    calendar = lambda **more: sql.insert("calendar_connections", user_id=uid, provider=more.pop("provider", "google"), external_calendar_id=str(more), **more)      # noqa: E731
    hidden, shown, feed = calendar(is_visible=False), calendar(), calendar(provider="ics")
    for title, more in (("Hidden calendar", {"connection_id": hidden}), ("Deleted", {"is_deleted": 1}), ("Sample", {"is_sample": True}), ("chess club", {}), ("Whole day", {"is_all_day": 1})):
        seed.event(uid, title, *((date_of(0), date_of(1)) if title == "Whole day" else (text(at(9)), text(at(10)))), **more)
    assert tick(at(8, 45)).sent == 0
    for title, connection in ("Google", shown), ("Canvas", feed), ("Own", None):
        seed.event(uid, title, text(at(9)), text(at(10)), connection_id=connection)
    assert tick(at(8, 46)).sent == 3 and {t.split(": ")[1] for t in titles(s)} == {"Google", "Canvas", "Own"}


def test_events_that_another_calendar_reminds_of(student, seed, sql, tick):
    s = student("events", notify_connected=False)
    google, feed = (sql.insert("calendar_connections", user_id=s.user_id, provider=provider) for provider in ("google", "ics"))
    for title, connection in ("Google", google), ("Canvas", feed), ("Own", None):
        seed.event(s.user_id, title, text(at(9)), text(at(10)), connection_id=connection)
    tick(at(8, 45))
    assert {t.split(": ")[1] for t in titles(s)} == {"Canvas", "Own"}                 # nobody else reminds of what comes from a school's feed


def test_an_event_without_a_category_is_not_the_course_general(student, seed, tick):
    s = student("events", "due_tomorrow", notify_muted=["General", "Lab"])
    seed.event(s.user_id, "Biology", text(at(9)), text(at(10)))
    seed.event(s.user_id, "Dissection", text(at(9)), text(at(10)), category="Lab")
    due_tomorrow(seed, s, subject="General")
    tick(at(8, 45))
    assert titles(s) == ["At 9:00 AM: Biology"] and tick(at(18)).sent == 0


def test_study_blocks_that_do_not_count(student, seed, tick):
    s = student("blocks", notify_muted=["Latin"])
    for title, more in (("Done", {"completed": 1}), ("Deleted", {"is_deleted": 1}), ("Silent", {"remind": False}), ("Muted", {"subject": "Latin"})):
        seed.event(s.user_id, title, text(at(16)), text(at(17)), source="syllabix", planner_task_id=seed.task(s.user_id, title, **more))
    assert tick(at(15, 50)).sent == 0
    seed.event(s.user_id, "Study: Essay", text(at(16)), text(at(17)), source="syllabix", planner_task_id=seed.task(s.user_id, "Essay"))
    tick(at(15, 51))
    assert titles(s) == ["At 4:00 PM: Study: Essay"]


def test_reviews_that_do_not_count(student, seed, sql, tick):
    s = student("reviews", notify_muted=["Latin"])
    for title, more in (("Muted", {"subject": "Latin"}), ("Exam is over", {"due_date": date_of(0), "due_time": "09:00"}), ("Silent", {"remind": False}), ("Known by now", {"completed": 1})):
        sql.insert("fsrs_states", user_id=s.user_id, task_id=seed.task(s.user_id, title, **more), next_review_at=at(8))
    assert tick(at(16)).sent == 0
    sql.insert("fsrs_states", user_id=s.user_id, task_id=seed.task(s.user_id, "Organs", due_date=date_of(3)), next_review_at=at(8))
    tick(at(16, 1))
    assert titles(s) == ["1 review is due"] and s.phone.messages[0]["body"].startswith("Organs: ")


def test_the_time_is_the_students(student, seed, tick):
    here, there = student("due_tomorrow"), student("due_tomorrow", tz="Asia/Kolkata")
    for s in here, there:
        due_tomorrow(seed, s)
    assert tick(at(18, tz="Asia/Kolkata")).sent == 1 and titles(there) and not titles(here)
    assert tick(at(18)).sent == 1 and titles(here)


def test_a_zone_that_no_longer_exists_is_utc(student, seed, tick):
    s = student("due_tomorrow", tz="Mars/Olympus")
    due_tomorrow(seed, s)
    assert tick(at(18, tz="UTC")).sent == 1


# --------------------------------------------------------------------------- the focus timer
def test_a_session_that_the_page_ends_first_still_rings_on_the_phone(student, seed, tick):
    s = student("timer_end")
    begun, ended = text(at(12)), text(at(12, 25))
    seed.focus_session(s.user_id, status="completed", started_at=begun, completed_at=ended, planned_minutes=25, duration_minutes=25)
    assert tick(at(12, 25)).sent == 1 and titles(s) == ["Focus session complete"]


def test_a_session_that_was_ended_early_does_not(student, seed, tick):
    s = student("timer_end")
    just_before = at(12, 25) - timedelta(seconds=20)
    seed.focus_session(s.user_id, status="abandoned", started_at=text(at(12)), completed_at=text(just_before), planned_minutes=25)
    seed.focus_session(s.user_id, status="completed", started_at=text(at(12)), completed_at=text(just_before), planned_minutes=25, duration_minutes=24)
    assert tick(just_before).sent == 0 and tick(at(12, 25)).sent == 0


def test_a_paused_and_an_open_session(student, seed, sql, tick):
    s = student("timer_end")
    session = seed.focus_session(s.user_id, status="active", started_at=text(at(12)), paused_at=text(at(12, 10)), planned_minutes=25)
    assert tick(at(12, 30)).sent == 0
    sql("UPDATE focus_sessions SET paused_at = NULL, total_paused_seconds = 1800 WHERE id = %s", session)
    assert tick(at(12, 54)).sent == 0 and tick(at(12, 55)).sent == 1
    sql("UPDATE focus_sessions SET planned_minutes = NULL WHERE id = %s", session)
    assert tick(at(15)).sent == 0


def test_a_new_one_takes_the_place_of_one_that_is_still_waiting(student, seed, tick, service):
    s = student("timer_end")
    seed.focus_session(s.user_id, status="active", started_at=text(at(12)), planned_minutes=25)
    tick(at(12, 25))
    [received], [message] = service.received, s.phone.messages
    assert received.headers["Topic"] == "timer" and message["tag"] == "syllabix-timer" and received.headers["TTL"] == "1800"


def test_a_break(student, sql, tick):
    s = student("timer_end")
    sql("UPDATE reminder_clock SET break_ends_at = %s WHERE user_id = %s", at(23, 5), s.user_id)
    assert tick(at(23, 4)).sent == 0 and tick(at(23, 5)).sent == 1 and titles(s) == ["Your break is over"]


# --------------------------------------------------------------------------- how it looks
def test_without_details_and_without_sound(student, seed, tick):
    s = student("due_tomorrow", notify_details=False, notify_sound=False)
    due_tomorrow(seed, s)
    tick(at(18))
    [message] = s.phone.messages
    assert (message["title"], message["body"], message["silent"]) == ("Something is due tomorrow", "", True) and "Essay" not in json.dumps(message)


def test_the_longest_message_there_can_be_fits(student, seed, tick):
    s = student("due_tomorrow", "events")
    for n in range(5):
        due_tomorrow(seed, s, "👩🏽‍🔬\"" * 50, due_time=f"0{n}:00")
    seed.event(s.user_id, "👩🏽‍🔬\"" * 50, text(at(18, 10)), text(at(19)), location="👩🏽‍🔬\"" * 50)
    assert tick(at(18)).sent == 2                                  # (the push service refuses what is longer than 4096 bytes)


# --------------------------------------------------------------------------- everybody, and exactly once
def test_every_device_of_a_student(student, seed, tick, service):
    s = student("due_tomorrow")
    laptop, s.laptop = s.other_device(), service.browser()
    assert laptop.post("/api/notifications/devices", s.laptop.subscription).status_code == 201
    due_tomorrow(seed, s)
    assert tick(at(18)).sent == 2 and s.phone.messages == s.laptop.messages


def test_many_students_at_the_same_moment(student, seed, tick, monkeypatch):
    monkeypatch.setattr(reminder_clock, "STUDENTS", 3)
    monkeypatch.setattr(reminder_clock, "MESSAGES", 4)
    everybody = [student("due_tomorrow") for _ in range(8)]
    for s in everybody:
        due_tomorrow(seed, s, f"Essay of {s.user_id}")
    assert tick(at(18)).sent == 8
    assert [titles(s) for s in everybody] == [[f"Due tomorrow: Essay of {s.user_id}"] for s in everybody]


def test_two_processes_that_look_at_the_same_time(student, seed, tick, sql, at_once, app):
    everybody = [student("due_tomorrow") for _ in range(6)]
    for s in everybody:
        due_tomorrow(seed, s)
    sent = at_once(*[lambda: reminder_clock.tick(app, at(18)).sent] * 4)
    assert sum(sent) == 6 and [len(titles(s)) for s in everybody] == [1] * 6


def test_somebody_opens_syllabix_while_the_clock_looks(student, seed, tick, app, at_once, meet):
    """Both find the same thing to tell, and both want to write it down."""
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    meet(reminders, "plan", when=lambda who, now: threading.current_thread() is not threading.main_thread())

    def page():
        with app.app_context():
            notifications.look(db.get_db(), [s.user_id], at(18), open_here=True)
    at_once(page, lambda: tick(at(18), again=False))
    tick(at(18))
    assert titles(s) == ["Due tomorrow: Essay outline"]


def test_a_server_that_dies_after_writing_it_down(student, seed, tick, monkeypatch, app):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)

    def power_cut(*_args, **_kw):
        raise SystemExit
    monkeypatch.setattr(reminder_clock, "_job", power_cut)
    with pytest.raises(SystemExit):
        tick(at(18))
    monkeypatch.undo()
    monkeypatch.setenv("PUSH_SERVICES", s.phone.service.url)
    assert tick(at(18, 1)).sent == 0                               # it may still be alive and about to send it
    assert tick(at(18, 3)).sent == 1 and tick(at(18, 6)).sent == 0


def test_a_server_that_dies_while_it_looks(student, seed, tick, monkeypatch):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)

    def power_cut(*_args, **_kw):
        raise SystemExit
    monkeypatch.setattr(notifications, "look", power_cut)
    with pytest.raises(SystemExit):
        tick(at(18))
    monkeypatch.undo()
    monkeypatch.setenv("PUSH_SERVICES", s.phone.service.url)
    assert tick(at(18, 2), again=False).sent == 0                  # it may still be alive and at it
    assert tick(at(18, 3), again=False).sent == 1


def test_what_changes_while_it_looks_is_looked_at_once_more(student, tick, monkeypatch, sql):
    s, real = student("due_tomorrow"), reminders.plan

    def meanwhile(who, now):
        sql("UPDATE reminder_clock SET look_at = LEAST(look_at, %s) WHERE user_id = %s", now, s.user_id)         # as another process does it
        return real(who, now)
    monkeypatch.setattr(reminders, "plan", meanwhile)
    assert tick(at(18)).wait == 0
    monkeypatch.setattr(reminders, "plan", real)
    assert tick(at(18), again=False).wait > 0


def test_something_odd_in_one_account_keeps_nobody_else_waiting(student, seed, tick, caplog, monkeypatch):
    odd, fine = student("due_tomorrow"), student("due_tomorrow")
    for s in odd, fine:
        due_tomorrow(seed, s, f"Essay of {s.user_id}")
    real = reminders.plan
    monkeypatch.setattr(reminders, "plan", lambda who, now: real(who, now) if who.tasks[0].title.endswith(str(fine.user_id)) else 1 / 0)
    assert tick(at(18)).sent == 1 and titles(fine)
    assert f"Could not find out what to remind student {odd.user_id} of" in caplog.text
    monkeypatch.undo()
    monkeypatch.setenv("PUSH_SERVICES", fine.phone.service.url)
    assert tick(at(18, 59), again=False).sent == 0 and tick(at(19), again=False).sent == 1         # it isn't tried again every second, but later


def test_an_account_that_is_deleted_at_that_moment(student, seed, tick, monkeypatch, sql):
    gone, fine = student("due_tomorrow"), student("due_tomorrow")
    due_tomorrow(seed, fine)
    real = reminders.plan

    def meanwhile(who, now):
        sql("DELETE FROM users WHERE id = %s", gone.user_id)
        return real(who, now)
    monkeypatch.setattr(reminders, "plan", meanwhile)
    assert tick(at(18)).sent == 1 and titles(fine)


# --------------------------------------------------------------------------- when it doesn't work at once
def test_a_push_service_that_is_down_gets_it_later(student, seed, tick, service, sql):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, 503, times=3)
    assert tick(at(18)).sent == 0
    waits = []
    for _ in range(3):
        again = sql.scalar("SELECT try_at FROM notification_outbox")
        waits.append(again)
        sent = tick(again).sent
    assert sent == 1 and [int((b - a).total_seconds()) for a, b in zip([at(18)] + waits, waits)] == [15, 30, 60] and len(titles(s)) == 1


def test_it_waits_as_long_as_the_service_asks(student, seed, tick, service, sql):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, 429, {"Retry-After": "600"})
    tick(at(18))
    assert sql.scalar("SELECT try_at FROM notification_outbox") == at(18, 10)
    assert tick(at(18, 9)).sent == 0 and tick(at(18, 10)).sent == 1


def test_it_gives_up_when_it_does_not_matter_any_more(student, seed, tick, service, sql):
    s = student("events")
    seed.event(s.user_id, "Biology", text(at(9)), text(at(10)))
    service.answer(s.phone, 503, {"Retry-After": "1800"}, times=9)
    tick(at(8, 45))
    assert sql("SELECT * FROM notification_outbox") == [] and tick(at(9)).sent == 0          # half an hour later the lesson has begun


def test_a_server_that_has_slept_sends_nothing_old(student, seed, tick, service, sql):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, 503)
    tick(at(18))
    assert sql.scalar("SELECT count(*) FROM notification_outbox") == 1
    assert tick(at(9, day=1)).sent == 0 and sql("SELECT * FROM notification_outbox") == []


def test_what_was_seen_in_the_meantime_is_not_sent(student, seed, tick, service, sql):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, 503)
    tick(at(18))
    s.post("/api/notifications/read", {"id": sql.scalar("SELECT max(id) FROM notifications")})
    assert tick(at(18, 5)).sent == 0 and sql("SELECT * FROM notification_outbox") == []


@pytest.mark.parametrize("what", ["off", "logged out everywhere"])
def test_what_the_student_does_in_the_meantime_counts(student, seed, tick, service, sql, what):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, 503)
    tick(at(18))
    if what == "off":
        s.post("/api/settings", {"changes": {"notify": False}})
    else:
        sql("UPDATE users SET session_version = 1 WHERE id = %s", s.user_id)
    assert tick(at(18, 5)).sent == 0 and titles(s) == [] and sql("SELECT * FROM notification_outbox") == []


@pytest.mark.parametrize("status", [404, 410])
def test_a_browser_that_does_not_want_any_more_is_forgotten(student, seed, tick, service, sql, status):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, status)
    assert tick(at(18)).sent == 0 and sql("SELECT * FROM push_devices WHERE user_id = %s", s.user_id) == [] == sql("SELECT * FROM notification_outbox")


def test_a_message_that_is_refused_is_not_sent_again_and_the_device_is_given_up_later(student, seed, tick, service, sql, monkeypatch):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    service.answer(s.phone, 403, times=2)
    assert tick(at(18)).sent == 0 and tick(at(18, 5)).sent == 0
    assert sql.scalar("SELECT failing_since FROM push_devices WHERE user_id = %s", s.user_id) == at(18)
    assert s.get("/api/notifications/devices").json["devices"][0]["failing"] is True
    for days, left in (14, 1), (15, 0):
        monkeypatch.setattr(reminder_clock, "_tidied", float("-inf"))
        tick(at(18, day=days))
        assert sql.scalar("SELECT count(*) FROM push_devices WHERE user_id = %s", s.user_id) == left


def test_a_device_that_answers_again_is_fine_again(student, seed, tick, service, sql):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    sql("UPDATE push_devices SET failing_since = now() WHERE user_id = %s", s.user_id)
    tick(at(18))
    assert sql.one("SELECT failing_since, last_ok_at FROM push_devices WHERE user_id = %s", s.user_id) == {"failing_since": None, "last_ok_at": at(18)}


def test_one_service_that_cannot_be_reached_keeps_nobody_else_waiting(student, seed, tick, monkeypatch, sql):
    """After the first message that gets no answer, nobody waits ten seconds for each of the others."""
    near, far = student("due_tomorrow"), [student("due_tomorrow", phone=False) for _ in range(10)]
    for s in [near, *far]:
        due_tomorrow(seed, s)
    for n, s in enumerate(far):
        keys = s.phone.subscription["keys"]
        sql.insert("push_devices", user_id=s.user_id, session_version=0, endpoint=f"https://fcm.googleapis.com/fcm/send/{n}", p256dh=keys["p256dh"], auth=keys["auth"], name="Phone")
    real, asked = web_push.send, []

    def send(http, endpoint, *args, **kw):
        if "googleapis" not in endpoint:
            return real(http, endpoint, *args, **kw)
        asked.append(endpoint)
        return web_push.UNREACHABLE
    monkeypatch.setattr(web_push, "send", send)
    monkeypatch.setattr(reminder_clock, "SENDERS", 2)
    assert tick(at(18)).sent == 1 and titles(near) and len(asked) <= 2
    assert sql.scalar("SELECT count(*) FROM notification_outbox") == 10


# --------------------------------------------------------------------------- mail
VERIFIED = {"email_verified": True}


def test_without_a_device_it_comes_by_mail(student, seed, tick, mails, sql):
    s = student("due_tomorrow", "due_soon", phone=False, account=VERIFIED)
    due_tomorrow(seed, s)
    due_tomorrow(seed, s, "Lab report", subject="Biology", due_time="23:59")
    assert tick(at(18)).sent == 1
    [mail] = mails
    assert mail["to"] == [sql.scalar("SELECT email FROM users WHERE id = %s", s.user_id)] and mail["subject"] == "2 things are due tomorrow"
    for part in mail["html"], mail["text"]:
        assert "Essay outline · History · by 3:00 PM" in part and "Lab report · Biology" in part and f"{SITE}/planner" in part and f"{SITE}/settings#notifications" in part
        assert "none of your devices shows notifications" in part
    assert mail["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click" and mail["headers"]["List-Unsubscribe"].startswith(f"<{SITE}/reminders/stop/")
    assert tick(at(13, day=1)).sent == 0 and len(mails) == 1                    # two hours before the deadline: that isn't worth a mail
    assert [row["kind"] for row in sql("SELECT kind FROM notifications WHERE user_id = %s", s.user_id)] == ["due_tomorrow"]


def test_one_mail_has_one_task_in_plain_words(student, seed, tick, mails):
    s = student("due_tomorrow", phone=False, account=VERIFIED)
    due_tomorrow(seed, s, "<b>Essay</b> & more")
    tick(at(18))
    [mail] = mails
    assert mail["subject"] == "Due tomorrow: <b>Essay</b> & more" and "Due tomorrow: <b>Essay</b> & more\n\nHistory · by 3:00 PM\n" in mail["text"]
    assert "&lt;b&gt;Essay&lt;/b&gt; &amp; more" in mail["html"] and "<b>Essay</b>" not in mail["html"]


def test_a_subject_that_others_can_read(student, seed, tick, mails):
    s = student("due_tomorrow", phone=False, account=VERIFIED, notify_details=False)
    due_tomorrow(seed, s)
    tick(at(18))
    assert mails[0]["subject"] == "Something is due tomorrow"


def test_a_calendar_that_needs_them_comes_by_mail_too(student, sql, tick, mails):
    s = student("calendars", phone=False, account=VERIFIED)
    sql.insert("calendar_connections", user_id=s.user_id, provider="microsoft", status="needs_reauth", last_error_at=text(at(8)))
    assert tick(at(9)).sent == 1 and mails[0]["subject"] == "Microsoft Outlook needs you" and f"{SITE}/calendar?calendars=1" in mails[0]["text"]


@pytest.mark.parametrize("wish, phone, by_mail", [("fallback", True, False), ("fallback", False, True), ("always", True, True), ("always", False, True), ("never", False, False)])
def test_who_gets_mail(student, seed, tick, mails, wish, phone, by_mail):
    s = student("due_tomorrow", phone=phone, account=VERIFIED, notify_mail=wish)
    due_tomorrow(seed, s)
    assert tick(at(18)).sent == phone + by_mail and len(mails) == by_mail and len(titles(s)) == phone
    if by_mail:
        assert ("none of your devices" in mails[0]["text"]) == (wish == "fallback")


@pytest.mark.parametrize("account, environment", [({"email_verified": False}, {}), ({"email": None, "email_verified": True}, {}), (VERIFIED, {"RESEND_API_KEY": ""}), (VERIFIED, {"APP_BASE_URL": ""})])
def test_who_cannot_get_any(student, seed, tick, mails, monkeypatch, account, environment, sql):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    s = student("due_tomorrow", phone=False, account=account)
    due_tomorrow(seed, s)
    assert tick(at(18)).sent == 0 and mails == [] and sql("SELECT * FROM notifications WHERE user_id = %s", s.user_id) == []


def test_a_mail_server_that_is_down(student, seed, tick, mails, resend_fake, sql, caplog):
    s = student("due_tomorrow", phone=False, account=VERIFIED)
    due_tomorrow(seed, s)
    resend_fake.fail = True
    assert tick(at(18)).sent == 0 and "A reminder by mail has to wait" in caplog.text
    assert sql.scalar("SELECT email FROM users WHERE id = %s", s.user_id) not in caplog.text
    resend_fake.fail = False
    assert tick(at(18, 1)).sent == 1 and len(mails) == 1


@pytest.mark.parametrize("error, tried_again", [
    (smtplib.SMTPRecipientsRefused({"gone@example.com": (550, b"No such user")}), False), (smtplib.SMTPRecipientsRefused({"full@example.com": (452, b"Mailbox full")}), True),
    (smtplib.SMTPDataError(554, b"Looks like spam"), False), (ResendError(422, "validation_error", "Invalid `to` field.", ""), False), (ValueError("a header can't be like that"), False),
], ids=lambda x: type(x).__name__ if isinstance(x, Exception) else None)
def test_one_mail_that_is_refused_keeps_nobody_else_waiting(student, seed, tick, mails, resend_fake, sql, caplog, monkeypatch, error, tried_again):
    """It counted as "the mail server is down". So everybody behind a mailbox that no longer exists had to wait, and again the next time."""
    for s in [student("due_tomorrow", phone=False, account=VERIFIED) for _ in range(4)]:
        due_tomorrow(seed, s)
    send, tries = resend.Emails.send, []

    def picky(payload):
        tries.extend(payload["to"])
        if tries[-1] == tries[0]:               # whoever comes first
            raise error
        return send(payload)
    monkeypatch.setattr(resend.Emails, "send", staticmethod(picky))
    monkeypatch.setattr(reminder_clock, "SENDERS", 1)
    assert tick(at(18)).sent == 3 == len(mails) and len(set(tries)) == 4
    assert tick(at(18, 5)).sent == 0 and tries[4:] == tries[:1] * tried_again
    assert type(error).__name__ in caplog.text and tries[0] not in caplog.text and str(error) not in caplog.text


def test_a_subject_is_one_line_whatever_the_title_is(student, seed, tick, mails):
    s = student("due_tomorrow", phone=False, account=VERIFIED)
    due_tomorrow(seed, s, title="Lab\r\nBcc: everybody@example.com\u2028report")
    assert tick(at(18)).sent == 1 and len(mails[0]["subject"].splitlines()) == 1 and "Lab Bcc: everybody@example.com report" in mails[0]["subject"]


def test_a_message_that_cannot_be_written_keeps_nobody_else_waiting(student, seed, tick, mails, monkeypatch, caplog):
    with_mail, with_phone = student("due_tomorrow", phone=False, account=VERIFIED), student("due_tomorrow")
    for s in with_mail, with_phone:
        due_tomorrow(seed, s)

    def broken(*_args, **_kw):
        raise ValueError("a bug in the template")
    monkeypatch.setattr(email_service, "reminder_mail", broken)
    assert tick(at(18)).sent == 1 and titles(with_phone) and "Could not write reminder" in caplog.text
    assert tick(at(18, 5)).sent == 0


def test_when_the_last_device_is_gone_this_one_still_comes_by_mail(student, seed, tick, mails, service, sql):
    s = student("due_tomorrow", account=VERIFIED)
    due_tomorrow(seed, s)
    service.answer(s.phone, 410)
    assert tick(at(18)).sent == 1 and mails[0]["subject"] == "Due tomorrow: Essay outline"
    assert tick(at(18, 5)).sent == 0


def test_mail_is_turned_off_while_it_waits(student, seed, tick, mails, resend_fake):
    s = student("due_tomorrow", phone=False, account=VERIFIED)
    due_tomorrow(seed, s)
    resend_fake.fail = True
    tick(at(18))
    resend_fake.fail = False
    s.post("/api/settings", {"changes": {"notify_mail": "never"}})
    assert tick(at(18, 5)).sent == 0 and mails == []


def test_a_guest_of_the_demo_never_gets_any(start_demo, sql, tick, mails, service):
    guest = start_demo()
    sql("UPDATE users SET email_verified = TRUE, preferences = '{\"notify_mail\": \"always\"}' WHERE id = %s", guest.user_id)
    sql.insert("reminder_clock", returning="user_id", user_id=guest.user_id, look_at="2000-01-01")
    assert [tick(at(hour)).sent for hour in (8, 12, 18)] == [0, 0, 0] and mails == [] and service.received == []


# --------------------------------------------------------------------------- when it looks
def test_it_looks_again_exactly_when_something_comes(student, seed, tick, sql):
    s = student("due_tomorrow", "events")
    due_tomorrow(seed, s)
    seed.event(s.user_id, "Biology", text(at(18, 17)), text(at(19)))
    look_at = lambda: sql.scalar("SELECT look_at FROM reminder_clock WHERE user_id = %s", s.user_id)       # noqa: E731
    tick(at(17, 30))
    assert look_at() == at(17, 35)                                 # with a phone at least every five minutes
    assert tick(at(17, 59)).wait == 15 and look_at() == at(18)     # but the thread doesn't sleep that long: somebody may start a focus session
    assert tick(at(17, 59) + timedelta(seconds=50)).wait == 10
    tick(at(18))
    assert look_at() == at(18, 2)


@pytest.mark.parametrize("account, hours", [(VERIFIED, 1), ({"email_verified": False}, 6)])
def test_who_has_no_phone_is_looked_at_less_often(student, tick, mails, sql, account, hours):
    s = student(phone=False, account=account)
    tick(at(12))
    assert sql.scalar("SELECT look_at FROM reminder_clock WHERE user_id = %s", s.user_id) == at(12 + hours)


def test_old_notices_go_after_a_month(student, seed, tick, sql, monkeypatch):
    s = student("due_tomorrow")
    due_tomorrow(seed, s)
    tick(at(18))
    for days, left in (30, 1), (31, 0):
        monkeypatch.setattr(reminder_clock, "_tidied", float("-inf"))
        tick(at(18, day=days))
        assert sql.scalar("SELECT count(*) FROM notifications WHERE user_id = %s", s.user_id) == left


def test_former_passwords_go_after_a_week(make_user, tick, sql, monkeypatch):
    """Then the link that they are kept for has ended, too (ownership.py)."""
    ages = {make_user(): age for age in ("6 days", "8 days")}
    for user, age in ages.items():
        sql("INSERT INTO former_passwords (user_id, password_hash, created_at) VALUES (%s, 'x', %s - %s::interval)", user, at(12), age)
    monkeypatch.setattr(reminder_clock, "_tidied", float("-inf"))
    tick(at(12))
    assert [ages[r["user_id"]] for r in sql("SELECT user_id FROM former_passwords WHERE user_id = ANY(%s)", list(ages))] == ["6 days"]


def test_devices_of_a_login_that_is_over_are_forgotten(student, tick, sql, monkeypatch):
    s = student()
    sql("UPDATE users SET session_version = 7 WHERE id = %s", s.user_id)
    monkeypatch.setattr(reminder_clock, "_tidied", float("-inf"))
    tick(at(12))
    assert sql("SELECT * FROM push_devices WHERE user_id = %s", s.user_id) == []


def test_nobody_is_forgotten_by_the_migration(sql):
    """Everybody who was there before has a row in reminder_clock, or they would only get reminders after changing something."""
    with open(db.os.path.join(db._MIGRATIONS_DIR, "0014_notifications.sql"), encoding="utf-8") as file:
        assert "INSERT INTO reminder_clock (user_id) SELECT id FROM users WHERE NOT is_demo" in file.read()


# --------------------------------------------------------------------------- the thread
@pytest.fixture
def clock(app, sql, monkeypatch, tick):
    """The thread as it runs in a web server, with everything it has done. It ends with the test."""
    rounds, real = [], reminder_clock.tick
    monkeypatch.setattr(reminder_clock, "TAKE_A_BREATH_SECONDS", 0.0)

    def tick_and_tell(flask_app):
        result = (clock_.instead or real)(flask_app)
        rounds.append(result)
        return result

    class clock_:                                                   # noqa: N801
        instead = None
        start = staticmethod(lambda: reminder_clock.start(app))
        done = rounds

        @staticmethod
        def until(condition, seconds=10):
            deadline = threading.Event()
            for _ in range(int(seconds / 0.02)):
                if condition():
                    return True
                deadline.wait(0.02)
            return False
    monkeypatch.setattr(reminder_clock, "tick", tick_and_tell)
    yield clock_
    reminder_clock.stop()
    assert not [t for t in threading.enumerate() if t.name == "reminders"]


def test_whatever_a_student_does_wakes_the_clock(student, clock, sql):
    """An event in a few minutes, added on the laptop: the phone hears about it in time, although the server had meant to look later."""
    s = student("events", events_minutes="0", quiet_hours=False)     # (this goes by the real clock, and it may be night)
    clock.start()
    clock.start()                                                    # (once is enough)
    assert clock.until(lambda: clock.done) and sum(t.name == "reminders" for t in threading.enumerate()) == 1
    begins = datetime.now(timezone.utc) + timedelta(seconds=2)
    sql("UPDATE reminder_clock SET look_at = now() + interval '1 hour' WHERE user_id = %s", s.user_id)
    sql.insert("events", user_id=s.user_id, title="Call", start_time=text(begins), end_time=text(begins + timedelta(hours=1)))
    assert titles(s) == []
    assert s.post("/api/settings", {"changes": {"notify_sound": True}}).status_code == 200
    assert clock.until(lambda: titles(s)) and titles(s)[0].endswith(": Call")


def test_reading_a_page_does_not_wake_it(student, clock, sql, monkeypatch):
    s, woken = student(), []
    monkeypatch.setattr(reminder_clock, "changed", woken.append)
    s.get("/api/settings")
    s.get("/dashboard")
    s.post("/api/settings", {"changes": {"theme": "no such theme"}})                    # refused: nothing has changed
    assert woken == []
    s.post("/api/settings", {"changes": {"theme": "glass"}})
    assert woken == [s.user_id]


def test_without_a_thread_nobody_collects_changes(student):
    reminder_clock.stop()                                            # (there is none: that's fine, too)
    student().post("/api/settings", {"changes": {"theme": "glass"}})
    assert reminder_clock._changed == set()


def test_a_database_that_is_away_is_said_once_and_the_clock_goes_on(clock, caplog, monkeypatch):
    monkeypatch.setattr(reminder_clock, "WHILE_BROKEN_SECONDS", 0.01)
    away = [psycopg.OperationalError("server closed the connection")] * 5 + [ValueError("a bug")] * 2

    def broken(_app):
        if away:
            raise away.pop(0)
        return reminder_clock.Round(0, 15)
    clock.instead = broken
    with caplog.at_level(logging.WARNING, logger="syllabix.reminders"):
        clock.start()
        assert clock.until(lambda: clock.done)
    said = [r for r in caplog.records if r.name == "syllabix.reminders"]
    assert [(r.getMessage(), bool(r.exc_info)) for r in said] == [("Reminders have to wait: OperationalError", False), ("Reminders have to wait: ValueError", True),
                                                                  ("Reminders have to wait: ValueError", True)]


def test_who_changed_something_while_the_database_was_away_is_not_forgotten(student, app, monkeypatch, tick):
    s = student()
    monkeypatch.setattr(reminder_clock, "_changed", {s.user_id})

    class Gone:
        def execute(self, *_args):
            raise psycopg.OperationalError("gone")
    with pytest.raises(psycopg.OperationalError):
        reminder_clock._note_changes(Gone(), at(12))
    assert reminder_clock._changed == {s.user_id}
    tick(at(12))
    assert reminder_clock._changed == set()


def test_a_new_student_gets_a_place_with_the_first_thing_they_do(make_client, app, sql, monkeypatch):
    client = make_client()
    monkeypatch.setattr(reminder_clock, "_changed", {client.user_id})
    with app.app_context():
        reminder_clock._note_changes(db.get_db(), at(12))
    assert sql.scalar("SELECT look_at FROM reminder_clock WHERE user_id = %s", client.user_id) == at(12)


def test_the_command_for_a_host_that_sleeps(student, app, sql, seed):
    s = student("events", events_minutes="30", quiet_hours=False)
    begins = datetime.now(timezone.utc) + timedelta(minutes=20)
    seed.event(s.user_id, "Biology", text(begins), text(begins + timedelta(hours=1)), created_at=text(begins - timedelta(days=1)), updated_at=text(begins - timedelta(days=1)))
    run = app.test_cli_runner().invoke(args=["send-reminders"])
    assert run.exit_code == 0 and run.output.strip() == "Reminders sent: 1" and len(titles(s)) == 1


def test_every_process_of_the_web_server_starts_one(monkeypatch):
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location("gunicorn_conf", os.path.join(os.path.dirname(db.__file__), "..", "gunicorn.conf.py"))
    settings = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(settings)
    started = []
    monkeypatch.setattr(reminder_clock, "start", started.append)

    class Worker:
        wsgi = "the app"
    settings.post_worker_init(Worker)
    assert started == ["the app"]


def test_the_links_in_a_mail_lead_where_they_say(student, seed, tick, mails, anon, sql):
    s = student("due_tomorrow", phone=False, account=VERIFIED)
    due_tomorrow(seed, s)
    tick(at(18))
    link = mails[0]["headers"]["List-Unsubscribe"].strip("<>").removeprefix(SITE)
    page = anon.get(link)
    assert page.status_code == 200 and "No more reminders by mail?" in page.get_data(as_text=True)
    assert sql.scalar("SELECT preferences->>'notify_mail' FROM users WHERE id = %s", s.user_id) is None          # a mail scanner opens links, too
    assert anon.post(link, data={"List-Unsubscribe": "One-Click"}).status_code == 200                            # without a session, as a mail program does it
    assert sql.scalar("SELECT preferences->>'notify_mail' FROM users WHERE id = %s", s.user_id) == "never"
    assert email_service.is_configured() and tick(at(18, day=1)).sent == 0
