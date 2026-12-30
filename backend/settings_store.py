"""User settings: the list of them all, how they are kept, and the /api/settings routes.

A new setting takes an entry in ``SETTINGS``, a control in templates/settings.html and the one place in the app where it counts.
Everything else follows from the entry: what may be saved, what it is at first and goes back to, the limits of its field and
whether every page gets to know it. Its default is what the app does without it.

Most of them are kept in ``users.preferences`` (JSONB). ``stored`` names the table of those that have a column of their own.
The browser never decides what is valid: every value goes through ``_coerce``.
"""

import contextlib
import csv
import io
import json
import re
from collections.abc import Generator
from datetime import date, datetime, timezone

from flask import Blueprint, Response, current_app, g, jsonify, request, session, stream_with_context
from psycopg.errors import UniqueViolation

import achievements
import db
import email_service
import newsletter_list
import ownership
import password_reset
import study_hours
import throttle
import voice
from api import api_error, json_body
from auth import check_again, get_authenticated_user_id, is_guest, require_auth
from passwords import check_password_hash, generate_password_hash
from timezones import minutes_of_day, parse_day, user_zone, utc_iso, zone
from validator import email_is_plausible

settings_bp = Blueprint("settings_api", __name__)

TIME_RE = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]\Z")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
EMAIL_TAKEN = "That email is already used by another account."
NO_EMAIL_IN_DEMO = "The demo has no email address. Create a free account to use yours."
PASSWORD_FAILURES = (8, 15 * 60)        # wrong current passwords per account

# "obsidian" (Calm Obsidian) is the default. "nordic" (Nordic Forest) was retired:
# anyone who had it saved is moved to the default (see LEGACY_THEMES).
THEMES = ("obsidian", "modern", "glass", "midnight")
DEFAULT_THEME = "obsidian"
LEGACY_THEMES = {"nordic": DEFAULT_THEME}

# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------


def _choice(*choices, default, **more):
    return {"type": "choice", "choices": choices, "default": default, **more}


def _flag(default):
    return {"type": "bool", "default": default}


def _whole(low, high, default, **more):
    return {"type": "int", "min": low, "max": high, "default": default, **more}


def _time(default, **more):
    return {"type": "time", "default": default, **more}


def _text(maxlen, default="", **more):
    return {"type": "text", "maxlen": maxlen, "default": default, **more}


def _names(most, maxlen):
    return {"type": "names", "most": most, "maxlen": maxlen, "default": []}


def _section(section, public=(), **settings):
    """``public``: what every page gets to know (as JSON, see prefs.js), or True for all of them."""
    return {key: {"stored": "preferences", **spec, "section": section, "public": public is True or key in public} for key, spec in settings.items()}


