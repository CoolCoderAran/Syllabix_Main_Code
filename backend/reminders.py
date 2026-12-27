"""What a student is reminded of, when, and in which words. Pure arithmetic: ``plan`` is given a ``Student`` and a moment, and neither
reads nor writes anything (notifications.py does). There are nine kinds, each with a switch in the settings, ``notify_<kind>``:

    due_tomorrow    in the evening, what is due the next day, all in one
    due_soon        some time before a deadline
    blocks          some time before a study block
    events          some time before an event
    timer_end       when a focus session or its break is over
    morning         in the morning, what the day brings
    reviews         in the afternoon, what is worth a review before it is forgotten
    weekly          on the first day of the week, the Weekly Reset
    calendars       when a calendar has to be connected again

Every notice has a ``key`` that says what it is about, and a student gets no two with the same: it doesn't matter how often, how late or
by how many processes a moment is looked at. A deadline that is moved has another key.

Nobody is told right away what they have just typed: what was added or changed after a reminder's moment isn't part of it (``touched``).

In the quiet hours only the focus timer makes itself heard, because the student has just started it. A deadline that would be announced
in them is announced when they are over, or right before they begin if that is too late.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from itertools import chain
from typing import NamedTuple

from timezones import clock, count, minutes_of_day, utc_text, week_start

A_DAY, A_MINUTE = timedelta(days=1), timedelta(minutes=1)
STILL_NEW = timedelta(minutes=10)               # something that has begun is worth a word for so long
AFTER_THE_TIMER = timedelta(minutes=30)
MORNING = timedelta(hours=4)
LAST_MINUTES = timedelta(minutes=15)            # if there would be less time than this left, something is announced before the quiet hours instead
CALENDAR_DAYS = timedelta(days=7)
CLOSER_DEADLINE, CLOSER_START = (60, 30, 15), (10, 5, 0)        # for what was put there later than the usual reminder comes
SHORT = 70                                      # letters of a name; a phone shows about 40

URGENT = frozenset({"due_tomorrow", "due_soon", "blocks", "events", "timer_end", "morning"})        # these wake a phone that is saving power
MAILED = frozenset({"due_tomorrow", "calendars"})       # worth a mail where no device gets notifications: at most one a day


# ---------------------------------------------------------------------------
# What it is about
# ---------------------------------------------------------------------------

class Task(NamedTuple):
    id: int
    title: str
    course: str
    due: datetime               # of a review: when it is due
    touched: datetime           # when somebody last changed it


class Event(NamedTuple):
    id: int
    title: str
    start: datetime
    end: datetime
    touched: datetime
    whole_day: bool = False
    place: str = ""
    task_id: int | None = None  # of a study block
    course: str = ""


class Session(NamedTuple):
    id: int
    ends_at: datetime | None    # None while it is paused, and if it is open-ended
    task_id: int | None = None


class Calendar(NamedTuple):
    id: int
    name: str
    broken_since: datetime
    worked: datetime            # the last time: every try since then makes it break anew, and that is no news


@dataclass(frozen=True)
class Student:
    """Everything the reminders of one student are made of, as it is now. ``tasks`` and all others are only what they want to hear about."""
    tz: tzinfo
    settings: dict
    tasks: tuple[Task, ...] = ()
    blocks: tuple[Event, ...] = ()
    events: tuple[Event, ...] = ()
    reviews: tuple[Task, ...] = ()
    session: Session | None = None
    finished: Session | None = None     # just now, and not before its time: the page may be quicker than the clock of the server
    break_ends_at: datetime | None = None
    last_week: str = ""         # in a few words, if the Weekly Reset has something to show and isn't done yet
    calendars: tuple[Calendar, ...] = ()

    def local(self, moment: datetime) -> datetime:
        return moment.astimezone(self.tz)

    def day(self, moment: datetime) -> date:
        return self.local(moment).date()

    def moment(self, day: date, minutes: int = 0) -> datetime:
        """So many minutes after midnight on this day of the student, in UTC."""
        return datetime.combine(day, time(*divmod(minutes, 60)), tzinfo=self.tz).astimezone(timezone.utc)

    def at(self, day: date, setting: str) -> datetime:
        return self.moment(day, minutes_of_day(self.settings[setting]))

    def clock(self, moment: datetime) -> str:
        return clock(self.local(moment), self.settings["time_format"] == "24h")

    def days(self, now: datetime) -> tuple[date, date]:
        """Today and tomorrow: nothing further ahead matters yet."""
        return self.day(now), self.day(now) + A_DAY


class Notice(NamedTuple):
    kind: str
    key: str
    at: datetime                # from then on it is worth telling
    until: datetime             # and from then on not any more
    title: str
    body: str
    discreet: str               # the title without any names
    url: str
    lines: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------

def quiet_hours(student: Student, moment: datetime) -> tuple[datetime, datetime] | None:
    """When the quiet hours around this moment begin and end, or None if it isn't in them."""
    if not student.settings["quiet_hours"]:
        return None
    overnight = minutes_of_day(student.settings["quiet_end"]) <= minutes_of_day(student.settings["quiet_start"])
    for day in (student.day(moment) - A_DAY, student.day(moment)):
        begin, end = student.at(day, "quiet_start"), student.at(day + A_DAY if overnight else day, "quiet_end")
        if begin <= moment < end:
            return begin, end
    return None


