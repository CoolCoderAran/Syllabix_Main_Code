"""What a student is reminded of, when, and in which words (backend/reminders.py). Monday is January 4, 2027, in New York."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import reminders
import settings_store
from reminders import Calendar, Event, Session, Student, Task

NY = ZoneInfo("America/New_York")
MONDAY = date(2027, 1, 4)
LONG_AGO = datetime(2026, 12, 1, tzinfo=timezone.utc)


def at(hour, minute=0, day=0, tz=NY):
    """That time of the day (Monday, or so many days later) where the student lives."""
    return datetime(MONDAY.year, MONDAY.month, MONDAY.day, hour, minute, tzinfo=tz).astimezone(timezone.utc) + timedelta(days=day)


def student(*kinds, tz=NY, touched=LONG_AGO, tasks=(), blocks=(), events=(), reviews=(), **more):
    """With names of kinds only those are on. ``tasks``: (title, due) or (title, due, course) or whole ones; ``blocks``, ``events``: (title, start, minutes)."""
    fields = {name: more.pop(name) for name in ("session", "finished", "break_ends_at", "last_week", "calendars") if name in more}
    settings = settings_store.defaults()
    if kinds:
        settings.update({f"notify_{kind}": kind in kinds for kind in reminders.KINDS})
    settings.update(more)

    def task(n, given):
        title, due, *rest = given
        return Task(n, title, *(rest or ["General"]), due, touched)

    def event(n, given, task_id):
        title, start, minutes, *rest = given
        return Event(n, title, start, start + timedelta(minutes=minutes), touched, task_id=task_id, **(rest[0] if rest else {}))
    return Student(tz, settings, tuple(t if isinstance(t, Task) else task(n, t) for n, t in enumerate(tasks, 1)),
                   tuple(b if isinstance(b, Event) else event(n, b, n) for n, b in enumerate(blocks, 1)),
                   tuple(e if isinstance(e, Event) else event(n, e, None) for n, e in enumerate(events, 100)),
                   tuple(r if isinstance(r, Task) else task(n, r) for n, r in enumerate(reviews, 50)), **fields)


def told(who, now):
    """What there is to tell at this moment: (title, body)."""
    return [(n.title, n.body) for n in reminders.due(who, reminders.plan(who, now), now)]


def times(who, now):
    """When something comes, on the student's clock."""
    return [who.local(n.at).strftime("%a %H:%M") for n in reminders.plan(who, now)]


# --------------------------------------------------------------------------- all of them
def test_every_kind_has_a_switch_that_is_on_at_first():
    switches = {key.removeprefix("notify_") for key, spec in settings_store.SETTINGS.items() if key.startswith("notify_") and spec["type"] == "bool"}
    assert switches - {"connected", "details", "sound"} == set(reminders.KINDS)
    assert all(settings_store.SETTINGS[f"notify_{kind}"]["default"] is True for kind in reminders.KINDS) and settings_store.SETTINGS["notify"]["default"] is True
    assert reminders.URGENT < set(reminders.KINDS) and reminders.MAILED < set(reminders.KINDS)


def everything():
    return dict(tasks=[("Essay", at(17, day=0)), ("Lab report", at(23, 59, day=1))], blocks=[("Essay", at(16), 50)], events=[("Biology", at(14), 50)],
                reviews=[("Vocabulary", at(9))], session=Session(5, at(12, 30)), last_week="Last week: 3 tasks done.",
                calendars=[Calendar(1, "Google Calendar", at(12), LONG_AGO)])


def test_one_switch_turns_everything_off_and_every_kind_has_its_own():
    assert reminders.plan(student(notify=False, **everything()), at(0)) == []
    for kind in reminders.KINDS:
        found = {n.kind for n in reminders.plan(student(**{f"notify_{kind}": False}, **everything()), at(0))}
        assert kind not in found and len(found) >= 6
        assert {n.kind for n in reminders.plan(student(kind, **everything()), at(0))} <= {kind}