ACCOUNT = {"stored": "users"}
PLAN = {"stored": "user_schedule_prefs"}
SETTINGS = {
    **_section(
        "profile", public=("display_name",),
        display_name=_text(100, **ACCOUNT, restorable=False),
        email={"type": "email", "default": "", **ACCOUNT, "restorable": False},
        newsletter_subscribed={**_flag(False), **ACCOUNT, "restorable": False},
    ),
    **_section(
        "general", public=True,
        start_page=_choice("dashboard", "planner", "calendar", "ai", "focus", "analytics", default="dashboard"),
        analytics_range=_choice("last", "7d", "30d", "term", "all", default="last"),
        timezone={"type": "timezone", "default": "UTC", **ACCOUNT, "restorable": False},
        time_format=_choice("12h", "24h", default="12h"),
        week_start=_choice("sunday", "monday", default="sunday"),
        keyboard_shortcuts=_flag(True),
        message_seconds=_whole(5, 30, 5),
    ),
    **_section(
        "appearance", public=True,
        theme=_choice(*THEMES, "auto", default=DEFAULT_THEME),
        night_theme=_choice("obsidian", "glass", "midnight", default="obsidian"),        # when "auto" is dark
        accent=_choice("theme", "indigo", "blue", "cyan", "purple", "pink", "graphite", default="theme"),
        typeface=_choice("syllabix", "readable", "device", default="syllabix"),
        interface_size=_choice("small", "default", "large", "xlarge", default="default"),
        high_contrast=_flag(False),
        reduce_motion=_flag(False),
    ),
    **_section(                         # reminders.py: notify_<kind> switches a kind on and off
        "notifications", public=("notify", "notify_due_tomorrow", "notify_due_soon", "notify_blocks", "notify_events", "notify_connected",
                                 "notify_timer_end", "notify_sound", "notify_muted", "due_soon_minutes", "blocks_minutes", "events_minutes"),
        notify=_flag(True),
        notify_due_tomorrow=_flag(True),
        due_tomorrow_at=_time("18:00"),
        notify_due_soon=_flag(True),
        due_soon_minutes=_choice("30", "60", "120", "180", "360", "720", "1440", default="120"),
        notify_blocks=_flag(True),
        blocks_minutes=_choice("0", "5", "10", "15", "30", default="10"),
        notify_events=_flag(True),
        events_minutes=_choice("0", "5", "10", "15", "30", "60", "120", default="15"),
        notify_connected=_flag(True),                                               # events of calendars that may remind of them as well
        notify_timer_end=_flag(True),
        notify_morning=_flag(True),
        morning_at=_time("07:30"),
        morning_days=_choice("every", "weekdays", default="every"),
        notify_reviews=_flag(True),
        reviews_at=_time("16:00"),
        notify_weekly=_flag(True),
        weekly_at=_time("17:00"),
        notify_calendars=_flag(True),
        notify_muted=_names(100, 255),                                              # courses and events by name
        quiet_hours=_flag(True),
        quiet_start=_time("22:00"),
        quiet_end=_time("07:00"),
        notify_details=_flag(True),
        notify_sound=_flag(True),
        notify_mail=_choice("fallback", "always", "never", default="fallback"),     # "fallback": while no device gets them
    ),
    **_section(
        "dashboard", public=True,
        dashboard_show_pending=_flag(True),
        dashboard_show_focus_today=_flag(True),
        dashboard_show_streak=_flag(True),
        dashboard_show_events_today=_flag(True),
        dashboard_show_completed=_flag(True),
        dashboard_show_reset=_flag(True),
        dashboard_show_events=_flag(True),
        dashboard_show_energy=_flag(True),
        dashboard_show_pressure=_flag(True),
        dashboard_show_pacing=_flag(True),
        dashboard_show_velocity=_flag(True),
        dashboard_show_next_up=_flag(True),
        dashboard_show_ai_tip=_flag(True),
    ),
    **_section(                         # study_hours.py makes the hours of a day out of the first six
        "scheduling",
        work_start=_time("08:00"),
        work_end=_time("22:00"),
        work_days={"type": "days", "default": "0,1,2,3,4,5,6", **PLAN},             # Monday = 0
        day_hours={"type": "hours", "default": {}},                                 # {"5": ["10:00", "18:00"]}: days with hours of their own
        rest_start=_time("", allow_empty=True),
        rest_end=_time("", allow_empty=True),
        peak_start=_time("09:00", **PLAN),
        peak_end=_time("12:00", **PLAN),
        block_minutes=_whole(15, 180, 50, **PLAN),
        buffer_minutes=_whole(10, 120, 15, **PLAN),
        max_daily_minutes=_whole(30, 960, 240, **PLAN),
        horizon_days=_whole(1, 60, 14, **PLAN),
        semester_start_date={"type": "date", "default": "", **PLAN},
        study_mode=_choice(*db.STUDY_MODES, default="balanced", **ACCOUNT),
        learn_from_sessions=_flag(True),
        review_target=_whole(80, 97, 90),
    ),
    **_section(
        "planner", public=True,
        default_priority=_whole(1, 3, 2),
        default_task_minutes=_whole(5, 480, 30),
        default_due_time=_time("23:59"),
        default_subject=_text(40, "General", allow_empty=False),
        planner_view=_choice("last", "today", "next7", "active", default="last"),
        planner_sort=_choice("last", "mcts", "due", "priority", default="last"),
        late_days=_whole(1, 30, 3),
    ),
    **_section(
        "calendar", public=True,
        calendar_view=_choice("last", "day", "week", "month", "agenda", default="last"),
        calendar_weekends=_flag(True),
        calendar_hours=_choice("compact", "standard", "roomy", default="standard"),
        event_minutes=_whole(5, 480, 60),
        calendar_snap=_whole(5, 30, 15),
        calendar_done_tasks=_flag(True),
    ),
    **_section(
        "focus", public=True,
        default_focus_mins=_whole(1, 240, 25, **ACCOUNT),
        break_mins=_whole(1, 60, 5, **ACCOUNT),
        long_break_mins=_whole(5, 90, 15),
        long_break_every=_whole(2, 10, 4),
        focus_timer=_choice("last", "pomodoro", "deepwork", "quickburst", "examcrunch", "countdown", "flowtime", default="last"),
        deepwork_mins=_whole(1, 240, 90),
        deepwork_break=_whole(1, 60, 15),
        quickburst_mins=_whole(1, 240, 15),
        quickburst_break=_whole(1, 60, 3),
        examcrunch_mins=_whole(1, 240, 50),
        examcrunch_break=_whole(1, 60, 10),
        countdown_mins=_whole(1, 600, 45),
        extend_mins=_whole(1, 60, 5),
        auto_start_breaks=_flag(False),
        auto_start_focus=_flag(False),
        daily_goal_mins=_whole(10, 720, 120),
        focus_full_view=_flag(True),
        focus_checkin=_flag(True),
        focus_overrun=_flag(True),
        keep_awake=_flag(False),
        timer_in_title=_flag(False),
        focus_sound=_choice("none", "pink", "brown", "rain", "cafe", "fire", "beta", default="none"),
        focus_sound_volume=_whole(0, 100, 100),
        sound_enabled=_flag(True),
        sound_volume=_whole(0, 100, 60),
        chime_times=_whole(1, 5, 1),
    ),
    **_section(
        "ai", public=("ai_follow_ups", "ai_enter_sends"),
        ai_tone=_choice("supportive", "balanced", "strict", default="balanced", **ACCOUNT),
        ai_detail=_choice("concise", "balanced", "detailed", default="balanced"),
        ai_language=_choice("auto", "en", "es", "fr", "de", "it", "pt", "zh", "ja", "ko", "hi", "ar", "ru", "vi", "tl", default="auto"),
        ai_about=_text(500, multiline=True),
        ai_sees_tasks=_flag(True),
        ai_sees_week=_flag(True),
        ai_sees_focus=_flag(True),
        ai_follow_ups=_flag(True),
        ai_enter_sends=_flag(True),
        ai_keep_days=_choice("forever", "90", "30", "7", default="forever"),
    ),
}

# What "Restore defaults" goes back to: nothing for what only the student can know, such as their name.
RESTORABLE = {key: spec["default"] for key, spec in SETTINGS.items() if spec.get("restorable", True)}

# From, to, and how many minutes there have to be in between.
SPANS = (("work_start", "work_end", 30), ("peak_start", "peak_end", 15), ("rest_start", "rest_end", 15))
LEAST_HOURS = SPANS[0][2]


def defaults():
    """What every setting is at first."""
    return {key: spec["default"] for key, spec in SETTINGS.items()}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_TRUE = {"true", "1", "on", "yes"}
