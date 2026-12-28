"""The planner on the landing page: a visitor types homework and gets a real plan, without an account.

    POST /try-plan      {homework, free_from, busy, off, timezone, keep?}        (the route is in app.py)

It is the app: the same reader (planner_nlp), the same scheduler (pace.plan) and the settings a new account starts with. So
whoever signs up with a plan finds the one they have seen.

Nothing is stored here and nothing is logged. With ``keep``, tasks and study blocks go into the visitor's own session cookie, and
from there into the account they make next (:func:`bring_along`).
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import crisis_recovery
import milestones
import pace
import planner
import planner_nlp
import rebalance
import settings_store
import study_hours
import throttle
import trust
from mcts_scheduler import CalendarEvent, SchedulerConfig, TaskSpec
from scheduling_data import task_deadline
from timezones import clock, clock_at, count, duration, minutes_of_day, utc_text, zone

MAX_TASKS, MAX_BUSY, MAX_OFF = 8, 4, 3
MAX_HOMEWORK, MAX_BUSY_TEXT, MAX_TITLE = 600, 200, 80      # characters
SHOWN_DAYS = 7
FREE_FROM = tuple(f"{hour}:{minute:02d}" for hour in range(12, 19) for minute in (0, 30))      # when school is over; "" for none
_MINUTE, _HOUR, _DAY = 60, 60 * 60, 24 * 60 * 60
LIMITS = ((60, _MINUTE), (600, _HOUR), (3000, _DAY))       # from one place, which may be a school with a class that tries it together
ALL = (300, _MINUTE)                                       # from everywhere: a plan takes about 10 ms of a processor, 80 at most
KEPT_MINUTES = 60                                          # then a kept plan is forgotten: the next person at this computer may be somebody else
EXAMPLE = {"free_from": "15:00", "busy": "practice mon/wed/fri 3:30-5:30"}
WEEKDAYS = range(5)

_WD = r"(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*"
_DAY_RANGE = re.compile(rf"\b({_WD})\s*(?:-|–|to)\s*({_WD})\b", re.I)
_DAY_LIST = re.compile(rf"\b({_WD}(?:\s*(?:,\s*and|,|and|&|/|\s)\s*{_WD})+)\b", re.I)
_BARE_TIMES = re.compile(r"(?<![\d:/])(\d{1,2})(:\d\d)?\s*(am|pm)?\s*(?:-|–|to|till|until)\s*(\d{1,2})(:\d\d)?\s*(am|pm)?(?![\d:/])", re.I)


@dataclass
class Asked:
    now: datetime
    settings: dict
    tasks: list             # what planner_nlp says, with "minutes" and "guessed"
    busy: list              # (title, start, end)
    off: list               # dates, in the order in which they were pressed
    problems: list


# ---------------------------------------------------------------------------
# What the visitor typed
# ---------------------------------------------------------------------------

def _lines(text, most):
    return [line.strip()[:200] for line in re.split(r"[\n;]", str(text or "")[:most]) if line.strip()]


def _days_and_times(text):
    """``practice mon wed fri 3:30-5:30`` as planner_nlp writes it: ``practice mon/wed/fri 3:30pm-5:30pm``. In this field there is always a
    time from and to, so what could mean something else in a task doesn't here."""
    keys = planner_nlp.DAY_KEYS

    def days(m):
        first, last = keys.index(m[1][:3].lower()), keys.index(m[2][:3].lower())
        return "/".join(keys[(first + n) % 7] for n in range((last - first) % 7 + 1))

    def times(m):
        start, end, before, after = int(m[1]), int(m[4]), (m[3] or "").lower(), (m[6] or "").lower()
        if not (1 <= start <= 12 and 1 <= end <= 12):
            return m[0]
        after = after or ("pm" if before == "pm" or end < 9 or end == 12 or end < start else "am")
        before = before or ("pm" if start < 7 or start == 12 or (m[6] or "").lower() == "pm" and start < end else "am")      # 7-9pm, but 10-4pm
        return f"{start}{m[2] or ''}{before}-{end}{m[5] or ''}{after}"
    text = _DAY_RANGE.sub(days, text)
    text = _DAY_LIST.sub(lambda m: "/".join(day[:3] for day in re.findall(_WD, m[1], re.I)), text)
    return _BARE_TIMES.sub(times, text)