def test_somebody_with_nothing_to_do_hears_nothing():
    assert reminders.plan(student(), at(0)) == [] and reminders.next_look(student(), [], at(0)) is None


def test_the_earliest_comes_first_and_the_next_look_is_the_next_moment():
    who = student("blocks", "events", blocks=[("Essay", at(16), 50)], events=[("Biology", at(14), 50)])
    plan = reminders.plan(who, at(8))
    assert [n.kind for n in plan] == ["events", "blocks"] and reminders.next_look(who, plan, at(8)) == at(13, 45)
    plan = reminders.plan(who, at(13, 45))
    assert [n.kind for n in reminders.due(who, plan, at(13, 45))] == ["events"] and reminders.next_look(who, plan, at(13, 45)) == at(15, 50)


# --------------------------------------------------------------------------- due tomorrow
def test_due_tomorrow_comes_in_the_evening():
    who = student("due_tomorrow", tasks=[("Essay outline", at(15, day=1), "History"), ("Not yet", at(15, day=2)), ("Today", at(15))])
    assert told(who, at(17, 59)) == []
    assert told(who, at(18)) == [("Due tomorrow: Essay outline", "History · by 3:00 PM")]
    [notice] = reminders.due(who, reminders.plan(who, at(18)), at(18))
    assert (notice.key, notice.until, notice.url, notice.lines) == ("due_tomorrow:2027-01-05", at(0, day=1), "/planner?task=1", ("Essay outline · History · by 3:00 PM",))


def test_several_are_one_message():
    tasks = [("Essay", at(23, 59, day=1), "History"), ("Lab report", at(12, day=1), "Biology"), ("Quiz", at(9, day=1), "General"), ("Poster", at(23, 59, day=1))]
    who = student("due_tomorrow", tasks=tasks[:2])
    assert told(who, at(18)) == [("2 things are due tomorrow", "Lab report and Essay")]             # the one that is due first comes first
    assert told(student("due_tomorrow", tasks=tasks[:3]), at(18)) == [("3 things are due tomorrow", "Quiz, Lab report and Essay")]
    who = student("due_tomorrow", tasks=tasks)
    [notice] = reminders.plan(who, at(18))[:1]
    assert (notice.title, notice.body, notice.url) == ("4 things are due tomorrow", "Quiz, Lab report and 2 more", "/planner")
    assert notice.lines == ("Quiz · by 9:00 AM", "Lab report · Biology · by 12:00 PM", "Essay · History", "Poster")


def test_the_time_is_the_students_and_so_is_the_clock():
    who = student("due_tomorrow", tasks=[("Essay", at(15, day=1))], due_tomorrow_at="20:30", time_format="24h")
    assert told(who, at(20, 29)) == [] and told(who, at(20, 30)) == [("Due tomorrow: Essay", "by 15:00")]


def test_it_says_when_there_is_time_for_it():
    who = student("due_tomorrow", tasks=[("Essay", at(23, 59, day=1), "History")], blocks=[("Essay", at(20), 50), ("Essay", at(16, day=1), 50)])
    assert told(who, at(18)) == [("Due tomorrow: Essay", "History · planned for today at 8:00 PM")]
    blocks = [Event(n, "Essay", at(hour, day=day), at(hour + 1, day=day), LONG_AGO, task_id=1) for n, (hour, day) in enumerate(((15, 0), (16, 1)))]
    who = student("due_tomorrow", tasks=[("Essay", at(23, 59, day=1), "History")], blocks=blocks)
    assert told(who, at(18)) == [("Due tomorrow: Essay", "History · planned for tomorrow at 4:00 PM")]          # (the one at three is over)


def test_what_was_only_added_after_it_came_is_no_news():
    late = Task(1, "Essay", "General", at(23, 59, day=1), touched=at(18, 30))
    assert told(student("due_tomorrow", tasks=[late]), at(18, 31)) == []
    assert told(student("due_tomorrow", tasks=[late._replace(touched=at(18))]), at(18, 31)) == [("Due tomorrow: Essay", "")]