_FALSE = {"false", "0", "off", "no"}


def _span_error(start, end, least):
    minutes = minutes_of_day(end) - minutes_of_day(start)
    if minutes <= 0:
        return "Finish time must be after the start time."
    return f"That has to be at least {least} minutes." if minutes < least else None


def _coerce_bool(spec, value):
    if isinstance(value, bool):
        return value, None
    if isinstance(value, int) and value in (0, 1):
        return bool(value), None
    text = str(value).strip().lower()
    if text in _TRUE:
        return True, None
    if text in _FALSE:
        return False, None
    return None, "Choose on or off."


def _coerce_int(spec, value):
    if isinstance(value, bool):
        return None, "Enter a whole number."
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None, "Enter a whole number."
    if not number.is_integer():                 # nor are nan and inf
        return None, "Enter a whole number."
    number = int(number)
    if not spec["min"] <= number <= spec["max"]:
        return None, f"Enter a number from {spec['min']} to {spec['max']}."
    return number, None


def _coerce_choice(spec, value):
    text = str(value).strip().lower()
    return (text, None) if text in spec["choices"] else (None, "Pick one of the available options.")


def _coerce_time(spec, value):
    text = str(value or "").strip()
    if TIME_RE.match(text) or (not text and spec.get("allow_empty")):
        return text, None
    return None, "Enter a time like 09:30."


def _coerce_date(spec, value):
    text = str(value or "").strip()
    try:
        return (parse_day(text).isoformat() if text else ""), None
    except ValueError:
        return None, "Enter a day like 2027-01-11."


def _coerce_days(spec, value):
    items = value if isinstance(value, list) else str(value).split(",")
    try:
        days = sorted({int(str(item).strip()) for item in items if str(item).strip()})
    except ValueError:
        return None, "Pick the days from Monday (0) to Sunday (6)."
    if any(not 0 <= day <= 6 for day in days):
        return None, "Pick the days from Monday (0) to Sunday (6)."
    return (",".join(map(str, days)), None) if days else (None, "Pick at least one day.")


def _coerce_hours(spec, value):
    if not isinstance(value, dict) or any(day not in tuple("0123456") for day in value):
        return None, "Pick the days from Monday (0) to Sunday (6)."
    hours = {}
    for day in sorted(value):
        span = value[day] if isinstance(value[day], list) and len(value[day]) == 2 else ("", "")
        times = all(isinstance(time, str) and TIME_RE.match(time) for time in span)
        error = _span_error(*span, LEAST_HOURS) if times else "Enter a time like 09:30."
        if error:
            return None, f"{study_hours.DAY_NAMES[int(day)]}: {error}"
        hours[day] = list(span)
    return hours, None


def _coerce_timezone(spec, value):
    text = str(value).strip()
    return (text, None) if zone(text) else (None, "That time zone isn’t known. Try a name like America/New_York.")


def _coerce_email(spec, value):
    text = str(value).strip().lower()
    return (text, None) if email_is_plausible(text) else (None, "Enter a valid email address.")


def _coerce_text(spec, value):
    text = CONTROL_CHARS_RE.sub("", str(value if value is not None else ""))
    if not spec.get("multiline"):
        text = " ".join(text.split())
    text = text.strip()
    if len(text) > spec["maxlen"]:
        return None, f"Keep this under {spec['maxlen']} characters."
    if not text and spec.get("allow_empty", True) is False:
        return None, "This can’t be empty."
    return text, None


def _coerce_names(spec, value):
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        return None, "Send a list of names."
    names = {}
    for name in value:
        name, error = _coerce_text(spec, name)
        if error:
            return None, error
        names.setdefault(name.casefold(), name)
    names.pop("", None)
    if len(names) > spec["most"]:
        return None, f"That’s more than {spec['most']} names."
    return sorted(names.values(), key=str.casefold), None


_COERCE = {"bool": _coerce_bool, "int": _coerce_int, "choice": _coerce_choice, "time": _coerce_time, "date": _coerce_date, "days": _coerce_days,
           "hours": _coerce_hours, "timezone": _coerce_timezone, "email": _coerce_email, "text": _coerce_text, "names": _coerce_names}


def _coerce(key, value):
    """Return ``(clean_value, error)`` for one setting."""
    spec = SETTINGS[key]
    return _COERCE[spec["type"]](spec, value)


def _check_spans(values, changed, wrong):
    """``{key: error}`` for hours that end before they begin, or that only have one end."""
    errors = {}
    for first, last, least in SPANS:
        if not {first, last} & changed or {first, last} & wrong:
            continue
        start, end = values[first], values[last]
        if start and end:
            error = _span_error(start, end, least)
        else:
            error = "Enter both times, or neither." if start or end else None
        if error:
            errors[last] = error
    hours = [key for key in ("rest_end", "rest_start", "work_end", "work_start", "day_hours", "work_days") if key in changed]
    if hours and not errors and not study_hours.widest(values)[2]:
        errors[hours[0]] = "That leaves no time to study."
    quiet = {"quiet_start", "quiet_end"}                    # (they may well begin in the evening and end in the morning)
    if quiet & changed and not quiet & wrong and values["quiet_start"] == values["quiet_end"]:
        errors["quiet_end"] = "That would be the whole day."
    return errors


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

HOURS = ["work_start", "work_end", "day_hours"]         # who has none of these in their preferences has never said when they can study
_COLUMNS = {key: spec["stored"] for key, spec in SETTINGS.items() if spec["stored"] != "preferences"}
_READ = "SELECT u.username, u.created_at, u.preferences, u.new_email, {} FROM users u LEFT JOIN user_schedule_prefs p ON p.user_id = u.id WHERE u.id = %s".format(
    ", ".join(f"{'u' if table == 'users' else 'p'}.{key}" for key, table in _COLUMNS.items()))