def _audible(student: Student, at: datetime, latest: datetime, *, or_earlier: bool = True) -> datetime | None:
    """The same moment, or, if it is in the quiet hours, when they are over. If that is later than ``latest``: right before they begin,
    or never."""
    around = quiet_hours(student, at)
    if around is None:
        return at
    begin, end = around
    if end <= latest:
        return end
    return begin - A_MINUTE if or_earlier else None


def _daily(student: Student, day: date, setting: str, until: datetime) -> datetime | None:
    """When to say on this day what is said once a day. None if the quiet hours leave no time for it."""
    at = _audible(student, student.at(day, setting), until - LAST_MINUTES)
    return at if student.day(at) == day else None


def _before(student: Student, start: datetime, minutes: int, closer: tuple[int, ...], touched: datetime, latest: datetime,
            *, or_earlier: bool) -> datetime | None:
    """So many minutes before ``start``. What was only put there after that (``touched``) is announced closer to it, and what was put there
    at the last moment not at all: the student has just had it in their hands."""
    for ahead in (minutes, *(step for step in closer if step < minutes)):
        at = _audible(student, start - ahead * A_MINUTE, latest, or_earlier=or_earlier)
        if at is not None and at >= touched:
            return at
    return None


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def _short(name: str) -> str:
    return name if len(name) <= SHORT else name[:SHORT].rsplit(" ", 1)[0].rstrip(" ,.;:–-") + "…"


def _names(items) -> str:
    """"Essay", "Essay and Lab report", "Essay, Lab report and 3 more"."""
    names = [_short(item.title) for item in items]
    if len(names) > 3:
        names[2:] = [f"{len(names) - 2} more"]
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


def _course(name: str) -> str:
    return "" if name in ("", "General") else name


def _facts(*facts: str) -> str:
    return " · ".join(filter(None, facts))


def _any_time(student: Student, due: datetime) -> bool:
    """11:59 PM is what no time means."""
    return (student.local(due).hour, student.local(due).minute) == (23, 59)


def _planned_for(student: Student, task: Task, now: datetime) -> str:
    """When there is time for it, if there is."""
    block = min((b for b in student.blocks if b.task_id == task.id and now < b.end and b.start < task.due), key=lambda b: b.start, default=None)
    if block is None:
        return ""
    return f"planned for {'today' if student.day(block.start) <= student.day(now) else 'tomorrow'} at {student.clock(block.start)}"


def _tasks_url(tasks) -> str:
    return f"/planner?task={tasks[0].id}" if len(tasks) == 1 else "/planner"


def _line(student: Student, task: Task) -> str:
    return _facts(task.title, _course(task.course), "" if _any_time(student, task.due) else f"by {student.clock(task.due)}")


# ---------------------------------------------------------------------------
# The kinds
# ---------------------------------------------------------------------------