def test_a_server_that_was_away_tells_it_later_but_not_the_next_day():
    who = student("due_tomorrow", tasks=[("Essay", at(23, 59, day=1))], quiet_hours=False)
    assert told(who, at(23, 30)) == [("Due tomorrow: Essay", "")] and told(who, at(0, day=1)) == []


# --------------------------------------------------------------------------- deadlines
@pytest.mark.parametrize("minutes, hour, minute", [("30", 16, 30), ("60", 16, 0), ("120", 15, 0), ("360", 11, 0)])
def test_a_deadline_is_announced_as_long_before_as_the_student_likes(minutes, hour, minute):
    who = student("due_soon", tasks=[("Lab report", at(17), "Biology")], due_soon_minutes=minutes)
    assert told(who, at(hour, minute) - timedelta(minutes=1)) == []
    assert told(who, at(hour, minute)) == [("Due at 5:00 PM: Lab report", "Biology")]
    assert told(who, at(17)) == []                              # it's over


def test_a_day_before():
    who = student("due_soon", tasks=[("Lab report", at(17, day=1), "Biology")], due_soon_minutes="1440")
    assert told(who, at(17)) == [("Due tomorrow at 5:00 PM: Lab report", "Biology")]


def test_what_is_due_together_is_announced_together():
    who = student("due_soon", tasks=[("Lab report", at(17)), ("Essay", at(17)), ("Quiz", at(18))])
    assert told(who, at(15)) == [("2 things are due at 5:00 PM", "Lab report and Essay")]
    assert told(who, at(16)) == [("2 things are due at 5:00 PM", "Lab report and Essay"), ("Due at 6:00 PM: Quiz", "")]


def test_a_deadline_without_a_time_is_the_day():
    """11:59 PM is what no time means, and nobody has ever said it to Syllabix."""
    who = student("due_soon", tasks=[("Essay", at(23, 59, day=1), "History")], due_soon_minutes="1440", quiet_hours=False)
    [notice] = reminders.plan(who, at(23, 59))
    assert (notice.title, notice.body, notice.discreet) == ("Due tomorrow: Essay", "History", "Something is due tomorrow")
    who = student("due_soon", tasks=[("Essay", at(23, 59)), ("Quiz", at(23, 59))], due_soon_minutes="180")
    [notice] = reminders.plan(who, at(21))
    assert (notice.title, notice.body, notice.discreet) == ("2 things are due today", "Essay and Quiz", "2 things are due today")


def test_midnight_is_announced_before_the_quiet_hours():
    who = student("due_soon", tasks=[("Essay", at(23, 59))], due_soon_minutes="60")                 # 10:59 PM would be in them
    assert times(who, at(12)) == ["Mon 21:59"] and told(who, at(21, 59)) == [("Due today: Essay", "")]
    assert told(who, at(22, 10)) == []                          # nobody has looked in time. It stays quiet all the same
    assert times(student("due_soon", tasks=[("Essay", at(23, 59))], due_soon_minutes="60", quiet_hours=False), at(12)) == ["Mon 22:59"]


def test_a_deadline_in_the_morning_is_announced_when_the_quiet_hours_are_over():
    assert times(student("due_soon", tasks=[("Essay", at(8, day=1))]), at(12)) == ["Tue 07:00"]
    assert times(student("due_soon", tasks=[("Essay", at(7, 10, day=1))]), at(12)) == ["Mon 21:59"]     # ten minutes would be too late
    assert told(student("due_soon", tasks=[("Essay", at(7, 10, day=1))]), at(21, 59)) == [("Due tomorrow at 7:10 AM: Essay", "")]


@pytest.mark.parametrize("added, comes", [((14, 0), "Mon 15:00"), ((15, 30), "Mon 16:00"), ((16, 10), "Mon 16:30"), ((16, 40), "Mon 16:45")])
def test_what_is_added_shortly_before_is_announced_closer_to_it(added, comes):
    who = student("due_soon", tasks=[Task(1, "Form", "General", at(17), touched=at(*added))])
    assert times(who, at(*added)) == [comes]