def _homework(lines, now, usual, problems):
    out = []
    for line in lines:
        if len(out) == MAX_TASKS:
            problems.append(f"This page plans the first {MAX_TASKS}. An account has room for all of them.")
            break
        said = planner_nlp.parse(line, now.date(), now.hour * 60 + now.minute)
        title = (said["title"] or "").strip()[:MAX_TITLE]
        if said.get("mode") == "rule" or not title:
            problems.append(f"“{line[:40]}” needs a title, for example “Essay fri 2h”.")
            continue
        out.append({"title": title, "due_date": said["due_date"], "due_time": said["due_time"], "priority": said["priority"] or 2,
                    "subject": said["subject"], "minutes": min(said["estimated_minutes"] or usual, 1440), "guessed": not said["estimated_minutes"]})
    return out


def _busy(lines, now, days, problems):
    out = []
    for line in lines[:MAX_BUSY]:
        said = planner_nlp.parse(line, now.date(), 0)
        if not (said["due_time"] and said["estimated_minutes"]):
            problems.append(f"“{line[:40]}” needs a start and an end, for example “practice mon/wed 4pm-6pm”.")
            continue
        title, begins = (said["title"] or "Busy").strip()[:MAX_TITLE], minutes_of_day(said["due_time"])
        title = title[0].upper() + title[1:]
        repeats = said["recurrence"] or ""
        named = set(repeats.removeprefix("weekly:").split(",")) if repeats.startswith("weekly:") else None
        first = date.fromisoformat(said["due_date"])
        for number in range(days):
            day = now.date() + timedelta(days=number)
            if planner_nlp.DAY_KEYS[day.weekday()] in named if named else repeats == "daily" or day == first or repeats == "weekly" and day.weekday() == first.weekday():
                start = datetime.combine(day, datetime.min.time(), tzinfo=now.tzinfo) + timedelta(minutes=begins)
                out.append((title, start, start + timedelta(minutes=said["estimated_minutes"])))
    return out


def read(data, now=None):
    """What was sent, as :class:`Asked`. It understands less than everything, but never fails."""
    now = (now or datetime.now(timezone.utc)).astimezone(zone(str(data.get("timezone") or ""), timezone.utc))
    settings, problems = settings_store.defaults(), []
    free_from = str(data.get("free_from") or "")
    if free_from in FREE_FROM:
        settings["day_hours"] = {str(day): [free_from, settings["work_end"]] for day in WEEKDAYS}
    off = []
    for text in data["off"][:SHOWN_DAYS] if isinstance(data.get("off"), list) else ():
        try:
            day = date.fromisoformat(str(text))
        except ValueError:
            continue
        if day not in off and 0 <= (day - now.date()).days < SHOWN_DAYS:
            off.append(day)
    if len(off) > MAX_OFF:
        problems.append(f"This page keeps up to {MAX_OFF} days free. With an account you choose your study days.")
        del off[MAX_OFF:]
    tasks = _homework(_lines(data.get("homework"), MAX_HOMEWORK), now, settings["default_task_minutes"], problems)
    busy = _busy(_lines(_days_and_times(str(data.get("busy") or "")[:MAX_BUSY_TEXT]).replace(",", "\n"), 2 * MAX_BUSY_TEXT), now, settings["horizon_days"], problems)
    return Asked(now, settings, tasks, busy, off, problems)


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------

def _config(asked):
    s = asked.settings
    first, last, days = study_hours.widest(s)
    return SchedulerConfig(
        tz=asked.now.tzinfo, now=asked.now, horizon_days=s["horizon_days"], work_start=first, work_end=last, work_days=days,
        peak_start=minutes_of_day(s["peak_start"]), peak_end=minutes_of_day(s["peak_end"]), buffer_minutes=s["buffer_minutes"],
        block_minutes=s["block_minutes"], max_daily_minutes=s["max_daily_minutes"], iterations=60, time_budget_ms=100, seed=1,
        profiles=("recommended",))


