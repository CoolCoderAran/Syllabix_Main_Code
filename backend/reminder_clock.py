"""The clock of the server: it sees to it that reminders go out while nobody has Syllabix open.

Every process of the web server has a thread for it (gunicorn.conf.py). In each round the thread asks the database which students have
something coming up (``reminder_clock.look_at``), finds out what (notifications.look) and sends what is in the outbox. Then it sleeps until
the next moment that matters, no longer than POLL_SECONDS, or until a student changes something.

Several processes share the work: each takes the rows that nobody else has just taken. If one dies in the middle of it, the others take
over what it had claimed as soon as the claim is over. The unique key of a notice keeps anything from being told twice.

``flask --app backend/app.py send-reminders`` does one round, for cron on a host that puts the web server to sleep.
"""
from __future__ import annotations

import atexit
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from itertools import chain
from typing import NamedTuple

import psycopg
import requests

import db
import email_service
import notifications
import ownership
import reminders
import settings_store
import web_push

logger = logging.getLogger("syllabix.reminders")

POLL_SECONDS = 15
WHILE_BROKEN_SECONDS = 60
TAKE_A_BREATH_SECONDS = 0.5         # after a change: a page often makes several at once
PATIENCE_SECONDS = 5
STUDENTS, MESSAGES = 100, 60        # in one go
SENDERS = 6                         # at the same time. They only wait for somebody else's server
CLAIM = timedelta(minutes=3)        # so long a student or a message belongs to the process that has taken it
FIRST_RETRY, LAST_RETRY = 15, 15 * 60       # seconds: 15, 30, 60 ...
KEEP_NOTICES, GIVE_UP_ON_A_DEVICE = timedelta(days=30), timedelta(days=14)
TIDY_SECONDS = 60 * 60

_lock = threading.Lock()
_thread: threading.Thread | None = None
_wake, _over = threading.Event(), threading.Event()
_changed: set[int] = set()
_tidied = float("-inf")


# ---------------------------------------------------------------------------
# The thread
# ---------------------------------------------------------------------------

def start(app) -> None:
    """Once in every process that serves pages."""
    global _thread
    with _lock:
        if _thread is None:
            _over.clear()
            _thread = threading.Thread(target=_run, args=(app,), name="reminders", daemon=True)
            _thread.start()


def stop() -> None:
    """When the process ends, before its connections to the database do. What is being sent may still arrive."""
    global _thread
    with _lock:
        thread, _thread = _thread, None
    if thread is not None:
        _over.set()
        _wake.set()
        thread.join(PATIENCE_SECONDS)


atexit.register(stop)


def changed(user_id) -> None:
    """This student has just changed something, perhaps when they are to be reminded: look again right away. (app.py calls this after
    every request that changes anything, so nothing else in the app has to know about reminders.)"""
    if _thread is not None:
        with _lock:
            _changed.add(user_id)
        _wake.set()


def _run(app) -> None:
    working = True
    while not _over.is_set():
        try:
            wait, working = tick(app).wait, True
        except Exception as exc:  # noqa: BLE001 - whatever it is, there are reminders to send in a minute
            if working or not db.unreachable(exc):
                logger.warning("Reminders have to wait: %s", type(exc).__name__, exc_info=not db.unreachable(exc))
            wait, working = WHILE_BROKEN_SECONDS, False
        if _wake.wait(wait):
            time.sleep(TAKE_A_BREATH_SECONDS)
        _wake.clear()


class Round(NamedTuple):
    sent: int
    wait: float                 # seconds until the next one


def tick(app, now=None) -> Round:
    """One round. ``now`` is for tests, which don't want to wait until the evening."""
    moment = (lambda: now) if now else notifications.right_now
    with app.app_context():
        db.ensure_schema()
        conn, sent = db.get_db(), 0
        _note_changes(conn, moment())
        while _look_at_some(conn, moment()):
            pass
        while (done := _send_some(moment)) is not None:
            sent += done
        _tidy_up(db.get_db(), moment())
        return Round(sent, _until_the_next(db.get_db(), moment()))


# ---------------------------------------------------------------------------
# Who has something coming up
# ---------------------------------------------------------------------------

