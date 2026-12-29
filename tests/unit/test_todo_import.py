"""How the import from Microsoft To Do understands a day, a rhythm, a note and the name of a list (todo_import.py)."""
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

import pytest

import todo_import
from planner import RECURRENCE_RE
from support.microsoft_todo import day_there

NEW_YORK = ZoneInfo("America/New_York")


def due(moment, zone="UTC"):
    return {"dateTime": moment, "timeZone": zone}


# --------------------------------------------------------------------------- days
@pytest.mark.parametrize("theirs, here, day", [
    (due("2027-04-01T04:00:00.0000000"), "America/New_York", date(2027, 4, 1)),
    (due("2026-03-31T13:00:00.0000000"), "Asia/Hong_Kong", date(2026, 4, 1)),               # April 1 in Sydney. Another importer had March 31
    (due("2027-01-15T00:00:00.0000000"), "America/Los_Angeles", date(2027, 1, 15)),         # an app wrote it that doesn't know where it is
    (due("2027-01-15T00:00:00.0000000"), "Pacific/Auckland", date(2027, 1, 15)),
    (due("2027-01-15T00:00:00.0000000", "Eastern Standard Time"), "Asia/Tokyo", date(2027, 1, 15)),
    ({"dateTime": "2027-01-15T05:00:00"}, "America/New_York", date(2027, 1, 15)),
    (None, "UTC", None), ({}, "UTC", None), (due(None), "UTC", None), (due("tomorrow"), "UTC", None), (due("0001-01-01T00:00:00"), "UTC", None),
    (due("9999-12-31T23:00:00"), "America/New_York", None)])
def test_the_day_a_task_is_due(theirs, here, day):
    assert todo_import._day(theirs, ZoneInfo(here)) == day


def test_the_day_is_right_everywhere_and_all_year():
    """Also where the clocks change at midnight, so that a day begins at 1 AM."""
    days = [date(2027, 1, 1) + timedelta(days=n) for n in range(0, 365, 13)] + [date(2027, 3, 14), date(2027, 3, 28), date(2027, 4, 30), date(2027, 9, 5)]
    wrong = [(name, day) for name in available_timezones() for day in days if todo_import._day(day_there(day.isoformat(), name), ZoneInfo(name)) != day]
    assert wrong == []


@pytest.mark.parametrize("away", range(-11, 12))
def test_the_day_is_right_for_somebody_who_has_travelled(away):
    """The list is from New York, and Syllabix is set to a place up to eleven hours away."""
    for day in "2027-01-15", "2027-07-15":
        midnight = datetime.fromisoformat(day).replace(tzinfo=NEW_YORK)
        here = timezone(midnight.utcoffset() + timedelta(hours=away))
        assert todo_import._day(day_there(day, "America/New_York"), here) == date.fromisoformat(day)


# --------------------------------------------------------------------------- rhythms
@pytest.mark.parametrize("pattern, repeats", [
    ({"type": "daily", "interval": 1}, "daily"), ({"type": "daily", "interval": 2}, ""),
    ({"type": "weekly", "interval": 1, "daysOfWeek": ["friday"]}, "weekly:fri"),
    ({"type": "weekly", "interval": 1, "daysOfWeek": ["sunday", "wednesday", "monday"]}, "weekly:mon,wed,sun"),
    ({"type": "weekly", "interval": 1, "daysOfWeek": ["monday", "tuesday", "wednesday", "thursday", "friday"]}, "weekly:mon,tue,wed,thu,fri"),
    ({"type": "weekly", "interval": 2, "daysOfWeek": ["friday"]}, ""), ({"type": "weekly", "interval": 1, "daysOfWeek": []}, ""),
    ({"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 1}, ""), ({"type": "relativeYearly", "interval": 1}, "")])
def test_how_a_task_repeats(pattern, repeats):
    assert todo_import._repeats({"recurrence": {"pattern": pattern, "range": {"type": "noEnd"}}}) == repeats
    assert not repeats or RECURRENCE_RE.match(repeats)


@pytest.mark.parametrize("task", [{}, {"recurrence": None}, {"recurrence": {"pattern": None}}])
def test_a_task_that_does_not_repeat(task):
    assert todo_import._repeats(task) is None


# --------------------------------------------------------------------------- notes
@pytest.mark.parametrize("page, text", [
    ("<div>Two pages.</div><div>Double spaced.</div>", "Two pages.\nDouble spaced."),
    ("<html><head><title>Note</title><style>p { color: red }</style></head><body>\r\n<p>Bring</p>\r\n<ul>\r\n<li>pens</li>\r\n<li><p>paper</p></li></ul></body></html>", "Bring\n- pens\n- paper"),
    ("one<br>two<br/>three", "one\ntwo\nthree"), ("<div>a</div><div><br></div><div><br></div><div><br></div><div>b</div>", "a\n\nb"),
    ("Tom &amp; Jerry&nbsp;&lt;3", "Tom & Jerry <3"), ("a\n   long\n line", "a long line"),
    ('<a href="https://school.example/x">The rubric</a>, please', "The rubric (https://school.example/x), please"),
    ('<a href="https://school.example/x/">https://school.example/x</a>', "https://school.example/x"), ('<a href="https://school.example/">school.example</a>', "school.example"),
    ('<a href="mailto:ms.lee@school.example">Ms. Lee</a>', "Ms. Lee"), ('<a href="javascript:alert(1)">Click</a> <a name="x">here</a>', "Click here"),
    ("<p>never closed <b>and <i>odd</p></div></ul>", "never closed and odd"), ("<script>alert(1)</script>", ""), ("", "")])
def test_a_note_without_its_markup(page, text):
    assert todo_import._plain({"content": page, "contentType": "html"}) == text


@pytest.mark.parametrize("body, text", [
    ({"content": "a\r\n<b> & c\r\n\r\n\r\n\r\nd ", "contentType": "text"}, "a\n<b> & c\n\nd"), ({"content": None, "contentType": "text"}, ""), ({}, ""), (None, "")])
def test_a_note_that_is_only_text(body, text):
    assert todo_import._plain(body) == text


def test_a_note_as_long_as_a_book():
    assert len(todo_import._plain({"content": "<p>word</p>" * 20_000, "contentType": "html"})) == 20_000


def test_a_note_of_blanks_takes_no_longer_than_any_other():
    """It took the square of its length: minutes for 4 MB, in one piece, and nobody else got an answer meanwhile."""
    def cost(inside):
        start = time.thread_time()
        todo_import._plain({"content": f"<b>{inside}</b>" * 100_000, "contentType": "html"})
        return time.thread_time() - start
    assert cost(" ") < 3 * cost("x")


# --------------------------------------------------------------------------- lists
@pytest.mark.parametrize("name, course", [
    ("English", "English"), ("📚 English", "English"), ("👩🏽‍🔬 Lab", "Lab"), ("🇫🇷 French", "French"), ("❤️ Family", "Family"), ("english  LITERATURE", "English Literature"),
    ("🎒", "🎒"), ("(old) stuff", "(old) stuff"), ("#1 priority", "#1 priority"), ("1st period", "1st period"), ("ÉCOLE", "ÉCOLE"), ("x" * 120, "x" * 100), ("  ", None), (None, None)])
def test_the_course_of_a_list(name, course):
    assert todo_import._course({"displayName": name, "wellknownListName": "none"}, {"english literature": "English Literature"}) == course


def test_the_list_for_everything_is_no_course():
    assert todo_import._course({"displayName": "Aufgaben", "wellknownListName": "defaultList"}, {}) is None