def _all_day(day, tz):
    start = datetime.combine(day, datetime.min.time(), tzinfo=tz)
    return CalendarEvent(id=None, start=start, end=start + timedelta(days=1), is_all_day=True, title="Free")


def make(asked):
    """``(the scheduler's option, how many blocks the last day off has moved)``. A day off changes the plan that was there, as in the
    app: what isn't affected stays where it is. Only if that makes something late, a plan from scratch may be better."""
    cfg, s = _config(asked), asked.settings
    tasks = [TaskSpec(id=n, title=t["title"], remaining_minutes=t["minutes"], priority=t["priority"], course=t["subject"] or "", estimate=t["minutes"],
                      deadline=task_deadline(t["due_date"], t["due_time"], cfg.tz) if t["due_date"] else None)
             for n, t in enumerate(asked.tasks, start=1)]
    events = [CalendarEvent(id=None, start=start, end=end, title=title) for title, start, end in asked.busy]
    events += [CalendarEvent(id=study_hours.CLOSED_ID, start=start, end=end)
               for start, end in study_hours.closed(s, asked.now, cfg.horizon_days, cfg.buffer_minutes)]
    due = crisis_recovery.due_in(tasks, cfg)

    def plan(days_off, there):
        result, used = pace.plan(tasks, events + [_all_day(day, cfg.tz) for day in days_off], cfg, there)
        return crisis_recovery.missed_minutes(result.options[0], due), result.options[0], used
    blocks, moved = [], 0
    for number in range(len(asked.off) + 1):
        there = [(b["task_id"], _moment(b["start"], cfg.tz), _moment(b["end"], cfg.tz)) for b in blocks]
        best = plan(asked.off[:number], there)
        if best[0] and there:
            best = min(best, plan(asked.off[:number], ()), key=lambda p: p[0])
        known, blocks = {(b["task_id"], b["start_utc"]) for b in blocks}, best[1]["blocks"]
        moved = sum((b["task_id"], b["start_utc"]) not in known for b in blocks)
    return trust.explain_option(best[1], tasks, best[2]), moved


def _moment(text, tz):
    return datetime.fromisoformat(text).astimezone(tz)


def _summary(asked, option, moved):
    blocks = option["blocks"]
    late, left = {}, {u["task_id"]: u["minutes"] for u in option["unscheduled"] if asked.tasks[u["task_id"] - 1]["due_date"]}
    for b in blocks:
        if b["late"]:
            late[b["task_id"]] = late.get(b["task_id"], 0) + b["minutes"]
    missed = {n: late.get(n, 0) + left.get(n, 0) for n in {*late, *left}}
    if missed:
        worst = max(missed, key=missed.get)
        more = f" The same applies to {count(len(missed) - 1, 'other task')}." if len(missed) > 1 else ""
        return False, f"Not everything fits: {duration(missed[worst])} of “{asked.tasks[worst - 1]['title']}” cannot be done before the deadline.{more}"
    done = "Every deadline is met." if any(t["due_date"] for t in asked.tasks) else "Every task has a time."
    if asked.off:
        day = asked.off[-1].strftime("%A")
        return True, f"{day} is free. " + (f"{count(moved, 'study block')} moved. " if moved else "Nothing had to move. ") + done
    return True, f"{count(len(blocks), 'study block')}, {duration(sum(b['minutes'] for b in blocks))} in total. {done}"