def kept_in_preferences(raw):
    """The settings that ``users.preferences`` has, with the defaults for what is missing or no longer valid."""
    raw = raw if isinstance(raw, dict) else {}
    if raw.get("theme") in LEGACY_THEMES:
        raw = {**raw, "theme": LEGACY_THEMES[raw["theme"]]}

    prefs = {}
    for key, spec in SETTINGS.items():
        if key in _COLUMNS:
            continue
        value, error = _coerce(key, raw[key]) if key in raw else (spec["default"], None)
        prefs[key] = spec["default"] if error else value
    return prefs


def get_settings(conn, user_id):
    """Return the complete settings dict for ``user_id`` (or None if missing)."""
    row = conn.execute(_READ, (user_id,)).fetchone()
    if row is None:
        return None
    settings = kept_in_preferences(row["preferences"])
    for key in _COLUMNS:
        value = row[key].isoformat() if isinstance(row[key], date) else row[key]
        settings[key] = SETTINGS[key]["default"] if value is None else value
    settings.update(username=row["username"], member_since=utc_iso(row["created_at"]), new_email=row["new_email"] or "")
    return settings


def uses_24h(conn, user_id):
    return get_settings(conn, user_id)["time_format"] == "24h"


def request_prefs():
    """Public preferences for the current request (cached on ``flask.g``).

    Never raises: templates must still render if settings can't be loaded.
    """
    cached = g.get("_request_prefs")
    if cached is not None:
        return cached

    settings, authenticated = defaults(), False
    try:
        user_id = get_authenticated_user_id()
        found = get_settings(db.get_db(), user_id) if user_id is not None else None
        if found:
            settings, authenticated = found, True
    except Exception as exc:  # noqa: BLE001
        if not db.unreachable(exc):             # that is in the log already, once for every request
            current_app.logger.exception("Could not load user preferences for request")

    prefs = {key: settings[key] for key, spec in SETTINGS.items() if spec["public"]}
    prefs.update(authenticated=authenticated, demo=authenticated and is_guest())
    g._request_prefs = prefs
    return prefs


def get_task_defaults(user_id):
    """Planner defaults used when a task payload omits a field."""
    settings = get_settings(db.get_db(), user_id)
    return {key: settings[key] for key in ("default_priority", "default_task_minutes", "default_due_time", "default_subject")}


def get_ai_profile(conn, user_id):
    """AI-related settings used to build the assistant's instructions."""
    settings = get_settings(conn, user_id) or defaults()
    return {
        "tone": settings["ai_tone"],
        "detail": settings["ai_detail"],
        "language": settings["ai_language"],
        "sees": {what for what in ("tasks", "week", "focus") if settings[f"ai_sees_{what}"]},
        "about": settings["ai_about"],
        "hours": study_hours.in_words(settings, use_24h=True),
        "most": settings["max_daily_minutes"], "block": settings["block_minutes"], "pause": settings["buffer_minutes"],
    }


def store(conn, user_id, values):
    """Write settings that ``_coerce`` has accepted. The caller commits."""
    by_table = {}
    for key, value in values.items():               # so every column name comes from SETTINGS, never from a request
        by_table.setdefault(SETTINGS[key]["stored"], {})[key] = value
    if "users" in by_table:
        account = {key: value or None if key == "display_name" else value for key, value in by_table["users"].items()}
        conn.execute(f"UPDATE users SET {', '.join(f'{key} = %s' for key in account)} WHERE id = %s", (*account.values(), user_id))
    if "user_schedule_prefs" in by_table:
        plan = {key: value or None if key == "semester_start_date" else value for key, value in by_table["user_schedule_prefs"].items()}
        conn.execute(
            f"""INSERT INTO user_schedule_prefs (user_id, {', '.join(plan)}) VALUES (%s{', %s' * len(plan)})
                ON CONFLICT (user_id) DO UPDATE SET {', '.join(f'{key} = EXCLUDED.{key}' for key in plan)}, updated_at = now()""",
            (user_id, *plan.values()))
    if "preferences" in by_table:
        conn.execute("UPDATE users SET preferences = COALESCE(preferences, '{}'::jsonb) || %s::jsonb WHERE id = %s",
                     (json.dumps(by_table["preferences"]), user_id))