def test_what_is_added_at_the_last_minute_is_not():
    who = student("due_soon", tasks=[Task(1, "Form", "General", at(17), touched=at(16, 50))])
    assert reminders.plan(who, at(16, 50)) == []


def test_a_deadline_that_is_moved_is_another_one():
    before, after = (reminders.plan(student("due_soon", tasks=[("Essay", at(hour))]), at(12))[0].key for hour in (17, 18))
    assert before != after


# --------------------------------------------------------------------------- study blocks and events
def test_a_study_block():
    who = student("blocks", blocks=[("Essay", at(16), 50, {"course": "History"})])
    assert told(who, at(15, 49)) == [] and told(who, at(15, 50)) == [("At 4:00 PM: Essay", "Study block until 4:50 PM · History")]
    [notice] = reminders.plan(who, at(12))
    assert notice.url == "/focus?task_id=1" and notice.discreet == "Study block at 4:00 PM"
    assert told(who, at(16, 9)) and not told(who, at(16, 10))                                       # they have begun by now, or won't


def test_nobody_is_called_to_the_task_they_are_working_on():
    blocks = [("Essay", at(16), 50), ("Lab report", at(16), 50)]
    who = student("blocks", blocks=blocks, session=Session(9, at(16, 30), task_id=1))
    assert told(who, at(15, 50)) == [("At 4:00 PM: Lab report", "Study block until 4:50 PM")]


def test_an_event():
    who = student("events", events=[("Biology", at(9), 50, {"place": "Room 204"}), ("Reading week", at(0), 1440, {"whole_day": True})])
    assert told(who, at(8, 44)) == [] and told(who, at(8, 45)) == [("At 9:00 AM: Biology", "Until 9:50 AM · Room 204")]
    [notice] = reminders.plan(who, at(8))
    assert notice.url == "/calendar" and notice.discreet == "Event at 9:00 AM"


def test_a_whole_day_does_not_begin_at_midnight():
    assert reminders.plan(student("events", quiet_hours=False, events=[("Reading week", at(0), 1440, {"whole_day": True})]), at(0) - timedelta(hours=1)) == []


@pytest.mark.parametrize("setting, minutes, comes", [("blocks_minutes", "0", "Mon 16:00"), ("blocks_minutes", "30", "Mon 15:30")])
def test_the_time_before_a_block_is_the_students(setting, minutes, comes):
    assert times(student("blocks", blocks=[("Essay", at(16), 50)], **{setting: minutes}), at(12)) == [comes]
    other = setting.replace("blocks", "events")
    assert times(student("events", events=[("Biology", at(16), 50)], **{other: minutes}), at(12)) == [comes]


def test_the_same_event_in_two_calendars_is_said_once():
    who = student("events", events=[("Biology", at(9), 50), ("biology", at(9), 50), ("Chess club", at(9), 50)])
    assert [title for title, _ in told(who, at(8, 45))] == ["At 9:00 AM: Biology", "At 9:00 AM: Chess club"]
    late = Event(1, "Biology", at(9), at(10), touched=at(8, 59, day=0) + timedelta(seconds=30))        # this one has just been synced: then the other one counts
    who = student("events", events=[late, Event(2, "Biology", at(9), at(10), LONG_AGO)])
    assert [n.key for n in reminders.plan(who, at(8))][0].startswith("event:")


def test_what_begins_in_the_quiet_hours_is_not_announced_hours_before():
    assert reminders.plan(student("events", events=[("Swimming", at(6, day=1), 60)]), at(12)) == []
    assert times(student("events", events=[("Swimming", at(7, 10, day=1), 60)]), at(12)) == ["Tue 07:00"]        # it would have been 6:55
    assert times(student("events", events=[("Swimming", at(7, day=1), 60)]), at(12)) == ["Tue 07:00"]
    assert reminders.plan(student("blocks", blocks=[("Essay", at(23), 50)]), at(12)) == []


