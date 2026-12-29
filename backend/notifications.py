"""Notices and the devices that show them: what is stored, and the routes. (reminders.py knows what there is to tell, reminder_clock.py
sends it out while nobody has Syllabix open, web_push.py speaks with the browsers, static/notify.js is the bell on every page.)

    GET  /api/notifications                       what the bell shows; also looks whether there is something new
    POST /api/notifications/read                  everything up to {id} has been seen
    GET  /notifications/<id>                      a tap on one: marks it as read and goes where it belongs
    POST /api/notifications/mute                  {name, muted}: a course or an event the student doesn't want to hear about
    POST /api/notifications/break                 {seconds}: the break of the focus timer has begun, or is over early (null)
    GET  /api/notifications/devices               the browsers that show them
    POST /api/notifications/devices               this browser wants to, {endpoint, keys, touch}
    POST /api/notifications/devices/<id>/remove   that one doesn't any more
    POST /api/notifications/devices/test          a try, on this one
    POST /api/notifications/devices/renew         a browser has a new address; it asks by itself, so there may be nobody logged in
    GET  /reminders/stop/<token>                  the link in every reminder that comes by mail. (POST does it)
    GET  /service-worker.js                       the part of static/notify.js that is awake while Syllabix is closed
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import requests
from flask import Blueprint, current_app, jsonify, redirect, render_template, request, session

import config
import db
import email_service
import reminders
import settings_store
import throttle
import web_push
import weekly_reset
from api import api_error, json_body, truthy, whole_number
from auth import get_authenticated_user_id, is_guest, require_auth, require_auth_page, same_secret
from calendar_providers import PROVIDER_LABELS
from scheduling_data import STUDY_BLOCK_SOURCES, event_span, task_deadline
from timezones import count, minutes_of_day, parse_utc, plausible, utc_iso, utc_text, week_start, zone

notifications_bp = Blueprint("notifications", __name__)
logger = logging.getLogger("syllabix.notifications")

SHOWN = 30                                      # by the bell
MOST_DEVICES = 10                               # of one student; the one that was quiet for the longest time makes room
LONGEST_BREAK = 3 * 60 * 60
WITH_DEVICE, BY_MAIL, NOBODY = timedelta(minutes=5), timedelta(hours=1), timedelta(hours=6)       # the longest time until the next look
TESTS = (6, 60)                                 # in so many seconds
RENEWALS = (30, 60 * 60)


def right_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# What is known about a student (the only place that reads it from the database)
# ---------------------------------------------------------------------------

class Reach(NamedTuple):
    """How a student can be reached who doesn't have Syllabix open."""
    devices: list[int]
    mail: bool


def wants_mail(user, settings, devices) -> bool:
    """Only to an address that has been confirmed: any other may be a stranger's."""
    wish = settings["notify_mail"]
    return bool((wish == "always" or wish == "fallback" and not devices) and user["email"] and user["email_verified"] and not user["is_demo"]
                and email_service.is_configured() and config.base_url())