def apply_changes(conn, user_id, changes):
    """Validate and save ``changes``.

    Returns ``(settings, errors)``. Nothing is written unless every key is valid.

    A new address takes the place of one that has been confirmed only when its link is opened (``take_new_address``); until then
    it is ``settings["new_email"]``. Asking for the address that the account has already ends that. One that nobody has confirmed
    makes way at once: it may have been mistyped, and then a stranger reads what goes there. So it does on a server without mail.
    """
    if not isinstance(changes, dict) or not changes:
        return None, {"_form": "No changes were provided."}

    current = get_settings(conn, user_id)
    if current is None:
        return None, {"_form": "Account not found."}

    errors, updates = {}, {}
    for key, raw in changes.items():
        if key not in SETTINGS:
            errors[str(key)] = "Unknown setting."
            continue
        value, error = _coerce(key, raw)
        if error:
            errors[key] = error
        else:
            updates[key] = value

    new_email, waits = False, None                  # (its owner has shown the password: see _proof_for_address)
    if is_guest() and {"email", "newsletter_subscribed"} & updates.keys():         # it would send mail to any address a visitor types
        errors.update({key: NO_EMAIL_IN_DEMO for key in ("email", "newsletter_subscribed") if key in updates})
    elif "email" in updates:
        new_email = updates["email"] != current["email"].strip().lower()
        taken = conn.execute("SELECT 1 FROM users WHERE lower(email) = %s AND id <> %s", (updates["email"], user_id)).fetchone()
        if taken:
            errors["email"] = EMAIL_TAKEN
        confirmed = conn.execute("SELECT email_verified FROM users WHERE id = %s", (user_id,)).fetchone()["email_verified"]
        if new_email and confirmed and email_service.is_configured():
            new_email, waits = False, updates.pop("email")
    errors.update(_check_spans({**current, **updates}, updates.keys(), errors.keys()))
    if errors:
        return None, errors

    try:
        store(conn, user_id, updates)
    except UniqueViolation:                         # someone else took the address since we looked
        conn.rollback()
        return None, {"email": EMAIL_TAKEN}
    if new_email:
        # Nobody has shown yet that they can read mail there. Without this, whoever puts a stranger's address
        # on their account gets the stranger's Google sign-in merged into it.
        conn.execute("UPDATE users SET email_verified = FALSE, verified_by_owner = FALSE WHERE id = %s", (user_id,))
        password_reset.withdraw(conn, user_id)      # those links went to the old address
    if "email" in changes:
        conn.execute("UPDATE users SET new_email = %s WHERE id = %s", (waits, user_id))
        check_again(conn, user_id)
    if "review_target" in updates:
        import fsrs_scheduler                       # (it asks this module for the target)
        fsrs_scheduler.retarget(conn, user_id, updates["review_target"] / 100)
    if "ai_keep_days" in updates:
        import ai
        ai.forget_old_chats(conn, user_id)
    conn.commit()
    return get_settings(conn, user_id), {}


def password_is_secure(password):
    return (
        len(password) >= 12
        and any(c.isupper() for c in password)
        and any(c.islower() for c in password)
        and any(c.isdigit() for c in password)
        and any(not c.isalnum() for c in password)
    )


# ---------------------------------------------------------------------------
# Helpers for routes
# ---------------------------------------------------------------------------


def has_password(conn, user_id):
    """False for accounts created through Google that never set a password."""
    return conn.execute("SELECT password_set FROM users WHERE id = %s", (user_id,)).fetchone()["password_set"]


def _user_password_hash(conn, user_id):
    row = conn.execute(
        "SELECT password_hash FROM users WHERE id = %s", (user_id,)
    ).fetchone()
    return row["password_hash"] if row else None


def _bump_session_version(conn, user_id):
    row = conn.execute(
        """UPDATE users SET session_version = COALESCE(session_version, 0) + 1
            WHERE id = %s RETURNING session_version""",
        (user_id,),
    ).fetchone()
    version = row["session_version"] if row else 0
    # Every other browser is logged out by this and shows no more notifications. This one still does.
    conn.execute("UPDATE push_devices SET session_version = %s WHERE id = %s AND user_id = %s", (version, session.get("device"), user_id))
    conn.commit()
    return version


# ---------------------------------------------------------------------------
# Routes: read / write settings
# ---------------------------------------------------------------------------

@settings_bp.route("/api/settings", methods=["GET"])
@require_auth
def read_settings(user_id):
    settings = get_settings(db.get_db(), user_id)
    if settings is None:
        return api_error("Account not found.", "NOT_FOUND", 404)
    return jsonify({"settings": settings, "defaults": defaults()})


def _proof_for_address(user_id, account, changes, password):
    """Whoever has the address can have the account: that is where “Forgot password” sends the way in. So a new one needs the
    password, as a new password and deleting the account do. The answer if that is missing, else None."""
    if not isinstance(changes, dict) or "email" not in changes or is_guest():           # (a guest has none, apply_changes says so)
        return None
    wanted, error = _coerce("email", changes["email"])
    if error or wanted == (account["email"] or "").strip().lower():
        return None
    if not account["password_set"]:
        message = "Your account has no password yet. Set one first, with “Forgot password” on the login page."
        return api_error(message, "NO_PASSWORD_SET", 400, fields={"email": message})
    if not password:
        message = "Enter your password to change your email address."
        return api_error(message, "PASSWORD_REQUIRED", 403, fields={"email_password": message})
    return _wrong_password(user_id, account["password_hash"], str(password), "email_password", "That’s not your password.")


@settings_bp.route("/api/settings", methods=["POST"])
@require_auth
def write_settings(user_id):
    conn, data = db.get_db(), json_body()
    account = conn.execute("SELECT email, password_hash, password_set, newsletter_subscribed FROM users WHERE id = %s", (user_id,)).fetchone()
    changes = data.get("changes")
    refusal = _proof_for_address(user_id, account, changes, data.get("password"))
    if refusal:
        return refusal
    settings, errors = apply_changes(conn, user_id, changes)
    if errors:
        return api_error(
            "Some settings need attention.", "VALIDATION_FAILED", 400, fields=errors
        )
    answer = {"success": True, "settings": settings}
    _send_news(account["newsletter_subscribed"] and account["email"], settings["newsletter_subscribed"] and settings["email"])
    waits = settings["new_email"] if "email" in changes else ""
    if waits or settings["email"] != (account["email"] or ""):
        answer["confirmation_sent"] = not email_service.verification_wait(user_id) and email_service.send_verification_email(
            waits or settings["email"], new=bool(waits))
    return jsonify(answer)


def _send_news(so_far, from_now_on):
    """The newsletter was switched on or off, or goes to another address from now on. (Addresses; False or "" for none.)"""
    if so_far != from_now_on:
        if so_far:
            newsletter_list.unsubscribe(so_far)
        if from_now_on:                             # (without a mail: nobody has to have confirmed this address, and a switch is quickly pressed)
            newsletter_list.subscribe(from_now_on, welcome=False)


