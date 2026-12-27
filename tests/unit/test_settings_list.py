"""The list of settings (settings_store.SETTINGS): what may be in each of them, and that every one of them counts somewhere."""
import os
import re

import pytest

import settings_store
from settings_store import SETTINGS, _check_spans, _coerce

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
WHOLE = [key for key, spec in SETTINGS.items() if spec["type"] == "int"]


@pytest.mark.parametrize("key", [key for key in SETTINGS if key != "email"])
def test_the_default_is_allowed(key):
    default = SETTINGS[key]["default"]
    assert _coerce(key, default) == (default, None)


@pytest.mark.parametrize("key", WHOLE)
def test_the_limits_of_a_number(key):
    low, high = SETTINGS[key]["min"], SETTINGS[key]["max"]
    assert low <= SETTINGS[key]["default"] <= high
    assert [_coerce(key, n) for n in (low, high)] == [(low, None), (high, None)]
    assert [_coerce(key, n)[1] for n in (low - 1, high + 1)] == [f"Enter a number from {low} to {high}."] * 2


def test_the_defaults_together_are_allowed():
    assert _check_spans(settings_store.defaults(), set(SETTINGS), set()) == {}


@pytest.mark.parametrize("raw, stored", [("0,2,4", "0,2,4"), ([4, "0", 2, 0], "0,2,4"), (" 6 , 5 ", "5,6"), ("0", "0")])
def test_the_days_with_study(raw, stored):
    assert _coerce("work_days", raw) == (stored, None)


@pytest.mark.parametrize("raw, message", [("", "Pick at least one day."), ([], "Pick at least one day."), ("7", "Pick the days from Monday (0) to Sunday (6)."),
                                          ("-1", "Pick the days from Monday (0) to Sunday (6)."), ("Mon", "Pick the days from Monday (0) to Sunday (6).")])
def test_days_that_are_none(raw, message):
    assert _coerce("work_days", raw) == (None, message)


def test_days_with_hours_of_their_own():
    assert _coerce("day_hours", {"6": ["12:00", "18:00"], "5": ["10:00", "10:30"]}) == ({"5": ["10:00", "10:30"], "6": ["12:00", "18:00"]}, None)


@pytest.mark.parametrize("raw, message", [
    ("5", "Pick the days from Monday (0) to Sunday (6)."), ({"7": ["10:00", "18:00"]}, "Pick the days from Monday (0) to Sunday (6)."),
    ({5: ["10:00", "18:00"]}, "Pick the days from Monday (0) to Sunday (6)."),
    ({"5": "10:00-18:00"}, "Saturday: Enter a time like 09:30."), ({"5": ["10:00"]}, "Saturday: Enter a time like 09:30."),
    ({"0": ["10:00", ""]}, "Monday: Enter a time like 09:30."), ({"0": [600, 1080]}, "Monday: Enter a time like 09:30."),
    ({"0": ["08:00", "18:00"], "6": ["18:00", "10:00"]}, "Sunday: Finish time must be after the start time."),
    ({"6": ["10:00", "10:29"]}, "Sunday: That has to be at least 30 minutes."),
])
def test_hours_of_a_day_that_make_no_sense(raw, message):
    """The message names the day: there are seven of them on the page."""
    assert _coerce("day_hours", raw) == (None, message)


@pytest.mark.parametrize("raw, stored", [("2027-01-11", "2027-01-11"), ("", ""), (None, "")])
def test_the_first_day_of_the_semester(raw, stored):
    assert _coerce("semester_start_date", raw) == (stored, None)


@pytest.mark.parametrize("raw", ["01/11/2027", "2027-02-30", "soon"])
def test_a_day_that_is_none(raw):
    assert _coerce("semester_start_date", raw) == (None, "Enter a day like 2027-01-11.")


def spans(**changes):
    """The errors of a change to the defaults."""
    return _check_spans({**settings_store.defaults(), **changes}, set(changes), set())