def _rows(conn, user_ids, now):
    """All that the reminders of these students are made of: their accounts, and ``{what: {user id: rows}}``, a query for each."""
    users = conn.execute(
        """SELECT u.id, u.email, u.email_verified, u.is_demo, u.timezone, u.preferences, c.break_ends_at
             FROM users u LEFT JOIN reminder_clock c ON c.user_id = u.id WHERE u.id = ANY(%s)""", (user_ids,)).fetchall()
    params = {
        "students": user_ids, "guests": [u["id"] for u in users if u["is_demo"]],       # (the sample semester counts for nobody else)
        "yesterday": (now - timedelta(days=1)).date().isoformat(), "in_three_days": (now + timedelta(days=3)).date().isoformat(),
        "since": utc_text(now - timedelta(days=1)), "till": utc_text(now + timedelta(days=2)), "in_two_days": now + timedelta(days=2), "blocks": list(STUDY_BLOCK_SOURCES),
        "a_minute_ago": utc_text(now - timedelta(minutes=1)),
    }
    queries = {
        "devices": """
            SELECT d.user_id, d.id FROM push_devices d JOIN users u ON u.id = d.user_id AND u.session_version = d.session_version
             WHERE d.user_id = ANY(%(students)s) ORDER BY d.id""",
        # A step that is due together with its task needs no word of its own.
        "tasks": """
            SELECT t.user_id, t.id, t.title, t.subject, t.due_date, t.due_time, GREATEST(t.created_at, t.updated_at) AS touched
              FROM planner_tasks t LEFT JOIN planner_tasks p ON p.id = t.parent_id AND p.is_deleted = 0 AND p.completed = 0
             WHERE t.user_id = ANY(%(students)s) AND t.is_deleted = 0 AND t.completed = 0 AND t.remind
               AND t.due_date BETWEEN %(yesterday)s AND %(in_three_days)s AND (NOT t.is_sample OR t.user_id = ANY(%(guests)s))
               AND (t.due_date, COALESCE(t.due_time, '23:59')) IS DISTINCT FROM (p.due_date, COALESCE(p.due_time, '23:59'))
             ORDER BY t.priority, t.id""",
        "events": """
            SELECT e.user_id, e.id, e.title, e.location, e.category, e.start_time, e.end_time, e.is_all_day, e.planner_task_id, c.provider,
                   t.subject, GREATEST(e.created_at, e.updated_at) AS touched, e.planner_task_id IS NOT NULL AND e.source = ANY(%(blocks)s) AS is_block,
                   t.remind AND t.completed = 0 AND t.is_deleted = 0 AS counts
              FROM events e LEFT JOIN calendar_connections c ON c.id = e.connection_id
                            LEFT JOIN planner_tasks t ON t.id = e.planner_task_id AND t.user_id = e.user_id
             WHERE e.user_id = ANY(%(students)s) AND e.is_deleted = 0 AND e.start_time >= %(since)s AND e.start_time < %(till)s
               AND (c.id IS NULL OR c.is_visible) AND (NOT e.is_sample OR e.user_id = ANY(%(guests)s))
             ORDER BY e.start_time, e.id""",
        "reviews": """
            SELECT s.user_id, t.id, t.title, t.subject, t.due_date, t.due_time, s.next_review_at, s.updated_at AS touched
              FROM fsrs_states s JOIN planner_tasks t ON t.id = s.task_id
             WHERE s.user_id = ANY(%(students)s) AND t.is_deleted = 0 AND t.completed = 0 AND t.remind
               AND s.next_review_at < %(in_two_days)s AND (NOT t.is_sample OR t.user_id = ANY(%(guests)s))
             ORDER BY s.next_review_at, t.id""",
        "sessions": """
            SELECT DISTINCT ON (user_id) user_id, id, status, started_at, paused_at, completed_at, total_paused_seconds, planned_minutes, task_id
              FROM focus_sessions
             WHERE user_id = ANY(%(students)s) AND (status = 'active' OR status = 'completed' AND completed_at >= %(a_minute_ago)s)
             ORDER BY user_id, id DESC""",
        "calendars": """
            SELECT user_id, id, provider, display_name, COALESCE(last_error_at, updated_at) AS broken, COALESCE(last_synced_at, created_at) AS worked
              FROM calendar_connections WHERE user_id = ANY(%(students)s) AND status = 'needs_reauth' ORDER BY id""",
    }
    found = {what: {} for what in queries}
    for what, query in queries.items():
        for row in conn.execute(query, params).fetchall():
            found[what].setdefault(row["user_id"], []).append(row)
    return users, found


def _student(conn, user, found, now):
    """``(reminders.Student, Reach)`` out of these rows."""
    def rows(what):
        return found[what].get(user["id"], ())
    tz, settings = zone(user["timezone"], timezone.utc), settings_store.kept_in_preferences(user["preferences"])
    devices = [row["id"] for row in rows("devices")]
    blocks, events = _events(rows("events"), settings, tz)
    session_now, finished = _sessions(rows("sessions"))
    return reminders.Student(
        tz=tz, settings=settings, tasks=_tasks(rows("tasks"), settings, tz), blocks=blocks, events=events,
        reviews=_reviews(rows("reviews"), settings, tz, now), session=session_now, finished=finished, break_ends_at=user["break_ends_at"],
        last_week=_last_week(conn, user["id"], settings, now.astimezone(tz)),
        calendars=tuple(reminders.Calendar(row["id"], row["display_name"] or PROVIDER_LABELS[row["provider"]], parse_utc(row["broken"]),
                                           parse_utc(row["worked"])) for row in rows("calendars")),
    ), Reach(devices, wants_mail(user, settings, devices))


