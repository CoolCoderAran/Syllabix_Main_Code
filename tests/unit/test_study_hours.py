"""When study blocks may be planned (backend/study_hours.py): the usual hours, days off, days with hours of their own and a time that
stays free, and what the scheduler gets instead of all that."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

import mcts_scheduler as mcts
import settings_store
import study_hours

NEW_YORK = ZoneInfo("America/New_York")
MONDAY = datetime(2027, 1, 4, 7, 0, tzinfo=NEW_YORK)


def settings(**changes):
    return {**settings_store.defaults(), **changes}


AFTER_SCHOOL = settings(work_start="16:00", work_end="21:00", work_days="0,1,2,3,4,5", day_hours={"5": ["10:00", "18:00"]})


# --------------------------------------------------------------------------- the hours of a day
def test_without_any_changes_every_day_is_alike():
    assert {tuple(study_hours.windows(settings(), day)) for day in range(7)} == {((480, 1320),)}
    assert study_hours.widest(settings()) == (480, 1320, (0, 1, 2, 3, 4, 5, 6))
    assert study_hours.closed(settings(), MONDAY, 14, 15) == []                         # the scheduler gets what it always got


def test_a_day_off_has_none_and_a_day_with_its_own_hours_has_those():
    assert [study_hours.windows(AFTER_SCHOOL, day) for day in (0, 5, 6)] == [[(960, 1260)], [(600, 1080)], []]
    assert study_hours.widest(AFTER_SCHOOL) == (600, 1260, (0, 1, 2, 3, 4, 5))


def test_hours_of_their_own_mean_nothing_on_a_day_off():
    assert study_hours.windows(settings(work_days="0", day_hours={"6": ["10:00", "18:00"]}), 6) == []


@pytest.mark.parametrize("rest, left", [
    (("18:00", "19:00"), [(960, 1080), (1140, 1260)]), (("15:00", "17:00"), [(1020, 1260)]), (("20:30", "23:00"), [(960, 1230)]),
    (("07:00", "08:00"), [(960, 1260)]), (("16:00", "21:00"), []), (("12:00", "23:00"), []),
])
def test_a_free_time_every_day_is_cut_out(rest, left):
    assert study_hours.windows(settings(work_start="16:00", work_end="21:00", rest_start=rest[0], rest_end=rest[1]), 2) == left


def test_after_school_is_every_weekday_from_then_on():
    chosen = {**settings_store.defaults(), "day_hours": study_hours.after_school("15:30", "22:00")}
    assert [study_hours.windows(chosen, day) for day in range(7)] == [[(930, 1320)]] * 5 + [[(480, 1320)]] * 2
    assert study_hours.after_school("", "22:00") == {} and study_hours.AFTER_SCHOOL in study_hours.FREE_FROM


def test_a_free_time_that_leaves_nothing_leaves_no_days_either():
    assert study_hours.widest(settings(rest_start="08:00", rest_end="22:00")) == (480, 1320, ())


# --------------------------------------------------------------------------- what the scheduler makes of it
def free_hours(chosen, now=MONDAY, days=7, buffer=15):
    """The free time of each day as the scheduler sees it: ``{date: [(from, to)]}``."""
    first, last, work_days = study_hours.widest(chosen)
    events = [mcts.CalendarEvent(id=study_hours.CLOSED_ID, start=a, end=b) for a, b in study_hours.closed(chosen, now, days, buffer)]
    cfg = mcts.SchedulerConfig(tz=now.tzinfo, now=now, horizon_days=days, work_start=first, work_end=last, work_days=work_days, buffer_minutes=buffer)
    problem, day0, _now, _warnings = mcts.build_problem([], events, cfg)
    return {day0 + timedelta(days=d): [(a - d * mcts.DAY, b - d * mcts.DAY) for a, b in free] for d, free in enumerate(problem.initial_free)}


@pytest.mark.parametrize("buffer", [10, 15, 30, 60])
def test_the_scheduler_gets_exactly_the_hours_of_every_day(buffer):
    chosen = {**AFTER_SCHOOL, "rest_start": "18:00", "rest_end": "20:01"}                # longer than twice the longest break
    free = free_hours(chosen, buffer=buffer)
    assert free == {day: study_hours.windows(chosen, day.weekday()) for day in free}
    assert free[date(2027, 1, 4)] == [(960, 1080), (1201, 1260)] and free[date(2027, 1, 9)] == [(600, 1080)] and free[date(2027, 1, 10)] == []


def test_a_short_free_time_stays_free_although_the_break_around_it_is_longer():
    free = free_hours(settings(rest_start="18:00", rest_end="18:15"), buffer=60)[date(2027, 1, 5)]
    assert free == [(480, 1027), (1148, 1320)]                                            # a bit more than was asked for, never less


@pytest.mark.parametrize("now", [datetime(2027, 3, 13, 7, 0, tzinfo=NEW_YORK), datetime(2027, 11, 6, 7, 0, tzinfo=NEW_YORK)], ids=["spring", "autumn"])
def test_on_a_day_on_which_the_clocks_change_the_clock_on_the_wall_counts(now):
    sunday = now.date() + timedelta(days=1)
    free = free_hours(settings(day_hours={"6": ["10:00", "18:00"]}), now=now, days=3)
    assert free[sunday] == [(600, 1080)] and free[sunday + timedelta(days=1)] == [(480, 1320)]


# --------------------------------------------------------------------------- in words, for Syllabix AI
@pytest.mark.parametrize("chosen, use_24h, words", [
    (settings(), True, "every day 08:00 – 22:00"),
    (AFTER_SCHOOL, False, "Monday to Friday 4:00 PM – 9:00 PM, Saturday 10:00 AM – 6:00 PM, no study on Sunday"),
    (settings(work_days="1,3"), True, "no study on Monday, Tuesday 08:00 – 22:00, no study on Wednesday, Thursday 08:00 – 22:00, no study from Friday to Sunday"),
    (settings(rest_start="18:00", rest_end="19:00"), True, "every day 08:00 – 18:00 and 19:00 – 22:00"),
])
def test_in_words(chosen, use_24h, words):
    assert study_hours.in_words(chosen, use_24h) == words