def show(asked, option, moved):
    """What the page draws."""
    now, tz, s = asked.now, asked.now.tzinfo, asked.settings
    days = []
    for number in range(SHOWN_DAYS):
        day = now.date() + timedelta(days=number)
        opens = study_hours.windows(s, day.weekday())
        items = [{"kind": "busy", "title": title, **_span(start, end)} for title, start, end in asked.busy if start.date() == day]
        for b in option["blocks"]:
            if b["date"] == day.isoformat():
                items.append({"kind": "study", "task": b["task_id"] - 1, "title": b["title"], "late": b["late"], "why": b["why"]["facts"][-1],
                              "part": f"{b['chunk_index']} of {b['chunk_count']}" if b["chunk_count"] > 1 else "",
                              **_span(_moment(b["start"], tz), _moment(b["end"], tz))})
        days.append({"date": day.isoformat(), "name": day.strftime("%a"), "long": day.strftime("%A"), "number": day.day, "today": number == 0, "off": day in asked.off,
                     "school": opens[0][0] if s["day_hours"].get(str(day.weekday())) else None, "items": sorted(items, key=lambda i: i["from"])})
    good, words = _summary(asked, option, moved)
    until = (now.date() + timedelta(days=SHOWN_DAYS)).isoformat()
    later = sum(b["date"] >= until for b in option["blocks"])
    return {
        "tasks": [{"title": t["title"], "due": _due(t, now), "minutes": duration(t["minutes"]), "guessed": t["guessed"]} for t in asked.tasks],
        "days": days, "from": minutes_of_day(s["work_start"]), "to": minutes_of_day(s["work_end"]), "now": now.hour * 60 + now.minute,
        "blocks": len(option["blocks"]), "summary": words + (f" ({count(later, 'block')} after these seven days.)" if later else ""), "good": good,
        "problems": asked.problems,
    }


def _span(start, end):
    begins = start.hour * 60 + start.minute
    return {"from": begins, "to": begins + round((end - start).total_seconds() / 60), "time": f"{clock(start)} – {clock(end)}"}


def _due(task, now):
    if not task["due_date"]:
        return None
    day = date.fromisoformat(task["due_date"])
    ahead = (day - now.date()).days
    name = "today" if ahead == 0 else "tomorrow" if ahead == 1 else day.strftime("%a") if ahead < 7 else f"{day:%b} {day.day}"
    return name + (f" {clock_at(minutes_of_day(task['due_time'])).replace(':00', '')}" if task["due_time"] else "")


def wait():
    """0 if this visitor may have a plan now (which takes the slot), else the seconds until they may."""
    return throttle.acquire(*((f"try_plan/{seconds}", throttle.visitor(), most, seconds) for most, seconds in LIMITS), ("try_plans", "everybody", *ALL))


def example(today=None):
    """What stands in the field at first (EXAMPLE has the rest). The days are ahead for everybody, although it is already
    tomorrow here or still yesterday where some visitors live."""
    return "\n".join(" ".join(filter(None, (title, day, when, length))) for title, day, when, length in _coursework(today))


def example_rows(today=None):
    """The same for the first screen: ``[(title, due)]``."""
    return [(title, f"{day} {when.replace('pm', ' PM')}".strip()) for title, day, when, _length in _coursework(today)]


def _coursework(today):
    today = today or datetime.now(timezone.utc).date()
    return [(title, (today + timedelta(days=ahead)).strftime("%a"), when, length) for title, ahead, when, length in (
        ("Calculus problem set", 2, "8pm", "2h"), ("Chemistry lab report", 3, "11:59pm", "3h"), ("Literature reading", 4, "", "1h"), ("History essay draft", 5, "", "4h"))]


def answer_to_the_example(data):
    """Everybody who opens the page asks for the plan of the example. It is worked out once in five minutes for each time zone, so it
    needs no limit, and a whole class can open the page at once. None if something else is asked."""
    asked = {key: data.get(key) for key in EXAMPLE}
    if data.get("homework") != example() or asked != EXAMPLE or data.get("off") or data.get("keep"):
        return None
    now, here = datetime.now(timezone.utc), str(data.get("timezone") or "")
    if zone(here) is None or here.startswith(("posix/", "right/")):
        return None                                         # so there are fewer names than places in the cache
    return _example(here, now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0))


@functools.lru_cache(maxsize=1000)
def _example(zone_name, now):
    asked = read({"homework": example(now.date()), "timezone": zone_name, **EXAMPLE}, now)
    return show(asked, *make(asked))