def _muted(settings, *names):
    """Does the student want to hear nothing about this course, or about events with this name?"""
    quiet = {name.casefold() for name in settings["notify_muted"]}
    return bool(quiet) and any(" ".join((name or "").split()).casefold() in quiet for name in names)


def _tasks(rows, settings, tz):
    found = ((row, task_deadline(row["due_date"], row["due_time"], tz)) for row in rows if not _muted(settings, row["subject"]))
    return tuple(reminders.Task(row["id"], row["title"], row["subject"], due.astimezone(timezone.utc), parse_utc(row["touched"]))
                 for row, due in found if due and plausible(due))


def _reviews(rows, settings, tz, now):
    out = []
    for row in rows:
        exam = task_deadline(row["due_date"], row["due_time"], tz)
        if not _muted(settings, row["subject"]) and not (exam and exam <= now):                    # nobody has to learn for an exam that is over
            out.append(reminders.Task(row["id"], row["title"], row["subject"], row["next_review_at"], row["touched"]))
    return tuple(out)


def _events(rows, settings, tz):
    """``(study blocks, everything else)``"""
    blocks, others = [], []
    for row in rows:
        span, course = event_span(row, tz), row["subject"] if row["is_block"] else row["category"]
        if span is None or _muted(settings, row["title"], course if row["is_block"] or course != "General" else ""):      # (that is what no category means)
            continue
        elsewhere = row["provider"] not in (None, "ics")            # Google, Outlook and iCloud have reminders of their own
        if not (row["counts"] if row["is_block"] else settings["notify_connected"] or not elsewhere):
            continue
        whole_day = bool(row["is_all_day"] or len(row["start_time"]) == 10)
        (blocks if row["is_block"] else others).append(reminders.Event(
            row["id"], row["title"], *(moment.astimezone(timezone.utc) for moment in span), parse_utc(row["touched"]), whole_day,
            row["location"] or "", row["planner_task_id"], row["subject"] or ""))
    return tuple(blocks), tuple(others)


def _sessions(rows):
    """``(the focus session that is going on, the one that has just been finished)``: at most one of them."""
    for row in rows:
        ends = None
        if row["planned_minutes"] and not row["paused_at"]:
            ends = parse_utc(row["started_at"]) + timedelta(minutes=row["planned_minutes"], seconds=row["total_paused_seconds"] or 0)
        found = reminders.Session(row["id"], ends, row["task_id"])
        if row["status"] == "active":
            return found, None
        if ends and parse_utc(row["completed_at"]) >= ends - timedelta(seconds=2):      # (else they have stopped early, and know that)
            return None, found
    return None, None


def _last_week(conn, user_id, settings, now):
    """What the Weekly Reset would show, in a few words. Only looked up when it is about to be told."""
    today = now.date()
    if today != week_start(today, settings["week_start"]) or now.hour * 60 + now.minute < minutes_of_day(settings["weekly_at"]):
        return ""
    card = weekly_reset.card(conn, user_id, now, settings) if settings["notify"] and settings["notify_weekly"] else None
    if card is None:
        return ""
    return card["headline"] + (f". {count(card['left'], 'task')} from before {'is' if card['left'] == 1 else 'are'} still open." if card["left"] else ".")


# ---------------------------------------------------------------------------
# Looking whether there is something to tell
# ---------------------------------------------------------------------------