def _due_tomorrow(student, now):
    for day in student.days(now):
        midnight = student.moment(day + A_DAY)
        at = _daily(student, day, "due_tomorrow_at", midnight)
        tasks = sorted((t for t in student.tasks if at and student.day(t.due) == day + A_DAY and t.touched <= at), key=lambda t: t.due)
        if not tasks:
            continue
        many, first = len(tasks) > 1, tasks[0]
        yield Notice(
            "due_tomorrow", f"due_tomorrow:{day + A_DAY}", at, midnight,
            f"{count(len(tasks), 'thing')} are due tomorrow" if many else f"Due tomorrow: {_short(first.title)}",
            _names(tasks) if many else _facts(_line(student, first._replace(title="")), _planned_for(student, first, max(now, at))),
            f"{count(len(tasks), 'thing')} are due tomorrow" if many else "Something is due tomorrow",
            _tasks_url(tasks), tuple(_line(student, t) for t in tasks))


def _due_soon(student, now):
    together = {}
    for task in student.tasks:
        together.setdefault(task.due, []).append(task)
    for due, tasks in together.items():             # one for all that is due at the same moment
        times = [_before(student, due, int(student.settings["due_soon_minutes"]), CLOSER_DEADLINE, task.touched, due - LAST_MINUTES, or_earlier=True)
                 for task in tasks]
        at = min(filter(None, times), default=None)
        if at is None:
            continue
        when = ("tomorrow " if student.day(due) > student.day(max(now, at)) else "") + "at " + student.clock(due)
        many = len(tasks) > 1
        yield Notice(
            "due_soon", f"due_soon:{utc_text(due)}", at, due,
            f"{count(len(tasks), 'thing')} are due {when}" if many else f"Due {when}: {_short(tasks[0].title)}",
            _names(tasks) if many else _facts(_course(tasks[0].course), _planned_for(student, tasks[0], max(now, at))),
            f"{count(len(tasks), 'thing')} are due {when}" if many else f"Something is due {when}",
            _tasks_url(tasks))


def _start(student, event, setting):
    return _before(student, event.start, int(student.settings[setting]), CLOSER_START, event.touched, event.start, or_earlier=False)


def _blocks(student, now):
    for block in student.blocks:
        at = _start(student, block, "blocks_minutes")
        if at is None or (student.session and student.session.task_id == block.task_id):       # they are at it already
            continue
        when = student.clock(block.start)
        yield Notice("blocks", f"block:{block.id}:{utc_text(block.start)}", at, min(block.end, block.start + STILL_NEW),
                     f"At {when}: {_short(block.title)}", _facts(f"Study block until {student.clock(block.end)}", _course(block.course)),
                     f"Study block at {when}", f"/focus?task_id={block.task_id}")


def _events(student, now):
    seen = set()
    for event in sorted(student.events, key=lambda e: e.id):
        same = event.title.casefold(), event.start          # in two calendars at the same time
        at = None if event.whole_day or same in seen else _start(student, event, "events_minutes")
        if at is None:
            continue
        seen.add(same)
        when = student.clock(event.start)
        yield Notice("events", f"event:{event.id}:{utc_text(event.start)}", at, max(event.start, min(event.end, event.start + STILL_NEW)) + A_MINUTE,
                     f"At {when}: {_short(event.title)}", _facts(f"Until {student.clock(event.end)}", _short(event.place)),
                     f"Event at {when}", "/calendar")


def _timer_end(student, now):                      # the same words as in static/study.js, so that one takes the place of the other
    for session in filter(None, (student.session, student.finished)):
        end = session.ends_at
        if end:
            yield Notice("timer_end", f"focus:{session.id}:{utc_text(end)}", end, end + AFTER_THE_TIMER, "Focus session complete",
                         "Nice work. Time for a break.", "Focus session complete", "/focus")
    if student.break_ends_at and not student.session:
        end = student.break_ends_at
        yield Notice("timer_end", f"break:{utc_text(end)}", end, end + AFTER_THE_TIMER, "Your break is over", "Ready for the next focus session?",
                     "Your break is over", "/focus")