def take_new_address(conn, user_id, email):
    """The link that went to this address was opened in a browser that is logged in to this account. If the account waits for the address,
    it is its address from now on, and the old one is told, with a way back. Returns whether that is so, or None if somebody else has the
    address by now.

    Whoever only reads mail there can't do that. Otherwise somebody could put your address on their account and wait until you use it,
    and that way back would be theirs."""
    was = conn.execute("SELECT email, newsletter_subscribed, verified_by_owner FROM users WHERE id = %s AND new_email = %s FOR NO KEY UPDATE",
                       (user_id, email)).fetchone()
    if was is None:
        return False
    check_again(conn, user_id)
    try:
        ownership.keep_password(conn, user_id)
        conn.execute("UPDATE users SET email = %s, email_verified = TRUE, verified_by_owner = TRUE WHERE id = %s", (email, user_id))
    except UniqueViolation:
        conn.rollback()
        conn.execute("UPDATE users SET new_email = NULL WHERE id = %s", (user_id,))
        conn.commit()
        return None
    password_reset.withdraw(conn, user_id)          # those links went to the old address
    conn.commit()
    _send_news(was["newsletter_subscribed"] and was["email"], was["newsletter_subscribed"] and email)
    email_service.send_address_changed_email(user_id, was["email"], email, certain=was["verified_by_owner"])
    return True


# ---------------------------------------------------------------------------
# Routes: usage summary
# ---------------------------------------------------------------------------

@settings_bp.route("/api/settings/usage", methods=["GET"])
@require_auth
def usage_summary(user_id):
    conn = db.get_db()

    def scalar(sql, params=(user_id,)):
        row = conn.execute(sql, params).fetchone()
        return int(next(iter(row.values())) or 0) if row else 0

    tasks_open = scalar(
        "SELECT COUNT(*) FROM planner_tasks WHERE user_id = %s AND is_deleted = 0 AND completed = 0"
    )
    tasks_done = scalar(
        "SELECT COUNT(*) FROM planner_tasks WHERE user_id = %s AND is_deleted = 0 AND completed = 1"
    )
    sessions = scalar(
        "SELECT COUNT(*) FROM focus_sessions WHERE user_id = %s AND status = 'completed'"
    )
    minutes = scalar(
        """SELECT COALESCE(SUM(duration_minutes), 0)
             FROM focus_sessions WHERE user_id = %s AND status = 'completed'"""
    )
    events = scalar(
        "SELECT COUNT(*) FROM events WHERE user_id = %s AND is_deleted = 0"
    )
    badges = achievements.mastery_payload(conn, user_id)["unlocked"]
    conn.commit()

    import ai  # imported lazily: ai.py depends on planner, which uses this module
    ai_today = scalar(
        "SELECT COUNT(*) FROM ai_request_log WHERE user_id = %s AND requested_at >= %s",
        (user_id, ai.day_start(conn, user_id)),
    )
    spoken = voice.allowance(conn, user_id)
    return jsonify({
        "tasks_open": tasks_open,
        "tasks_completed": tasks_done,
        "focus_sessions": sessions,
        "focus_minutes": minutes,
        "events": events,
        "achievements": badges,
        "ai_requests_today": ai_today,
        "ai_daily_limit": ai.daily_limit(),
        "voice_seconds_used": spoken.used,
        "voice_seconds_limit": voice.PER_MONTH,
        "voice_renews": spoken.renews,
    })


# ---------------------------------------------------------------------------
# Routes: security
# ---------------------------------------------------------------------------

def _wrong_password(user_id, stored_hash, password, field, message):
    """The answer when ``password`` isn't this account's, else None. Wrong ones are limited as on the login page:
    a browser left open must not be a way to find the password out."""
    wait = throttle.acquire(("password_check", user_id, *PASSWORD_FAILURES))
    if wait:
        return throttle.refusal(wait)
    if not stored_hash or not check_password_hash(stored_hash, password):
        return api_error(message, "WRONG_PASSWORD", 403, fields={field: message})
    throttle.release("password_check", user_id)
    return None


@settings_bp.route("/api/settings/password", methods=["POST"])
@require_auth
def change_password(user_id):
    data = json_body()
    current_password = str(data.get("current_password", ""))
    new_password = str(data.get("new_password", ""))
    confirm_password = str(data.get("confirm_password", ""))

    conn = db.get_db()
    if not has_password(conn, user_id):
        return api_error("Your account has no password yet. Set one with “Forgot password” on the login page.", "NO_PASSWORD_SET", 400)
    stored_hash = _user_password_hash(conn, user_id)
    refusal = _wrong_password(user_id, stored_hash, current_password, "current_password",
                              "Your current password is incorrect.")
    if refusal:
        return refusal

    if new_password != confirm_password:
        return api_error("The new passwords don’t match.", "PASSWORD_MISMATCH", 400,
                         fields={"confirm_password": "The new passwords don’t match."})

    if not password_is_secure(new_password):
        rule = "Use 12+ characters with upper and lower case letters, a number and a symbol."
        return api_error(rule, "WEAK_PASSWORD", 400, fields={"new_password": rule})

    if check_password_hash(stored_hash, new_password):
        return api_error("Choose a password you haven’t used here.", "PASSWORD_REUSED", 400,
                         fields={"new_password": "Choose a password you haven’t used here."})

    new_hash = generate_password_hash(new_password)
    check_again(conn, user_id)
    ownership.keep_password(conn, user_id)
    certain = conn.execute("UPDATE users SET password_hash = %s, new_email = NULL WHERE id = %s RETURNING verified_by_owner",
                           (new_hash, user_id)).fetchone()["verified_by_owner"]
    if certain:                                     # otherwise somebody may have signed up with an address that isn't theirs. Its owner
        password_reset.withdraw(conn, user_id)      # gets in by “Forgot password”, and nobody in here must be able to keep them out
    # Sign every other device out; keep this one.
    session["sv"] = _bump_session_version(conn, user_id)
    return jsonify({"success": True, "message": "Password updated. Other devices were logged out."})