def look(conn, user_ids, now, *, open_here=False, claim=None):
    """Write down what these students are to be told by now, once, with a row in the outbox for every way to reach them, and when to
    look again. ``open_here``: they have Syllabix open and see the bell. Else only what can reach them counts. ``claim``: see
    ``look_again``. Commits."""
    told = {(row["user_id"], row["key"]) for row in conn.execute(
        "SELECT user_id, key FROM notifications WHERE user_id = ANY(%s) AND until > %s", (user_ids, now)).fetchall()}
    users, found = _rows(conn, user_ids, now)
    for user in users:
        user_id = user["id"]
        try:
            with conn.transaction():
                student, reach = _student(conn, user, found, now)
                notices = reminders.plan(student, now)
                elsewhere = [n for n in notices if reach.devices or reach.mail and n.kind in reminders.MAILED]
                for notice in reminders.due(student, notices if open_here else elsewhere, now):
                    if (user_id, notice.key) not in told:
                        _tell(conn, user_id, notice, reach, now)
                longest = now + (WITH_DEVICE if reach.devices else BY_MAIL if reach.mail else NOBODY)
                look_again(conn, [user_id], min(reminders.next_look(student, elsewhere, now) or longest, longest), claim)
        except Exception:  # noqa: BLE001 - something odd in one account must not keep the others from their reminders
            logger.exception("Could not find out what to remind student %s of", user_id)
            look_again(conn, [user_id], now + BY_MAIL, claim)
    conn.commit()


def _tell(conn, user_id, notice, reach, now):
    row = conn.execute(
        """INSERT INTO notifications (user_id, kind, key, title, body, lines, discreet, url, until, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT ON CONSTRAINT notifications_once DO NOTHING RETURNING id""",
        (user_id, notice.kind, notice.key, notice.title, notice.body, list(notice.lines), notice.discreet, notice.url, notice.until, now)).fetchone()
    if row is None:                                                 # another process was quicker
        return
    conn.execute("""INSERT INTO notification_outbox (notification_id, device_id, try_at)
                    SELECT %s, id, %s FROM push_devices WHERE id = ANY(%s) FOR KEY SHARE""", (row["id"], now, reach.devices))      # (one may be gone by now)
    if reach.mail and notice.kind in reminders.MAILED:
        conn.execute("INSERT INTO notification_outbox (notification_id, try_at) VALUES (%s, %s)", (row["id"], now))


def look_again(conn, user_ids, at, claim=None):
    """The clock looks after these students at this moment, if there isn't an earlier one already. ``claim``: the moment that it has only put
    there to keep others off while it looks."""
    conn.execute("""INSERT INTO reminder_clock (user_id, look_at) SELECT id, %s FROM users WHERE id = ANY(%s) AND NOT is_demo
                    ON CONFLICT (user_id) DO UPDATE SET look_at = LEAST(NULLIF(reminder_clock.look_at, %s::timestamptz), EXCLUDED.look_at)""",
                 (at, user_ids, claim))


UNREAD = "read_at IS NULL AND until > %s AND kind <> 'timer_end'"       # what is over by now doesn't matter any more


def message(notice, settings, unread) -> bytes:
    """What goes to a device: a declarative push message (https://w3c.github.io/push-api/#declarative-push-message). Safari can show it and open
    its address without us. For all others static/service-worker.js does that, with what is in ``data``."""
    discreet, url = not settings["notify_details"], f"/notifications/{notice['id']}" if notice["id"] else notice["url"]
    return json.dumps({"web_push": 8030, "mutable": True, "notification": {
        "title": notice["discreet"] if discreet else notice["title"], "body": "" if discreet else notice["body"], "navigate": config.base_url() + url,
        "tag": "syllabix-timer" if notice["kind"] == "timer_end" else f"syllabix-{notice['id']}", "silent": not settings["notify_sound"],
        "data": {"url": url, "page": notice["url"], "unread": unread},
    }}, ensure_ascii=False).encode()


# ---------------------------------------------------------------------------
# The bell
# ---------------------------------------------------------------------------

@notifications_bp.app_context_processor
def inject_bell():
    return {"bell": bell}


