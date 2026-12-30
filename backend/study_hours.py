"""When study blocks may be planned: the one answer for every page, every plan and Syllabix AI.

The settings know the usual hours, the days without study, days with hours of their own and a time that stays free every day.
:func:`windows` makes the hours of one day out of them.

The scheduler only knows the same hours for all days. So it gets the widest ones, and what is closed on some days as something on
the calendar (:func:`closed`). If all days are alike there is nothing of that, and it gets exactly what it always got.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from timezones import clock_at, minutes_of_day

DAY = 1440
CLOSED_ID = -900_002            # the event id of closed hours. They aren't on the student's calendar, so rules don't see them (symbolic_policy)
FREE_FROM = tuple(f"{hour}:{minute:02d}" for hour in range(12, 19) for minute in (0, 30))      # when school is over; "" for none
AFTER_SCHOOL = "15:00"          # what is chosen at first where a student is asked for it
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def after_school(free_from, end):
    """The setting ``day_hours`` of somebody who is free from then on weekdays. "": no school, every day has the usual hours."""
    return {str(day): [free_from, end] for day in range(5)} if free_from else {}


def windows(settings, weekday):
    """``[(from, to)]`` in minutes since midnight, for a weekday (Monday = 0). Empty on a day without study."""
    if str(weekday) not in settings["work_days"].split(","):
        return []
    start, end = map(minutes_of_day, settings["day_hours"].get(str(weekday)) or (settings["work_start"], settings["work_end"]))
    if not settings["rest_start"]:
        return [(start, end)]
    rest_start, rest_end = minutes_of_day(settings["rest_start"]), minutes_of_day(settings["rest_end"])
    return [(a, b) for a, b in ((start, min(end, rest_start)), (max(start, rest_end), end)) if a < b]


def widest(settings):
    """``(from, to, days)``: the earliest start, the latest end, and the weekdays with any hours at all."""
    week = {day: windows(settings, day) for day in range(7)}
    days = tuple(day for day in week if week[day])
    if not days:                                        # the free time takes all of it
        return minutes_of_day(settings["work_start"]), minutes_of_day(settings["work_end"]), ()
    return min(week[day][0][0] for day in days), max(week[day][-1][1] for day in days), days


def closed(settings, now, days, buffer):
    """``[(start, end)]``: what is closed on the next ``days`` although :func:`widest` has it. The scheduler keeps ``buffer`` minutes
    free around everything, so each is that much shorter at both ends."""
    first, last, _days = widest(settings)
    out, midnight = [], now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    for number in range(days):
        day = midnight + timedelta(days=number)
        hours = windows(settings, day.weekday())
        if not hours:
            continue                                    # the scheduler leaves this weekday out
        edges = [0, *(minute for window in hours for minute in window), DAY]
        for start, end in zip(edges[::2], edges[1::2]):
            if end <= first or start >= last or start == end:
                continue
            start, end = start + buffer, end - buffer
            if start >= end:                            # shorter than the time around it: a minute in the middle closes it
                start = (start + end) // 2
                end = start + 1
            out.append((_at(day, start), _at(day, end)))
    return out


def _at(midnight, minutes):
    """By the clock on the wall, also on a day on which the clocks change."""
    return datetime.combine(midnight.date(), datetime.min.time(), tzinfo=midnight.tzinfo) + timedelta(minutes=minutes)


def in_words(settings, use_24h=False):
    """``Monday to Friday 4:00 PM – 9:00 PM, Saturday 10:00 AM – 6:00 PM, no study on Sunday``"""
    def hours(day):
        return " and ".join(f"{clock_at(a, use_24h)} – {clock_at(b, use_24h)}" for a, b in windows(settings, day))
    runs = []
    for day in range(7):
        if runs and runs[-1][1] == hours(day):
            runs[-1][0].append(day)
        else:
            runs.append(([day], hours(day)))
    if len(runs) == 1:
        return f"every day {runs[0][1]}"
    names = [DAY_NAMES[days[0]] + (f" to {DAY_NAMES[days[-1]]}" if len(days) > 1 else "") for days, _hours in runs]
    return ", ".join(f"{name} {said}" if said else f"no study on {name}" if len(days) == 1 else f"no study from {name}"
                     for name, (days, said) in zip(names, runs))