@pytest.mark.parametrize("added, comes", [((12, 47), "Mon 12:50"), ((12, 52), "Mon 12:55"), ((12, 57), "Mon 13:00")])
def test_an_event_in_a_few_minutes(added, comes):
    who = student("events", events=[Event(1, "Call", at(13), at(14), touched=at(*added))])
    assert times(who, at(*added)) == [comes]
    assert reminders.plan(student("events", events=[Event(1, "Call", at(13), at(14), touched=at(13, 5))]), at(13, 5)) == []


def test_an_event_without_a_length():
    who = student("events", events=[("Bell", at(13), 0)], events_minutes="0")
    assert told(who, at(13)) == [("At 1:00 PM: Bell", "Until 1:00 PM")] and told(who, at(13, 1)) == []


# --------------------------------------------------------------------------- the focus timer
def test_the_end_of_a_session_comes_at_any_hour():
    who = student("timer_end", session=Session(7, at(23, 30)))
    assert told(who, at(23, 29)) == [] and told(who, at(23, 30)) == [("Focus session complete", "Nice work. Time for a break.")]
    assert reminders.next_look(who, reminders.plan(who, at(23)), at(23)) == at(23, 30)
    assert told(who, at(0, 1, day=1)) == []                                                          # half an hour later it's no news


def test_a_session_that_is_paused_or_open_has_no_end():
    assert reminders.plan(student("timer_end", session=Session(7, None)), at(12)) == []


def test_longer_means_another_end():
    first, second = (reminders.plan(student("timer_end", session=Session(7, at(12, m))), at(12))[0].key for m in (25, 30))
    assert first != second


def test_a_page_that_was_quicker_than_the_server_does_not_keep_the_phone_from_ringing():
    who = student("timer_end", finished=Session(7, at(12, 25)))
    assert told(who, at(12, 25)) == [("Focus session complete", "Nice work. Time for a break.")]


def test_the_end_of_a_break():
    assert told(student("timer_end", break_ends_at=at(12, 30)), at(12, 30)) == [("Your break is over", "Ready for the next focus session?")]
    assert reminders.plan(student("timer_end", break_ends_at=at(12, 30), session=Session(8, None)), at(12, 20)) == []       # they have gone on already


# --------------------------------------------------------------------------- the day, reviews, the week, calendars
def test_the_morning():
    who = student("morning", tasks=[("Essay", at(17), "History"), ("Lab report", at(23, 59))], blocks=[("Essay", at(16), 50)],
                  events=[("Biology", at(9), 50), ("Field trip", at(0), 1440, {"whole_day": True}), ("Breakfast", at(7), 20)])
    assert told(who, at(7, 29)) == []
    assert told(who, at(7, 30)) == [("Today: 2 deadlines, 1 study block, 2 events", "Due: Essay and Lab report. All day: Field trip. First: Biology at 9:00 AM.")]
    assert told(who, at(11, 29)) and told(who, at(11, 30)) == []
    assert reminders.plan(student("morning", tasks=[("Essay", at(17, day=3))]), at(7)) == []           # nothing today: no message


def test_the_morning_with_only_one_thing():
    assert told(student("morning", tasks=[("Essay", at(17))]), at(7, 30)) == [("Today: 1 deadline", "Due: Essay.")]
    assert told(student("morning", events=[("Biology", at(9), 50)]), at(7, 30)) == [("Today: 1 event", "First: Biology at 9:00 AM.")]


def test_the_morning_does_not_repeat_what_was_added_after_it():
    """Who has added a call at 9 AM knows of it at 9 AM."""
    fresh = dict(events=[Event(1, "Call", at(10), at(11), touched=at(9))], blocks=[Event(2, "Essay", at(16), at(17), touched=at(9), task_id=3)],
                 tasks=[Task(3, "Essay", "History", at(17), touched=at(9))])
    assert reminders.plan(student("morning", **fresh), at(9)) == []
    assert told(student("morning", events=[*fresh["events"], ("Biology", at(12), 50)]), at(9)) == [("Today: 1 event", "First: Biology at 12:00 PM.")]