def bell():
    """What the bell on a page knows before it asks (partials/bell.html, only where somebody is logged in)."""
    user_id, conn = get_authenticated_user_id(), db.get_db()
    row = conn.execute(f"SELECT max(id) AS newest, count(*) FILTER (WHERE {UNREAD}) AS unread FROM notifications WHERE user_id = %s",
                       (right_now(), user_id)).fetchone()
    return {"key": "" if is_guest() else web_push.public_key(), "on": _this_device(conn, user_id) is not None,
            "student": user_id, "newest": row["newest"] or 0, "unread": row["unread"]}


@notifications_bp.route("/api/notifications", methods=["GET"])
@require_auth
def index(user_id):
    conn, now = db.get_db(), right_now()
    look(conn, [user_id], now, open_here=True)
    rows = conn.execute(
        """SELECT id, kind, title, body, created_at, read_at IS NOT NULL OR until <= %s AS seen FROM notifications
            WHERE user_id = %s AND kind <> 'timer_end' ORDER BY id DESC LIMIT %s""", (now, user_id, SHOWN)).fetchall()
    unread = conn.execute(f"SELECT count(*) AS n FROM notifications WHERE {UNREAD} AND user_id = %s", (now, user_id)).fetchone()["n"]
    return jsonify({"notices": [{**row, "created_at": utc_iso(row["created_at"])} for row in rows], "unread": unread})


@notifications_bp.route("/api/notifications/read", methods=["POST"])
@require_auth
def read(user_id):
    newest = whole_number(json_body().get("id"))
    if newest is None:
        return api_error("Say up to which one.", "VALIDATION_ERROR", 400)
    conn = db.get_db()
    conn.execute("UPDATE notifications SET read_at = %s WHERE user_id = %s AND id <= %s AND read_at IS NULL", (right_now(), user_id, newest))
    conn.commit()
    return jsonify({"success": True})


@notifications_bp.route("/notifications/<int:notice_id>", methods=["GET"])
@require_auth_page
def open_one(user_id, notice_id):
    conn = db.get_db()
    row = conn.execute("UPDATE notifications SET read_at = COALESCE(read_at, %s) WHERE id = %s AND user_id = %s RETURNING url",
                       (right_now(), notice_id, user_id)).fetchone()
    conn.commit()
    return redirect(row["url"] if row else "/dashboard")            # (none: it is a month old, or was for somebody else on this device)


def names(conn, user_id, settings):
    """The courses a student has at the moment and whatever else they have turned off, for the settings."""
    courses = [row["subject"] for row in conn.execute(
        "SELECT DISTINCT subject FROM planner_tasks WHERE user_id = %s AND is_deleted = 0 AND completed = 0 AND subject <> ''", (user_id,)).fetchall()]
    return sorted({name.casefold(): name for name in courses + settings["notify_muted"]}.values(), key=str.casefold)


@notifications_bp.route("/api/notifications/mute", methods=["POST"])
@require_auth
def mute(user_id):
    sent, conn = json_body(), db.get_db()
    name = " ".join(str(sent.get("name") or "").split())
    if not name:
        return api_error("Say what it is about.", "VALIDATION_ERROR", 400)
    conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user_id,))            # two at once would each forget the other's
    names = [n for n in settings_store.get_settings(conn, user_id)["notify_muted"] if n.casefold() != name.casefold()]
    settings, errors = settings_store.apply_changes(conn, user_id, {"notify_muted": names + [name] * truthy(sent.get("muted"))})
    if errors:
        conn.rollback()
        return api_error(errors["notify_muted"], "VALIDATION_ERROR", 400)
    return jsonify({"success": True, "muted": settings["notify_muted"]})


@notifications_bp.route("/api/notifications/break", methods=["POST"])
@require_auth
def on_break(user_id):
    """The page has the timer of a break, but it sleeps when the phone is locked."""
    seconds = json_body().get("seconds")
    length = whole_number(seconds)
    if seconds is not None and (length is None or not 1 <= length <= LONGEST_BREAK):
        return api_error("A break has some seconds, and no more than three hours.", "VALIDATION_ERROR", 400)
    now, conn = right_now(), db.get_db()
    conn.execute("""INSERT INTO reminder_clock (user_id, look_at, break_ends_at) VALUES (%s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET break_ends_at = EXCLUDED.break_ends_at, look_at = EXCLUDED.look_at""",
                 (user_id, now, now + timedelta(seconds=length) if length else None))
    conn.commit()
    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