@pytest.mark.parametrize("changes, errors", [
    ({"work_start": "08:00", "work_end": "08:30"}, {}),
    ({"work_end": "08:29"}, {"work_end": "That has to be at least 30 minutes."}),
    ({"work_start": "22:00"}, {"work_end": "Finish time must be after the start time."}),
    ({"peak_start": "11:50"}, {"peak_end": "That has to be at least 15 minutes."}),
    ({"rest_start": "18:00", "rest_end": "19:00"}, {}),
    ({"rest_start": "18:00"}, {"rest_end": "Enter both times, or neither."}),
    ({"rest_end": "18:00"}, {"rest_end": "Enter both times, or neither."}),
    ({"rest_start": "08:00", "rest_end": "22:00"}, {"rest_end": "That leaves no time to study."}),
    ({"rest_start": "08:00", "rest_end": "22:00", "work_end": "23:00"}, {}),
    ({"rest_start": "09:00", "rest_end": "18:00", "work_days": "5", "day_hours": {"5": ["10:00", "16:00"]}}, {"rest_end": "That leaves no time to study."}),
    ({"theme": "glass"}, {}),
])
def test_times_that_have_to_fit_together(changes, errors):
    assert spans(**changes) == errors


@pytest.mark.parametrize("change, key", [({"work_start": "18:00"}, "work_start"), ({"work_end": "19:00", "work_start": "18:00"}, "work_end"),
                                         ({"day_hours": {str(day): ["18:00", "20:00"] for day in range(7)}}, "day_hours"), ({"work_days": "6"}, "work_days")])
def test_a_change_that_leaves_no_study_hours_says_so_where_it_was_made(change, key):
    before = {**settings_store.defaults(), "rest_start": "18:00", "rest_end": "20:00", "work_end": "20:00", "day_hours": {"6": ["18:00", "20:00"]}}
    assert _check_spans({**before, **change}, set(change), set()) == {key: "That leaves no time to study."}


def test_a_span_with_a_wrong_end_has_one_error_only():
    """“Enter a time like 09:30.” says it already."""
    assert _check_spans({**settings_store.defaults(), "work_start": "23:00"}, {"work_start", "work_end"}, {"work_end"}) == {}


def test_only_what_the_pages_need_is_on_every_page():
    """The preferences are in the source of every page (app-prefs), also where nobody expects them."""
    private = {key for key, spec in SETTINGS.items() if not spec["public"]}
    assert private >= {"email", "newsletter_subscribed", "ai_about", "ai_keep_days", "study_mode", "work_start", "day_hours", "rest_start"}


def test_restoring_the_defaults_leaves_what_only_the_student_knows():
    assert set(SETTINGS) - set(settings_store.RESTORABLE) == {"display_name", "email", "newsletter_subscribed", "timezone"}


def _code():
    """All code but the settings page, and of settings_store what comes after the list."""
    for folder in ("backend", "static", "templates"):
        for where, dirs, names in os.walk(os.path.join(ROOT, folder)):
            dirs[:] = [d for d in dirs if d not in ("vendor", "__pycache__")]
            for name in names:
                if name.endswith((".py", ".js", ".html")) and name not in ("settings.html", "settings.js"):
                    with open(os.path.join(where, name), encoding="utf-8") as fh:
                        yield fh.read().split("def get_task_defaults")[-1]


def test_every_setting_counts_somewhere():
    """A switch that does nothing is worse than none. (Three groups are asked for by the last part of their name.)"""
    code = "\n".join(_code())
    groups = {"dashboard_show_": "off('%s')", "ai_sees_": '"%s" in sees', "notify_": '"%s": _'}           # (the last one: reminders.KINDS)
    def used(key):                                                                                          # noqa: E306
        prefix = next((p for p in groups if key.startswith(p)), None)
        return re.search(rf"\b{key}\b", code) or (prefix and groups[prefix] % key[len(prefix):] in code)
    assert [key for key in SETTINGS if not used(key)] == []
