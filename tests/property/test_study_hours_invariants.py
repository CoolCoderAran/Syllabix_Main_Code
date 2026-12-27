"""Whatever hours a student sets (days off, days with hours of their own, a time that stays free every day, any break between blocks):
the scheduler never plans outside of them, and it finds a free day if there is one."""
from datetime import datetime
from zoneinfo import ZoneInfo

from hypothesis import given
from hypothesis import strategies as st

import mcts_scheduler as m
import settings_store
import study_hours

ZONES = [ZoneInfo(name) for name in ("America/New_York", "Asia/Kolkata", "Australia/Lord_Howe")]
MORNINGS = [datetime(2027, 1, 4, 6), datetime(2027, 3, 13, 6), datetime(2027, 11, 6, 6), datetime(2027, 4, 3, 6), datetime(2027, 10, 2, 6)]


def hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


@st.composite
def spans(draw, least):
    start = draw(st.integers(0, 1438 - least))
    return hhmm(start), hhmm(draw(st.integers(start + least, 1439)))


@st.composite
def chosen(draw):
    start, end = draw(spans(30))
    rest = draw(st.one_of(st.just(("", "")), spans(15)))
    return {**settings_store.defaults(), "work_start": start, "work_end": end, "rest_start": rest[0], "rest_end": rest[1],
            "work_days": ",".join(map(str, sorted(draw(st.sets(st.integers(0, 6), min_size=1))))),
            "day_hours": {str(day): list(draw(spans(30))) for day in draw(st.sets(st.integers(0, 6), max_size=4))}}


@given(chosen(), st.sampled_from(ZONES), st.sampled_from(MORNINGS), st.sampled_from([10, 15, 45, 120]), st.lists(st.integers(15, 200), min_size=1, max_size=4))
def test_no_block_is_planned_outside_the_study_hours(settings, tz, morning, buffer, minutes):
    now = morning.replace(tzinfo=tz)
    first, last, days = study_hours.widest(settings)
    events = [m.CalendarEvent(id=study_hours.CLOSED_ID, start=a, end=b) for a, b in study_hours.closed(settings, now, 7, buffer)]
    cfg = m.SchedulerConfig(tz=tz, now=now, horizon_days=7, work_start=first, work_end=last, work_days=days, buffer_minutes=buffer, block_minutes=45,
                            iterations=20, time_budget_ms=10_000, profiles=("recommended",))
    option = m.optimize([m.TaskSpec(n, f"Task {n}", length) for n, length in enumerate(minutes, 1)], events, cfg).options[0]
    for block in option["blocks"]:
        start, end = (datetime.fromisoformat(block[key]).astimezone(tz) for key in ("start", "end"))
        begins = start.hour * 60 + start.minute
        assert any(a <= begins and begins + block["minutes"] <= b for a, b in study_hours.windows(settings, start.weekday())), (block, settings)
        assert start.date() == end.date()
    longest = max((b - a for day in range(1, 5) for a, b in study_hours.windows(settings, (now.weekday() + day) % 7)), default=0)
    if longest >= 45 + 2 * buffer + 30:                             # plenty of room on one of the next days: something is planned
        assert option["blocks"], settings