def _this_device(conn, user_id):
    """The number of the browser that asks, if it shows notifications for this login."""
    row = conn.execute("SELECT id FROM push_devices WHERE id = %s AND user_id = %s AND session_version = %s",
                       (session.get("device"), user_id, session.get("sv", 0))).fetchone()
    return row and row["id"]


def forget_this_device():
    """Whoever logs out here, or logs in as somebody else, gets no more notifications in this browser."""
    if session.get("device"):
        conn = db.get_db()
        conn.execute("DELETE FROM push_devices WHERE id = %s AND user_id = %s", (session.pop("device"), session.get("user_id")))
        conn.commit()


def device_name(agent, touch=False):
    """``Safari on iPhone``, for a list in which the student has to find it again. An iPad says that it is a Mac, but it has a touchscreen."""
    browsers = (("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
                ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("AppleWebKit", "Syllabix app"))
    systems = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone" if "Mobile" in agent else "Android tablet"), ("CrOS", "Chromebook"),
               ("Windows", "Windows"), ("Macintosh", "iPad" if touch else "Mac"), ("Linux", "Linux"))
    browser, system = (next((name for sign, name in signs if sign in agent), "") for signs in (browsers, systems))
    return " on ".join(filter(None, (browser or "Browser", system)))


def _subscription(sent):
    """``(endpoint, p256dh, auth)`` of what a browser has sent, or the reason why not."""
    keys = sent.get("keys") if isinstance(sent.get("keys"), dict) else {}
    endpoint, p256dh, auth = (value if isinstance(value, str) else "" for value in (sent.get("endpoint"), keys.get("p256dh"), keys.get("auth")))
    if not web_push.is_push_service(endpoint):
        return None, "Syllabix doesn’t know where this browser gets its notifications from. Try Chrome, Edge, Firefox or Safari."
    if not web_push.are_keys(p256dh, auth):
        return None, "This browser’s keys can’t be read. Please try again."
    return (endpoint, p256dh, auth), None


@notifications_bp.route("/api/notifications/devices", methods=["GET"])
@require_auth
def devices(user_id):
    conn = db.get_db()
    here = _this_device(conn, user_id)
    rows = conn.execute(
        """SELECT d.id, d.name, d.created_at, d.last_ok_at, d.failing_since IS NOT NULL AS failing FROM push_devices d
             JOIN users u ON u.id = d.user_id AND u.session_version = d.session_version WHERE d.user_id = %s ORDER BY d.id""", (user_id,)).fetchall()
    return jsonify({"devices": [{**row, "created_at": utc_iso(row["created_at"]), "last_ok_at": utc_iso(row["last_ok_at"]), "here": row["id"] == here}
                                for row in rows]})


@notifications_bp.route("/api/notifications/devices", methods=["POST"])
@require_auth
def add_device(user_id):
    sent, conn = json_body(), db.get_db()
    found, error = _subscription(sent)
    if error:
        return api_error(error, "NO_PUSH_SERVICE", 400)
    old = session.get("device")
    session["device"] = conn.execute(                   # the address belongs to this browser. If somebody else was logged in before, it is theirs no longer
        """INSERT INTO push_devices (user_id, session_version, endpoint, p256dh, auth, name) VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (endpoint) DO UPDATE SET user_id = EXCLUDED.user_id, session_version = EXCLUDED.session_version, p256dh = EXCLUDED.p256dh,
                                                auth = EXCLUDED.auth, name = EXCLUDED.name, failing_since = NULL RETURNING id""",
        (user_id, session.get("sv", 0), *found, device_name(request.user_agent.string, truthy(sent.get("touch"))))).fetchone()["id"]
    if old != session["device"]:                        # this browser under its old address
        conn.execute("DELETE FROM push_devices WHERE id = %s AND user_id = %s", (old, user_id))
    conn.execute("""DELETE FROM push_devices WHERE id = ANY(ARRAY(
                        SELECT id FROM push_devices WHERE user_id = %s AND id <> %s ORDER BY COALESCE(last_ok_at, created_at) DESC, id DESC OFFSET %s))""",
                 (user_id, session["device"], MOST_DEVICES - 1))
    conn.commit()
    return devices(), 201