def _note_changes(conn, now):
    with _lock:
        students = list(_changed)
        _changed.clear()
    if not students:
        return
    try:
        notifications.look_again(conn, students, now)
        conn.commit()
    except psycopg.Error:                           # they are still to be looked at when the database is back
        with _lock:
            _changed.update(students)
        raise


def _look_at_some(conn, now):
    """True if there may be more."""
    claim = now + CLAIM
    students = [row["user_id"] for row in conn.execute(
        """UPDATE reminder_clock SET look_at = %s WHERE user_id = ANY(ARRAY(
               SELECT user_id FROM reminder_clock WHERE look_at <= %s ORDER BY look_at LIMIT %s FOR UPDATE SKIP LOCKED)) RETURNING user_id""",
        (claim, now, STUDENTS)).fetchall()]
    conn.commit()
    if students:
        notifications.look(conn, students, now, claim=claim)
    return len(students) == STUDENTS


def _until_the_next(conn, now):
    row = conn.execute("SELECT min(look_at) AS at FROM reminder_clock").fetchone()
    conn.commit()
    return min(max((row["at"] - now).total_seconds(), 0.0), POLL_SECONDS) if row["at"] else POLL_SECONDS


def _tidy_up(conn, now):
    global _tidied
    if time.monotonic() < _tidied + TIDY_SECONDS:
        return
    _tidied = time.monotonic()
    conn.execute("DELETE FROM notifications WHERE created_at < %s", (now - KEEP_NOTICES,))
    conn.execute("""DELETE FROM push_devices d USING users u
                     WHERE u.id = d.user_id AND (d.session_version <> u.session_version OR d.failing_since < %s)""", (now - GIVE_UP_ON_A_DEVICE,))
    ownership.forget_passwords(conn, now)
    conn.commit()


# ---------------------------------------------------------------------------
# The outbox
# ---------------------------------------------------------------------------

class Job(NamedTuple):
    """One message, ready to go. ``mail`` or the rest."""
    id: int
    device_id: int | None = None
    mail: dict | None = None
    endpoint: str = ""
    p256dh: str = ""
    auth: str = ""
    message: bytes = b""
    seconds: int = 0
    urgent: bool = False
    topic: str = ""


def _send_some(moment):
    """How many messages have gone out, or None if there were none to send."""
    now, conn = moment(), db.get_db()
    claimed = [row["id"] for row in conn.execute(
        """UPDATE notification_outbox SET attempts = attempts + 1, try_at = %s WHERE id = ANY(ARRAY(
               SELECT id FROM notification_outbox WHERE try_at <= %s ORDER BY try_at, id LIMIT %s FOR UPDATE SKIP LOCKED)) RETURNING id""",
        (now + CLAIM, now, MESSAGES)).fetchall()]
    conn.commit()
    if not claimed:
        return None
    rows = {row["id"]: row for row in conn.execute(
        """SELECT o.id, o.device_id, o.attempts, n.id AS notice_id, n.user_id, n.kind, n.title, n.body, n.lines, n.discreet, n.url, n.until, n.read_at,
                  d.endpoint, d.p256dh, d.auth, d.session_version IS NOT DISTINCT FROM u.session_version AS logged_in, u.email, u.email_verified, u.is_demo,
                  u.preferences, (SELECT count(*) FROM notifications x WHERE x.user_id = u.id AND x.read_at IS NULL AND x.until > %s
                                     AND x.kind <> 'timer_end') AS unread,
                  (SELECT count(*) FROM push_devices x WHERE x.user_id = u.id AND x.session_version = u.session_version) AS devices
             FROM notification_outbox o JOIN notifications n ON n.id = o.notification_id JOIN users u ON u.id = n.user_id
                  LEFT JOIN push_devices d ON d.id = o.device_id
            WHERE o.id = ANY(%s)""", (now, claimed)).fetchall()}
    conn.commit()
    jobs = {}
    for row in rows.values():
        try:
            job = _job(row, now)
        except Exception:  # noqa: BLE001 - something odd in one message must not keep the others
            logger.exception("Could not write reminder %s", row["notice_id"])
            job = None
        if job:
            jobs[job.id] = job
    db.release_db()                                         # others may use the connection while we wait for the push services
    results = {}
    if jobs:
        queues = [list(jobs.values())[i::SENDERS] for i in range(min(SENDERS, len(jobs)))]
        with ThreadPoolExecutor(len(queues), thread_name_prefix="reminder-sender") as pool:
            results = dict(chain.from_iterable(pool.map(_send_all, queues)))
    _note_results(db.get_db(), rows, results, moment())
    return sum(answer.outcome == "sent" for answer in results.values())