@settings_bp.route("/api/settings/sessions/revoke", methods=["POST"])
@require_auth
def revoke_other_sessions(user_id):
    conn = db.get_db()
    check_again(conn, user_id)
    session["sv"] = _bump_session_version(conn, user_id)
    return jsonify({"success": True, "message": "All other devices were logged out."})


# ---------------------------------------------------------------------------
# Routes: data tools
# ---------------------------------------------------------------------------

def _clear_completed_tasks(conn, user_id):
    db.lock_user_schedule(conn, user_id)
    return conn.execute(
        "DELETE FROM planner_tasks WHERE user_id = %s AND archived_at IS NULL AND (completed = 1 OR is_deleted = 1)",
        (user_id,),
    ).rowcount


def _clear_focus_history(conn, user_id):
    return conn.execute(
        "DELETE FROM focus_sessions WHERE user_id = %s AND status <> 'active'",
        (user_id,),
    ).rowcount


def _clear_chat_history(conn, user_id):
    return conn.execute(            # their messages go with them
        "DELETE FROM chat_threads WHERE user_id = %s", (user_id,)
    ).rowcount


DATA_TOOLS = {
    "completed-tasks": _clear_completed_tasks,
    "focus-history": _clear_focus_history,
    "achievements": achievements.reset,
    "chat-history": _clear_chat_history,
}


@settings_bp.route("/api/settings/data/<target>", methods=["POST"])
@require_auth
def clear_data(user_id, target):
    tool = DATA_TOOLS.get(target)
    if tool is None:
        return api_error("Unknown data action.", "INVALID_TARGET", 404)
    if json_body().get("confirm") is not True:
        return api_error("Confirmation is required.", "CONFIRM_REQUIRED", 400)

    conn = db.get_db()
    removed = tool(conn, user_id)
    conn.commit()
    return jsonify({"success": True, "removed": removed})


@settings_bp.route("/api/settings/delete-account", methods=["POST"])
@require_auth
def delete_account(user_id):
    data = json_body()
    if str(data.get("confirmation", "")).strip() != "DELETE":
        return api_error("Type DELETE to confirm.", "CONFIRM_REQUIRED", 400,
                         fields={"confirmation": "Type DELETE to confirm."})

    conn = db.get_db()
    row = conn.execute(
        "SELECT password_hash, email FROM users WHERE id = %s", (user_id,)
    ).fetchone()
    # Google-created accounts have no password to check; typing DELETE still applies.
    if has_password(conn, user_id):
        refusal = _wrong_password(user_id, row and row["password_hash"], str(data.get("password", "")), "password",
                                  "Your password is incorrect.")
        if refusal:
            return refusal

    email = (row["email"] or "").strip().lower()

    # All user-owned tables reference users(id) ON DELETE CASCADE.
    db.lock_user_schedule(conn, user_id)                # what other tabs are doing is finished first, or one of us would get an error
    if email:
        conn.execute("DELETE FROM newsletter_subscribers WHERE lower(email) = %s", (email,))
    conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
    conn.commit()

    # Privacy Policy: erase the address from Resend Contacts too. Queued on a
    # background thread and never raises, so deletion can't hang on a third party.
    if email:
        email_service.remove_newsletter_contact(email)

    session.clear()
    return jsonify({"success": True, "redirect": "/"})


# ---------------------------------------------------------------------------
# Routes: export
# ---------------------------------------------------------------------------

def _csv_safe(value):
    """Neutralise spreadsheet formula injection in exported cells."""
    text = "" if value is None else ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _rows(sql, params):
    """A few at a time: somebody who has imported many calendars has more than fits into the memory of a small server. This runs while the
    answer is sent. The connection of the view is somebody else's by then."""
    with db.get_db().cursor(name="export") as cursor:
        cursor.itersize = 100
        yield from cursor.execute(sql, params)