# ---------------------------------------------------------------------------
# From the landing page into an account
# ---------------------------------------------------------------------------

def pack(asked, option):
    """The plan as it travels in the cookie: short, because browsers keep no more than 4 KB."""
    base = int(asked.now.timestamp()) // 60
    at = lambda moment: int(moment.timestamp()) // 60 - base  # noqa: E731
    return {
        "at": base, "free_from": asked.settings["day_hours"].get("0", [""])[0],
        "tasks": [[t["title"], t["due_date"], t["due_time"], t["minutes"], t["priority"], t["subject"]] for t in asked.tasks],
        "busy": [[title, *(n for name, start, end in asked.busy if name == title for n in (at(start), at(end)))] for title in dict.fromkeys(b[0] for b in asked.busy)],
        "off": [day.isoformat() for day in asked.off],
        "blocks": [[b["task_id"], at(_moment(b["start"], timezone.utc)), b["minutes"], b["chunk_index"], b["chunk_count"]] for b in option["blocks"]],
    }


def waiting(session):
    """The plan that this browser has kept, or None."""
    kept = session.get("kept_plan")
    return kept if kept and datetime.now(timezone.utc).timestamp() / 60 - kept["at"] < KEPT_MINUTES else None


def in_words(kept, new):
    """What comes along, for the page on which the account is made (``new``) or opened."""
    return count(len(kept["tasks"]), "task") + (f" and {count(len(kept['blocks']), 'study block')}" if new else "")


def bring_along(conn, user_id, kept, new):
    """Put a plan from the landing page into this account. A ``new`` one gets all of it and needs no welcome steps any more. Somebody who
    had an account already only gets the tasks: their hours and their calendar are there, and one press on “Plan my week” does the rest."""
    now, base = datetime.now(timezone.utc), datetime.fromtimestamp(kept["at"] * 60, timezone.utc)
    s = settings_store.defaults()
    ids = [planner.insert_task(conn, user_id, title=title, due_date=due_date, due_time=due_time, estimated_minutes=minutes, priority=priority,
                               subject=subject or s["default_subject"])
           for title, due_date, due_time, minutes, priority, subject in kept["tasks"]]
    milestones.reach(conn, user_id, "first_task")
    if not new:
        return
    tz = zone(conn.execute("SELECT timezone FROM users WHERE id = %s", (user_id,)).fetchone()["timezone"], timezone.utc)
    events = []
    for title, *times in kept["busy"]:
        events += [(title, base + timedelta(minutes=start), base + timedelta(minutes=end)) for start, end in zip(times[::2], times[1::2])]
    for text in kept["off"]:
        midnight = datetime.combine(date.fromisoformat(text), datetime.min.time(), tzinfo=tz)
        events.append(("Keep free", midnight + timedelta(minutes=minutes_of_day(s["work_start"])), midnight + timedelta(minutes=minutes_of_day(s["work_end"]))))
    conn.cursor().executemany("INSERT INTO events (user_id, title, start_time, end_time) VALUES (%s, %s, %s, %s)",
                              [(user_id, title, utc_text(start), utc_text(end)) for title, start, end in events if end > now])
    blocks = [{"task_id": ids[number - 1], "title": kept["tasks"][number - 1][0], "start_utc": utc_text(base + timedelta(minutes=start)),
               "end_utc": utc_text(base + timedelta(minutes=start + minutes)), "chunk_index": part, "chunk_count": parts}
              for number, start, minutes, part, parts in kept["blocks"] if base + timedelta(minutes=start) > now]
    rebalance.write_changes(conn, user_id, [(None, block) for block in blocks], "rebalance", f"Your plan from the front page: {count(len(blocks), 'study block')}")
    if kept["free_from"]:
        settings_store.store(conn, user_id, {"day_hours": {str(day): [kept["free_from"], s["work_end"]] for day in WEEKDAYS}})
    conn.execute("UPDATE users SET onboarding_completed = TRUE WHERE id = %s", (user_id,))
    milestones.reach(conn, user_id, "onboarding_completed", "skipped")