def _job(row, now):
    """None for what has become pointless since it was put there."""
    settings = settings_store.kept_in_preferences(row["preferences"])
    if row["read_at"] or row["until"] <= now or not settings["notify"]:
        return None
    if row["device_id"] is None:
        if not notifications.wants_mail(row, settings, row["devices"]):
            return None
        return Job(row["id"], mail=email_service.reminder_mail(row["email"], row["user_id"], row, details=settings["notify_details"],
                                                               only_way=settings["notify_mail"] == "fallback"))
    if not row["logged_in"]:
        return None
    timer = row["kind"] == "timer_end"
    return Job(row["id"], row["device_id"], None, row["endpoint"], row["p256dh"], row["auth"],
               notifications.message({**row, "id": row["notice_id"]}, settings, row["unread"]), int((row["until"] - now).total_seconds()),
               row["kind"] in reminders.URGENT, "timer" if timer else "")


def _send_all(jobs):
    """(outbox row, what became of it) for each. Runs beside others, without the database."""
    down, results = set(), []
    with requests.Session() as http:
        for job in jobs:
            service = "mail" if job.mail else web_push.origin(job.endpoint)
            answer = web_push.UNREACHABLE if service in down else _send(http, job)
            if answer is web_push.UNREACHABLE:
                down.add(service)                           # nobody waits ten seconds for each of its messages
            results.append((job.id, answer))
    return results


def _send(http, job):
    if job.mail is None:
        return web_push.send(http, job.endpoint, job.p256dh, job.auth, job.message, seconds=job.seconds, urgent=job.urgent, topic=job.topic)
    try:
        email_service.send_now(job.mail)
        return web_push.SENT
    except Exception as exc:  # noqa: BLE001 - every mail server has its own. Not the message: it may repeat the address
        refused = email_service.refused(exc)
        if refused == "for good":
            logger.warning("A reminder by mail was refused: %s", type(exc).__name__)
            return web_push.REFUSED
        logger.warning("A reminder by mail has to wait: %s", type(exc).__name__)
        return web_push.Answer("later") if refused else web_push.UNREACHABLE            # (the first one keeps nobody else waiting)


def _note_results(conn, rows, results, now):
    """What is done or pointless leaves the outbox. The rest is tried again, less and less often, until it doesn't matter any more."""
    done, worked, failing, gone = [], [], [], []
    for row in rows.values():
        answer = results.get(row["id"])
        if answer and answer.outcome == "later":
            again = now + timedelta(seconds=max(answer.wait, min(FIRST_RETRY * 2 ** (row["attempts"] - 1), LAST_RETRY)))
            if again < row["until"]:
                conn.execute("UPDATE notification_outbox SET try_at = %s WHERE id = %s", (again, row["id"]))
                continue
        done.append(row["id"])
        if answer and row["device_id"]:
            {"sent": worked, "gone": gone, "refused": failing}.get(answer.outcome, []).append(row["device_id"])
    conn.execute("UPDATE push_devices SET last_ok_at = %s, failing_since = NULL WHERE id = ANY(%s)", (now, worked))
    conn.execute("UPDATE push_devices SET failing_since = COALESCE(failing_since, %s) WHERE id = ANY(%s)", (now, failing))
    if gone:
        conn.execute("DELETE FROM push_devices WHERE id = ANY(%s)", (gone,))
        for row in rows.values():                           # it was the last device: then this one still goes by mail, if the student hasn't said no
            if row["device_id"] in gone and row["kind"] in reminders.MAILED:
                conn.execute("""INSERT INTO notification_outbox (notification_id, try_at) SELECT %s, %s
                                 WHERE NOT EXISTS (SELECT 1 FROM notification_outbox WHERE notification_id = %s)
                                   AND NOT EXISTS (SELECT 1 FROM push_devices WHERE user_id = %s)""",
                             (row["notice_id"], now, row["notice_id"], row["user_id"]))
    conn.execute("DELETE FROM notification_outbox WHERE id = ANY(%s)", (done,))
    conn.commit()
