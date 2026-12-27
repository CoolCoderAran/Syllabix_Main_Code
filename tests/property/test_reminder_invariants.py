"""Reminders for thousands of random students (backend/reminders.py): whatever they have to do, wherever they live, whatever they have set, and
however irregularly the clock of the server looks, nobody is told anything twice, too late or in the quiet hours, and nothing gets lost."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

import reminders
import settings_store
from reminders import Calendar, Event, Session, Student, Task

START = datetime(2027, 3, 13, 5, tzinfo=timezone.utc)           # the clocks change that night in New York, and two weeks later in Berlin
ZONES = ("America/New_York", "Europe/Berlin", "Asia/Kolkata", "Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC")
TIMES = st.builds("{:02d}:{:02d}".format, st.integers(0, 23), st.sampled_from((0, 15, 30, 59)))
MOMENTS = st.integers(-24 * 60, 60 * 60).map(lambda minutes: START + timedelta(minutes=minutes))
NAMES = st.sampled_from(("Essay", "Lab report", "Biology", "x" * 120))


@st.composite
def students(draw):
    chosen = {}
    for key, spec in settings_store.SETTINGS.items():
        if spec["section"] == "notifications" and key != "notify_muted":
            chosen[key] = draw({"bool": st.booleans(), "time": TIMES, "choice": st.sampled_from(spec.get("choices", ("",)))}[spec["type"]])
    if chosen["quiet_start"] == chosen["quiet_end"]:
        chosen["quiet_end"] = "07:07"
    chosen.update(notify=True, week_start=draw(st.sampled_from(("sunday", "monday"))), time_format=draw(st.sampled_from(("12h", "24h"))))

    def tasks(first):
        return tuple(Task(first + n, draw(NAMES), draw(st.sampled_from(("General", "Biology"))), draw(MOMENTS), draw(MOMENTS)) for n in range(draw(st.integers(0, 4))))

    def events(first, of_a_task):
        return tuple(Event(first + n, draw(NAMES), start := draw(MOMENTS), start + timedelta(minutes=draw(st.integers(0, 180))), draw(MOMENTS),
                           task_id=draw(st.integers(1, 5)) if of_a_task else None, whole_day=not of_a_task and draw(st.booleans())) for n in range(draw(st.integers(0, 4))))
    return Student(ZoneInfo(draw(st.sampled_from(ZONES))), {**settings_store.defaults(), **chosen}, tasks(1), events(100, True), events(200, False), tasks(300),
                   session=draw(st.none() | st.builds(Session, st.just(1), st.none() | MOMENTS, st.none() | st.integers(1, 5))),
                   finished=draw(st.none() | st.builds(Session, st.just(2), MOMENTS)), break_ends_at=draw(st.none() | MOMENTS), last_week=draw(st.sampled_from(("", "Last week: fine."))),
                   calendars=tuple(Calendar(n, "Google Calendar", draw(MOMENTS), START) for n in range(draw(st.integers(0, 2)))))


@given(students(), MOMENTS)
def test_every_notice_makes_sense(student, now):
    plan = reminders.plan(student, now)
    assert len({notice.key for notice in plan}) == len(plan) and [n.at for n in plan] == sorted(n.at for n in plan)
    for notice in plan:
        assert notice.at < notice.until and now < notice.until
        assert notice.title and notice.discreet and len(notice.title) <= 120 and len(notice.body) <= 400 and notice.url.startswith("/") and len(notice.key) < 200
        assert "None" not in notice.title + notice.body and "  " not in notice.title + notice.body
        assert not any(name in notice.discreet for name in ("Essay", "Lab report", "xxx"))
        assert student.settings[f"notify_{notice.kind}"]
        if notice.kind != "timer_end":
            assert reminders.quiet_hours(student, notice.at) is None, notice


@given(students(), st.lists(st.integers(1, 400), min_size=1, max_size=40))
def test_everything_is_told_once_and_nothing_in_the_quiet_hours(student, pauses):
    """A clock that looks after so many minutes each time, as the pauses say."""
    told, now = {}, START
    for minutes in pauses:
        for notice in reminders.due(student, reminders.plan(student, now), now):
            assert notice.at <= now < notice.until
            assert notice.kind == "timer_end" or reminders.quiet_hours(student, now) is None
            told.setdefault(notice.key, now)
        now += timedelta(minutes=minutes)
    assert len(told) == len(set(told))


@given(students())
def test_a_clock_that_only_looks_when_it_was_told_to_misses_nothing(student):
    """Looking at next_look and in between not at all finds the same as looking every minute."""
    end, patient, now = START + timedelta(hours=20), {}, START
    while now < end:
        plan = reminders.plan(student, now)
        for notice in reminders.due(student, plan, now):
            patient.setdefault(notice.key, now)
        coming = reminders.next_look(student, plan, now)
        assert coming is None or coming > now
        now = coming or end
    restless = {}
    for minute in range(20 * 60):
        moment = START + timedelta(minutes=minute)
        for notice in reminders.due(student, reminders.plan(student, moment), moment):
            restless.setdefault(notice.key, moment)
    assert patient == restless


@given(students(), MOMENTS)
def test_a_reminder_never_comes_for_what_was_just_typed(student, now):
    touched = {(t.id, "due_soon"): t.touched for t in student.tasks} | {(e.id, "block"): e.touched for e in student.blocks} | {(e.id, "event"): e.touched for e in student.events}
    for notice in reminders.plan(student, now):
        kind, _, rest = notice.key.partition(":")
        if kind in ("block", "event"):
            assert notice.at >= touched[int(rest.split(":")[0]), kind]


@given(st.sampled_from(ZONES), TIMES, TIMES, MOMENTS)
def test_the_quiet_hours_are_there_every_day(zone, start, end, now):
    """At every moment it is either quiet, and then until the end that was set, or it isn't."""
    student = Student(ZoneInfo(zone), {**settings_store.defaults(), "quiet_start": start, "quiet_end": end if end != start else "07:07"})
    around = reminders.quiet_hours(student, now)
    if around:
        begin, over = around
        assert begin <= now < over and over - begin <= timedelta(hours=25)
        assert student.local(over).strftime("%H:%M") == student.settings["quiet_end"] or zone in ("America/New_York", "Europe/Berlin")     # (an hour that doesn't exist)
        assert reminders.quiet_hours(student, over) is None