@notifications_bp.route("/api/notifications/devices/<int:device_id>/remove", methods=["POST"])
@require_auth
def remove_device(user_id, device_id):
    conn = db.get_db()
    conn.execute("DELETE FROM push_devices WHERE id = %s AND user_id = %s", (device_id, user_id))
    conn.commit()
    if session.get("device") == device_id:
        session.pop("device")
    return devices()


@notifications_bp.route("/api/notifications/devices/test", methods=["POST"])
@require_auth
def test_device(user_id):
    conn = db.get_db()
    row = conn.execute("SELECT endpoint, p256dh, auth FROM push_devices WHERE id = %s", (_this_device(conn, user_id),)).fetchone()
    if row is None:
        return api_error("Turn notifications on for this device first.", "NO_DEVICE", 409)
    wait = throttle.acquire(("notification_test", user_id, *TESTS))
    if wait:
        return throttle.refusal(wait)
    settings = settings_store.get_settings(conn, user_id)
    sample = {"id": 0, "kind": "test", "title": "It works", "discreet": "It works", "body": "This is how Syllabix reminds you.", "url": "/settings#notifications"}
    db.release_db()                                     # the push service may take its time
    with requests.Session() as http:
        answer = web_push.send(http, row["endpoint"], row["p256dh"], row["auth"], message(sample, settings, 0), seconds=60, urgent=True)
    if answer.outcome == "gone":
        forget_this_device()
        return api_error("This browser has stopped taking notifications. Turn them on once more.", "GONE", 409)
    if answer.outcome != "sent":
        return api_error("The notification service of your browser doesn’t take it right now. Try again in a minute.", "NOT_SENT", 502)
    return jsonify({"success": True})


@notifications_bp.route("/api/notifications/devices/renew", methods=["POST"])
def renew_device():
    """Now and then a push service gives a browser another address, and its service worker says so, whether anybody is logged in there or not.
    It is believed because it knows the old address and its secret: nobody but that browser and this server does."""
    wait = throttle.acquire(("notification_renew", throttle.visitor(), *RENEWALS))
    if wait:
        return throttle.refusal(wait)
    sent, conn = json_body(), db.get_db()
    old = conn.execute("SELECT id, auth FROM push_devices WHERE endpoint = %s FOR UPDATE", (str(sent.get("old") or ""),)).fetchone()
    found, error = _subscription(sent)
    if error or old is None or not same_secret(sent.get("secret"), old["auth"]):
        return api_error("This device isn’t known.", "NO_DEVICE", 404)
    conn.execute("DELETE FROM push_devices WHERE endpoint = %s AND id <> %s", (found[0], old["id"]))
    conn.execute("UPDATE push_devices SET endpoint = %s, p256dh = %s, auth = %s, failing_since = NULL WHERE id = %s", (*found, old["id"]))
    conn.commit()
    return jsonify({"success": True})


@notifications_bp.route("/service-worker.js")
def service_worker():
    """From here and not from /static, because it can only look after pages below its own address."""
    return current_app.send_static_file("service-worker.js")


# ---------------------------------------------------------------------------
# Reminders by mail
# ---------------------------------------------------------------------------

@notifications_bp.route("/reminders/stop/<token>", methods=["GET", "POST"])
def stop_mails(token):
    """As with the newsletter: opening the link only asks, because mail scanners open links, too."""
    status, user_id = email_service.read_stop_token(token)
    if status != "ok":
        return render_template("stop_reminders.html", state="invalid"), 400
    if request.method == "GET":
        return render_template("stop_reminders.html", state="confirm")
    conn = db.get_db()
    settings_store.store(conn, user_id, {"notify_mail": "never"})
    conn.commit()
    return render_template("stop_reminders.html", state="done")