def _collect_export(conn, user_id):
    settings = get_settings(conn, user_id)
    return {
        "exported_at": utc_iso(datetime.now(timezone.utc)),
        "note": "All times are in UTC, except when tasks are due: that is in your own time zone.",
        "profile": {
            key: settings.get(key)
            for key in ("username", "email", "newsletter_subscribed", "display_name", "timezone", "member_since")
        },
        "settings": {key: settings[key] for key in RESTORABLE},
        "notepad": conn.execute("SELECT focus_notes FROM users WHERE id = %s", (user_id,)).fetchone()["focus_notes"] or "",
        "tasks": _rows(
            """SELECT t.id, t.parent_id, t.title, t.subject, t.priority, t.due_date, t.due_time, t.recurrence,
                      t.estimated_minutes, t.completed, t.completed_at, t.archived_at, t.notes, t.created_at,
                      ARRAY(SELECT d.depends_on_task_id FROM task_dependencies d WHERE d.task_id = t.id ORDER BY 1) AS waits_for
                 FROM planner_tasks t WHERE t.user_id = %s AND (t.is_deleted = 0 OR t.archived_at IS NOT NULL) ORDER BY t.id""",
            (user_id,),
        ),
        "rules": _rows(
            """SELECT name, kind, source_nl AS written_as, lisp_code AS code, is_active, created_at
                 FROM symbolic_rules WHERE user_id = %s ORDER BY id""",
            (user_id,),
        ),
        "chats": _rows(
            """SELECT t.id AS conversation, t.title, m.created_at, m.role AS said_by, m.content AS text
                 FROM chat_messages m JOIN chat_threads t ON t.id = m.thread_id
                WHERE m.user_id = %s ORDER BY t.id, m.id""",
            (user_id,),
        ),
        "reviews": _rows(
            """SELECT t.title AS task_title, s.reps AS reviews_done, s.last_reviewed_at, s.next_review_at
                 FROM fsrs_states s JOIN planner_tasks t ON t.id = s.task_id WHERE s.user_id = %s AND t.is_deleted = 0 ORDER BY s.id""",
            (user_id,),
        ),
        "focus_sessions": _rows(
            """SELECT fs.id, fs.mode, fs.status, fs.started_at, fs.completed_at,
                      fs.duration_minutes, fs.outcome, fs.note, pt.title AS task_title
                 FROM focus_sessions fs
                 LEFT JOIN planner_tasks pt ON pt.id = fs.task_id AND pt.user_id = fs.user_id
                WHERE fs.user_id = %s ORDER BY fs.id""",
            (user_id,),
        ),
        "events": _rows(
            """SELECT id, title, description, location, category, start_time, end_time,
                      is_all_day, source
                 FROM events WHERE user_id = %s AND is_deleted = 0 ORDER BY id""",
            (user_id,),
        ),
        "achievements": _rows(
            """SELECT a.title, a.description, ua.earned_at
                 FROM user_achievements ua JOIN achievements a ON a.id = ua.achievement_id
                WHERE ua.user_id = %s ORDER BY ua.earned_at""",
            (user_id,),
        ),
        "feedback": _rows(
            "SELECT created_at, kind, message, route FROM user_feedback WHERE user_id = %s ORDER BY id", (user_id,)),
        "notifications": _rows(
            "SELECT created_at, title, body, read_at FROM notifications WHERE user_id = %s ORDER BY id", (user_id,)),
        "devices": _rows(
            "SELECT name, created_at AS turned_on, last_ok_at AS last_notification FROM push_devices WHERE user_id = %s ORDER BY id", (user_id,)),
    }


CSV_SECTIONS = (
    ("TASKS", "tasks", ("id", "parent_id", "title", "subject", "priority", "due_date", "due_time", "recurrence", "estimated_minutes", "completed",
                        "completed_at", "archived_at", "waits_for", "notes", "created_at")),
    ("FOCUS SESSIONS (UTC)", "focus_sessions", ("id", "mode", "status", "started_at", "completed_at", "duration_minutes", "outcome", "task_title", "note")),
    ("CALENDAR EVENTS (UTC)", "events", ("id", "title", "description", "location", "category", "start_time", "end_time", "is_all_day", "source")),
    ("MEMORY REVIEWS (UTC)", "reviews", ("task_title", "reviews_done", "last_reviewed_at", "next_review_at")),
    ("SCHEDULING RULES", "rules", ("name", "kind", "written_as", "code", "is_active", "created_at")),
    ("SYLLABIX AI CHATS (UTC)", "chats", ("conversation", "title", "created_at", "said_by", "text")),
    ("NOTEPAD", "notepad", ("text",)),
    ("ACHIEVEMENTS", "achievements", ("title", "description", "earned_at")),
    ("FEEDBACK (UTC)", "feedback", ("created_at", "kind", "message", "route")),
    ("NOTIFICATIONS (UTC)", "notifications", ("created_at", "title", "body", "read_at")),
    ("DEVICES WITH NOTIFICATIONS (UTC)", "devices", ("name", "turned_on", "last_notification")),
)


def _as_csv(export):
    def line(cells):
        buffer = io.StringIO()
        csv.writer(buffer).writerow(cells)
        return buffer.getvalue()
    export["notepad"] = [{"text": export["notepad"]}] if export["notepad"] else []
    for title, name, columns in CSV_SECTIONS:
        yield line([title]) + line(columns)
        for row in export[name]:
            yield line(_csv_safe(row.get(column)) for column in columns)
        yield line([])


def _as_json(export):
    """The same as ``json.dumps(export, indent=2)``, row by row."""
    def written(value, deep):
        return json.dumps(value, indent=2, default=str).replace("\n", "\n" + "  " * deep)
    before = "{"
    for name, value in export.items():
        yield f"{before}\n  {json.dumps(name)}: "
        if isinstance(value, Generator):
            start = "["
            for row in value:
                yield f"{start}\n    {written(row, 2)}"
                start = ","
            yield "[]" if start == "[" else "\n  ]"
        else:
            yield written(value, 1)
        before = ","
    yield "\n}"


def _in_larger_pieces(pieces):
    kept, size = [], 0
    for piece in pieces:
        kept.append(piece)
        size += len(piece)
        if size > 50_000:
            yield "".join(kept)
            kept, size = [], 0
    yield "".join(kept)


@settings_bp.route("/settings/export", methods=["GET"])
@require_auth
def export_data(user_id):
    conn, kind = db.get_db(), "json" if request.args.get("format", "").lower() == "json" else "csv"
    stamp = datetime.now(user_zone(conn, user_id)).strftime("%Y%m%d")
    with contextlib.ExitStack() as place:
        if not place.enter_context(throttle.waiting()):             # for a browser with a bad connection
            throttle.busy()
        export = _collect_export(conn, user_id)
        response = Response(stream_with_context(_in_larger_pieces(_as_json(export) if kind == "json" else _as_csv(export))),
                            mimetype="application/json" if kind == "json" else "text/csv",
                            headers={"Content-Disposition": f"attachment; filename=syllabix-export-{stamp}.{kind}"})
        response.call_on_close(place.pop_all().close)
        return response