def _morning(student, now):
    for day in student.days(now):
        if student.settings["morning_days"] == "weekdays" and day.weekday() > 4:
            continue
        until = student.at(day, "morning_at") + MORNING
        at = _daily(student, day, "morning_at", until)
        if at is None:
            continue
        due = sorted((t for t in student.tasks if student.day(t.due) == day and t.touched <= at), key=lambda t: t.due)
        blocks, events = ([e for e in found if student.day(e.start) == day and e.touched <= at and (e.whole_day or e.start >= at)]
                          for found in (student.blocks, student.events))
        if not (due or blocks or events):
            continue
        number = ", ".join(filter(None, (count(len(due), "deadline") if due else "", count(len(blocks), "study block") if blocks else "",
                                         count(len(events), "event") if events else "")))
        first = min((e for e in (*blocks, *events) if not e.whole_day), key=lambda e: e.start, default=None)
        whole = [e for e in events if e.whole_day]
        yield Notice(
            "morning", f"morning:{day}", at, until, f"Today: {number}",
            " ".join(filter(None, (f"Due: {_names(due)}." if due else "", f"All day: {_names(whole)}." if whole else "",
                                   f"First: {_short(first.title)} at {student.clock(first.start)}." if first else ""))),
            f"Today: {number}", "/dashboard")


def _reviews(student, now):
    for day in student.days(now):
        midnight = student.moment(day + A_DAY)
        at = _daily(student, day, "reviews_at", midnight)
        planned = {b.task_id for b in student.blocks if student.day(b.start) == day}         # there will be a reminder of its own for that
        tasks = sorted((t for t in student.reviews if at and t.due < midnight and t.touched <= at and t.id not in planned), key=lambda t: t.due)
        if not any(student.day(t.due) == day for t in tasks):                               # nothing new: once is enough
            continue
        one = len(tasks) == 1
        title = f"{count(len(tasks), 'review')} {'is' if one else 'are'} due"
        yield Notice("reviews", f"reviews:{day}", at, midnight, title, f"{_names(tasks)}: a few minutes now, and {'it sticks' if one else 'they stick'}.",
                     title, _tasks_url(tasks))


def _weekly(student, now):
    for day in student.days(now):
        if day != week_start(day, student.settings["week_start"]):
            continue
        midnight = student.moment(day + A_DAY)
        at = _daily(student, day, "weekly_at", midnight)
        if at and (student.last_week or at > now):      # (what there is to see is only known then)
            yield Notice("weekly", f"weekly:{day}", at, midnight, "A minute for your Weekly Reset", student.last_week, "A minute for your Weekly Reset",
                         "/weekly-reset")


def _calendars(student, now):
    for calendar in student.calendars:
        until = calendar.broken_since + CALENDAR_DAYS
        yield Notice("calendars", f"calendar:{calendar.id}:{utc_text(calendar.worked)}", _audible(student, calendar.broken_since, until - LAST_MINUTES), until,
                     f"{_short(calendar.name)} needs you", "Syllabix can’t see changes there any more. Connect it again to fix that.",
                     "A calendar needs you", "/calendar?calendars=1")


KINDS = {"due_tomorrow": _due_tomorrow, "due_soon": _due_soon, "blocks": _blocks, "events": _events, "timer_end": _timer_end,
         "morning": _morning, "reviews": _reviews, "weekly": _weekly, "calendars": _calendars}


# ---------------------------------------------------------------------------
# All together
# ---------------------------------------------------------------------------

def plan(student: Student, now: datetime) -> list[Notice]:
    """Everything there is to tell from now until about tomorrow, the earliest first."""
    if not student.settings["notify"]:
        return []
    wanted = (find(student, now) for kind, find in KINDS.items() if student.settings[f"notify_{kind}"])
    return sorted((notice for notice in chain.from_iterable(wanted) if notice.until > now), key=lambda notice: notice.at)


def _waits(student: Student, notice: Notice, now: datetime) -> bool:
    """For the end of the quiet hours: it should have come before them, and nobody has looked in time."""
    return notice.kind != "timer_end" and quiet_hours(student, now) is not None


def due(student: Student, notices: list[Notice], now: datetime) -> list[Notice]:
    """What there is to tell right now."""
    return [notice for notice in notices if notice.at <= now and not _waits(student, notice, now)]


def next_look(student: Student, notices: list[Notice], now: datetime) -> datetime | None:
    """The next moment that brings something, as far as anybody can tell today."""
    moments = [notice.at for notice in notices if notice.at > now]
    if any(notice.at <= now and _waits(student, notice, now) for notice in notices):
        moments.append(quiet_hours(student, now)[1])
    return min(moments, default=None)