def test_a_weekend_without_a_morning():
    saturday = dict(tasks=[("Essay", at(17, day=5))])
    assert told(student("morning", **saturday), at(7, 30, day=5)) and not told(student("morning", morning_days="weekdays", **saturday), at(7, 30, day=5))


def test_a_morning_in_the_quiet_hours():
    assert times(student("morning", tasks=[("Essay", at(17))], morning_at="06:00"), at(0)) == ["Mon 07:00"]
    assert times(student("morning", tasks=[("Essay", at(17))], quiet_end="12:00"), at(0)) == []          # until noon: then it isn't a morning any more


def test_reviews():
    who = student("reviews", reviews=[("Vocabulary", at(9)), ("Organs", at(20, day=-3))])
    assert told(who, at(15, 59)) == []
    assert told(who, at(16)) == [("2 reviews are due", "Organs and Vocabulary: a few minutes now, and they stick.")]
    assert told(student("reviews", reviews=[("Vocabulary", at(23))]), at(16)) == [("1 review is due", "Vocabulary: a few minutes now, and it sticks.")]
    assert reminders.plan(student("reviews", reviews=[("Organs", at(20, day=-3))]), at(12)) == []       # that was said three days ago


def test_a_review_that_was_only_just_set_up():
    assert reminders.plan(student("reviews", reviews=[Task(1, "Vocabulary", "General", at(20), touched=at(17))]), at(17, 1)) == []


def test_a_review_that_is_planned_has_a_reminder_of_its_own():
    who = student("reviews", reviews=[Task(1, "Vocabulary", "General", at(9), LONG_AGO)], blocks=[("Review: Vocabulary", at(17), 15)])
    assert reminders.plan(who, at(12)) == []


@pytest.mark.parametrize("starts, day, comes", [("monday", 0, True), ("sunday", 0, False), ("sunday", 6, True), ("monday", 6, False)])
def test_the_weekly_reset(starts, day, comes):
    who = student("weekly", last_week="Last week: 3 tasks done.", week_start=starts)
    assert told(who, at(17, day=day)) == ([("A minute for your Weekly Reset", "Last week: 3 tasks done.")] if comes else [])


def test_a_week_with_nothing_to_look_back_at():
    who = student("weekly", week_start="monday")
    assert told(who, at(17)) == []
    assert reminders.next_look(who, reminders.plan(who, at(12)), at(12)) == at(17)                        # (that is only known then)


def test_a_calendar_that_has_to_be_connected_again():
    broken = Calendar(3, "Google Calendar", broken_since=at(12), worked=at(9))
    who = student("calendars", calendars=[broken])
    assert told(who, at(12)) == [("Google Calendar needs you", "Syllabix can’t see changes there any more. Connect it again to fix that.")]
    again = student("calendars", calendars=[broken._replace(broken_since=at(15))])                        # "Sync now", and it still doesn't work
    assert reminders.plan(who, at(12))[0].key == reminders.plan(again, at(15))[0].key
    assert told(who, at(12, day=7)) == []
    assert times(student("calendars", calendars=[broken._replace(broken_since=at(23))]), at(23)) == ["Tue 07:00"]


# --------------------------------------------------------------------------- the quiet hours
@pytest.mark.parametrize("start, end, hour, minute, quiet", [
    ("22:00", "07:00", 21, 59, False), ("22:00", "07:00", 22, 0, True), ("22:00", "07:00", 0, 0, True), ("22:00", "07:00", 6, 59, True), ("22:00", "07:00", 7, 0, False),
    ("13:00", "15:00", 12, 59, False), ("13:00", "15:00", 13, 0, True), ("13:00", "15:00", 15, 0, False), ("00:00", "06:00", 23, 59, False), ("00:00", "06:00", 0, 0, True),
])
def test_when_it_is_quiet(start, end, hour, minute, quiet):
    who = student(quiet_start=start, quiet_end=end)
    around = reminders.quiet_hours(who, at(hour, minute))
    assert (around is not None) == quiet and (not quiet or around[0] <= at(hour, minute) < around[1])
    assert reminders.quiet_hours(student(quiet_start=start, quiet_end=end, quiet_hours=False), at(hour, minute)) is None


