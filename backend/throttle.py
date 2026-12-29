"""Small PostgreSQL-backed rate limiter: the public auth endpoints, and work that keeps a processor busy.

Why not an in-memory counter? Gunicorn runs several workers, so a per-process
counter lets an attacker multiply their allowance by the worker count. A table
shared by every worker avoids that without adding a dependency.

Behaviour
---------
* ``acquire`` counts and records in one step under a lock, before the work it stands for: of requests that
  arrive together, only as many pass as there are slots. ``check`` + ``record`` is for limits on failures.
* Keys (IP addresses, emails) are stored only as salted SHA-256 digests, and
  rows are purged after a day.
* The limiter fails *open*: if the database call fails, the request is allowed
  and the error is logged. A throttle outage must never lock people out of
  logging in.

Client IP
---------
Behind a reverse proxy ``request.remote_addr`` is the proxy, so every visitor
would share one bucket. We read ``X-Forwarded-For`` and take the entry added by
the Nth trusted proxy from the right (``TRUSTED_PROXY_COUNT``, default 1; set
0 to ignore the header). Entries further left are client-supplied and ignored.
If that number is wrong, the log says so (``_check_proxies``).
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import ipaddress
import logging
import random
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone

from flask import abort, current_app, g, has_request_context, request

import auth
import config
import db
from api import api_error

logger = logging.getLogger("syllabix.throttle")

_PURGE_AFTER = timedelta(days=1)
_fewest: float | None = None    # addresses in X-Forwarded-For, of all the requests that this process has compared (_check_proxies)


def _utc_now() -> datetime:
    # Matches the app's convention: naive UTC in TIMESTAMP WITHOUT TIME ZONE.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def client_ip() -> str:
    trusted = config.trusted_proxies()
    parts = [p.strip() for p in request.headers.get("X-Forwarded-For", "").split(",") if p.strip()]
    if config.is_production():
        _check_proxies(len(parts), trusted)
    if 0 < trusted <= len(parts):
        return parts[-trusted]
    return request.remote_addr or "unknown"


def _check_proxies(count: int, trusted: int) -> None:
    """Does ``TRUSTED_PROXY_COUNT`` fit this host? Nobody would notice a wrong one: it only takes different visitors for the same, until
    one of them has to wait an hour because others have signed up. So the log says what it should be, without any address.

    Every proxy adds one address. A visitor can add more, but can't take any away: so the fewest that have been seen are right, and
    a line that somebody has caused with an invented header is put right by the next request."""
    global _fewest
    before, now = _fewest, count if count or not trusted else float("inf")      # without the header: every other request knows more
    if before is not None and now >= before:
        return
    _fewest = now
    if count == trusted:
        if before is not None:
            logger.warning("TRUSTED_PROXY_COUNT=%d is right after all. The earlier request had more addresses in X-Forwarded-For than the "
                           "proxies add, or came past them.", trusted)
    elif count:
        logger.warning("TRUSTED_PROXY_COUNT is %d, but X-Forwarded-For has %d address%s. Set it to %d, or visitors use up each other's "
                       "logins and sign-ups.", trusted, count, "" if count == 1 else "es", count)
    else:
        logger.warning("X-Forwarded-For is missing. The proxy in front has to set it, or visitors use up each other's logins and sign-ups. "
                       "(If there is no proxy, set TRUSTED_PROXY_COUNT=0.)")


def visitor() -> str:
    """Where a request comes from, for limits on people nobody knows. An IPv6 connection has 2**64 addresses of its own and
    can take a new one every time, so there it is the network."""
    ip = client_ip()
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    address = getattr(address, "ipv4_mapped", None) or address
    return str(address if address.version == 4 else ipaddress.IPv6Network((int(address), 64), strict=False))


def who(user_id):
    """Whose allowance a request uses up: that of the account. Guests of the demo share one for each place they come from,
    or a new demo would bring a new allowance."""
    return f"guests at {visitor()}" if auth.is_guest() else user_id


def _digest(key) -> str:
    material = f"{current_app.secret_key}|throttle|{str(key).strip().lower()}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _wait(conn, bucket, key, limit, window_seconds) -> int:
    now, window = _utc_now(), timedelta(seconds=window_seconds)
    # The newest hit but limit - 1 has to expire before another one is allowed.
    blocking = conn.execute(
        """SELECT created_at FROM auth_throttle
            WHERE bucket = %s AND key = %s AND created_at > %s
            ORDER BY created_at DESC OFFSET %s LIMIT 1""",
        (bucket, _digest(key), now - window, limit - 1),
    ).fetchone()
    return max(1, int((blocking["created_at"] + window - now).total_seconds()) + 1) if blocking else 0


def _insert(conn, bucket, key) -> None:
    now = _utc_now()
    conn.execute(
        "INSERT INTO auth_throttle (bucket, key, created_at) VALUES (%s, %s, %s)",
        (bucket, _digest(key), now),
    )
    if random.random() < 0.02:  # opportunistic cleanup
        conn.execute("DELETE FROM auth_throttle WHERE created_at < %s", (now - _PURGE_AFTER,))


def _give_up(message: str) -> int:
    logger.warning(message, exc_info=True)
    try:
        db.get_db().rollback()
    except Exception:  # noqa: BLE001
        pass
    return 0


def check(bucket: str, key, limit: int, window_seconds: int) -> int:
    """Return 0 if under the limit, else the seconds until a slot frees up."""
    try:
        return _wait(db.get_db(), bucket, key, limit, window_seconds)
    except Exception:  # noqa: BLE001 - fail open
        return _give_up("Throttle check failed; allowing request.")


def record(bucket: str, key) -> None:
    """Record one hit against ``bucket``/``key``."""
    try:
        conn = db.get_db()
        _insert(conn, bucket, key)
        conn.commit()
    except Exception:  # noqa: BLE001 - fail open
        _give_up("Throttle record failed.")


def acquire(*limits) -> int:
    """Take a slot of every ``(bucket, key, limit, window_seconds)`` and return 0, or take none of them and
    return the seconds until all of them have one."""
    try:
        conn = db.get_db()
        for bucket, key in sorted((bucket, _digest(key)) for bucket, key, _limit, _window in limits):
            db.lock(conn, f"throttle:{bucket}", key)
        wait = max(_wait(conn, *limit) for limit in limits)
        if not wait:
            for bucket, key, _limit, _window in limits:
                _insert(conn, bucket, key)
        conn.commit()
        return wait
    except Exception:  # noqa: BLE001 - fail open
        return _give_up("Throttle acquire failed; allowing request.")


def release(bucket: str, key) -> None:
    """Give the last slot back: it turned out not to count (a login that worked)."""
    try:
        conn = db.get_db()
        conn.execute(
            """DELETE FROM auth_throttle WHERE id =
                   (SELECT id FROM auth_throttle WHERE bucket = %s AND key = %s
                     ORDER BY created_at DESC, id DESC LIMIT 1 FOR UPDATE SKIP LOCKED)""",
            (bucket, _digest(key)),
        )
        conn.commit()
    except Exception:  # noqa: BLE001
        _give_up("Throttle release failed.")


def quota_error(what: str, user_id: int, per_minute: int, per_day: int):
    """For work that keeps a processor busy: None (which takes a slot), or what to tell the student."""
    wait = acquire((f"{what}/minute", who(user_id), per_minute, 60), (f"{what}/day", who(user_id), per_day, 24 * 60 * 60))
    if not wait:
        return None
    if wait < 120:
        return f"Too many {what} in a short period. Please wait a moment and try again."
    return f"You’ve asked for a lot of {what} today. Try again tomorrow."


_plans = Counter()              # who is having how many made right now


def three_at_a_time(view):
    """For a view that plans, which keeps a processor busy: three at a time for each student, over all of these views. A page asks for one and waits for
    it. The quotas count minutes: a dozen at the same moment would be fine for them, and leave nothing for everybody else."""
    @functools.wraps(view)
    def shown(user_id, *args, **kwargs):
        whose = who(user_id)
        with _count:
            if _plans[whose] >= 3:
                return api_error("Another plan is still being made. Give it a moment.", "PLAN_RUNNING", 429)
            _plans[whose] += 1
        try:
            return view(user_id, *args, **kwargs)
        finally:
            with _count:
                _plans[whose] -= 1
                if not _plans[whose]:
                    del _plans[whose]
    return shown


KEPT_FREE = 4                   # threads of each process
PATIENCE = 20                   # seconds
_places = max(1, config.web_threads() - KEPT_FREE)
_waits = Counter()              # who has how many of them
_count, _turn = threading.Lock(), threading.Lock()


@contextlib.contextmanager
def waiting():
    """Around work that waits for somebody else's server: for an answer of the AI, or for a calendar. All that time it keeps one of our
    threads, and some of them have to be left for everybody else. ``with waiting() as may``: False if too many are waiting already, or
    this student has half of the places."""
    student = g.get("_auth_user_id") if g else None
    whose = who(student) if student is not None and has_request_context() else student
    with _count:
        may = _waits.total() < _places and _waits[whose] < max(1, _places // 2)
        _waits[whose] += may
    try:
        yield may
    finally:
        with _count:
            _waits[whose] -= may
            if not _waits[whose]:
                del _waits[whose]


def busy():
    abort(503, "Syllabix is busy right now. Please try again in a moment.")


@contextlib.contextmanager
def alone():
    """Around work that takes a lot of memory: one after the other. Side by side it would take as long, and a dozen together need more than a
    small server has. Whoever would have to wait for too long is asked to try again (503)."""
    db.release_db()             # nobody waits with a connection, or with something locked in the database
    with waiting() as may:
        if not may or not _turn.acquire(timeout=PATIENCE):
            busy()
        try:
            yield
        finally:
            _turn.release()


def retry_message(seconds: int, why: str = "Too many attempts") -> str:
    if seconds >= 3600:
        wait = f"{(seconds + 3599) // 3600} hour" + ("s" if seconds > 3600 else "")
    elif seconds >= 60:
        minutes = (seconds + 59) // 60
        wait = f"{minutes} minute" + ("s" if minutes != 1 else "")
    else:
        wait = f"{seconds} seconds"
    return f"{why}. Please try again in {wait}."


def refusal(seconds: int):
    """The answer to a script that asked too often."""
    return (*api_error(retry_message(seconds), "RATE_LIMITED", 429, retry_after=seconds), {"Retry-After": str(seconds)})