def test_what_waits_for_the_end_of_the_quiet_hours():
    """They were set at 5:40 PM, twenty minutes before the message of the evening."""
    who = student("due_tomorrow", "timer_end", tasks=[("Essay", at(23, 59, day=1))], quiet_start="17:00", quiet_end="19:00")
    assert times(who, at(12)) == ["Mon 19:00"]
    who = student("events", events=[("Biology", at(18), 120)], quiet_start="17:55", quiet_end="18:05")
    plan = reminders.plan(who, at(17, 56))
    assert reminders.due(who, plan, at(17, 56)) == [] and reminders.next_look(who, plan, at(17, 56)) == at(18, 5)
    assert reminders.due(who, reminders.plan(who, at(18, 5)), at(18, 5)) == plan


# --------------------------------------------------------------------------- words
def test_a_long_name_is_cut_where_a_word_ends():
    name = "A comparison of the causes of the two world wars, with a map, a timeline and five sources"
    who = student("due_tomorrow", tasks=[(name, at(23, 59, day=1))])
    title = told(who, at(18))[0][0]
    assert title == "Due tomorrow: A comparison of the causes of the two world wars, with a map, a…"
    assert reminders.plan(who, at(18))[0].lines == (name,)                                                 # a mail has room for it


def test_without_names_nobody_learns_what_it_is_about():
    who = student(**everything())
    said = {n.kind: n.discreet for n in reversed(reminders.plan(who, at(0)))}                              # (the first of each)
    assert said == {"due_tomorrow": "Something is due tomorrow", "due_soon": "Something is due at 5:00 PM", "blocks": "Study block at 4:00 PM", "events": "Event at 2:00 PM",
                    "timer_end": "Focus session complete", "morning": "Today: 1 deadline, 1 study block, 1 event", "reviews": "1 review is due",
                    "calendars": "A calendar needs you"}
    assert reminders.plan(student("weekly", last_week="Last week: 3 tasks done.", week_start="monday"), at(12))[0].discreet == "A minute for your Weekly Reset"
    many = student("due_tomorrow", "due_soon", tasks=[("Essay", at(17, day=1)), ("Lab report", at(17, day=1))])
    assert [n.discreet for n in reminders.plan(many, at(12))] == ["2 things are due tomorrow", "2 things are due at 5:00 PM"]


# --------------------------------------------------------------------------- clocks that change
def test_the_clocks_are_set_forward():
    """On March 14, 2027, 3 AM comes right after 2 AM in New York."""
    sunday = date(2027, 3, 14)
    who = Student(NY, {**settings_store.defaults(), "events_minutes": "60", "quiet_hours": False},
                  events=(Event(1, "Run", datetime(2027, 3, 14, 3, 30, tzinfo=NY).astimezone(timezone.utc), datetime(2027, 3, 14, 4, tzinfo=NY).astimezone(timezone.utc), LONG_AGO),))
    now = datetime(2027, 3, 14, 0, tzinfo=NY).astimezone(timezone.utc)
    [notice] = [n for n in reminders.plan(who, now) if n.kind == "events"]
    assert who.local(notice.at).strftime("%H:%M") == "01:30" and notice.title == "At 3:30 AM: Run"         # an hour before, whatever the clock says
    assert who.moment(sunday, 18 * 60) == datetime(2027, 3, 14, 22, tzinfo=timezone.utc)                    # 6 PM is 6 PM, before and after
    assert who.moment(sunday - timedelta(days=1), 18 * 60) == datetime(2027, 3, 13, 23, tzinfo=timezone.utc)
