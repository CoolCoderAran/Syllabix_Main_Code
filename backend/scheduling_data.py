"""Load scheduler inputs from PostgreSQL. The student's preferences for them are settings like all others (settings_store.py,
section "scheduling")."""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from functools import cache

import settings_store
import study_hours
import telemetry_engine
from mcts_scheduler import CalendarEvent, SchedulerConfig, TaskSpec
from timezones import minutes_of_day, parse_utc, user_zone, utc_text

# Event sources that are Syllabix-owned study blocks ('ai' is what this repo's AI schedule
# writes). Only these are ever moved or deleted by the optimizer; every other event is the user's.
STUDY_BLOCK_SOURCES = ("ai", "syllabix")
# Tasks mirrored from external calendars are appointments, not work to schedule.
EXCLUDED_TASK_SUBJECTS = ("Google Calendar",)

MAX_TASKS = 60                  # the most urgent ones are planned
MOST_AT_ONCE = 120              # together with what they wait for

# MCTS budget: 500-2000 iterations, 250-500 ms wall clock (whichever is hit first).
MIN_ITERATIONS, MAX_ITERATIONS, DEFAULT_ITERATIONS = 500, 2000, 1500
MIN_BUDGET_MS, MAX_BUDGET_MS, DEFAULT_BUDGET_MS = 250, 500, 400


def get_prefs(conn, user_id):
    """The settings that plans are made with. The start of the semester is None if there is none."""
    settings = settings_store.get_settings(conn, user_id) or settings_store.defaults()
    prefs = {key: settings[key] for key, spec in settings_store.SETTINGS.items() if spec["section"] == "scheduling"}
    return {**prefs, "semester_start_date": prefs["semester_start_date"] or None}


# ---------------------------------------------------------------------------
# Focus velocity calibration
# ---------------------------------------------------------------------------

def focus_velocity(conn, user_id, lookback_days=120):
    """Historical actual/estimated ratio from focus sessions linked to tasks.

    Geometric mean of per-task ratios (robust to outliers), shrunk toward 1.0 by sample size
    (k=3 pseudo-observations) and clamped to [0.5, 2.0]. Returns ``{"ratio", "samples", "cv"}``.
    """
    # focus_sessions.completed_at is naive UTC (TIMESTAMP WITHOUT TIME ZONE).
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=lookback_days)
    rows = conn.execute(
        f"""SELECT t.id, t.estimated_minutes AS est, SUM(f.duration_minutes) AS actual
             FROM planner_tasks t
             JOIN focus_sessions f ON f.task_id = t.id AND f.status = 'completed'
            WHERE t.user_id = %s AND t.completed = 1 AND t.is_deleted = 0
              AND f.user_id = %s AND f.completed_at >= %s AND {telemetry_engine.COUNTED_SQL}
            GROUP BY t.id, t.estimated_minutes""",
        (user_id, user_id, since, user_id),
    ).fetchall()
    logs = []
    for row in rows:
        est, actual = row["est"] or 0, row["actual"] or 0
        if est > 0 and actual > 0:
            logs.append(math.log(min(4.0, max(0.25, actual / est))))
    n = len(logs)
    if not n:
        return {"ratio": 1.0, "samples": 0, "cv": 0.25}
    mean = sum(logs) / n
    shrunk = mean * n / (n + 3)
    std = math.sqrt(sum((x - mean) ** 2 for x in logs) / n) if n > 1 else 0.25
    return {
        "ratio": round(min(2.0, max(0.5, math.exp(shrunk))), 3),
        "samples": n,
        "cv": round(min(1.0, max(0.05, std)), 3),
    }


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def event_span(row, tz):
    """``(start, end)`` of a stored event; whole days ('YYYY-MM-DD') are days of the student. None if they
    can't be read."""
    span = []
    for text in (row["start_time"], row["end_time"]):
        whole_day = row["is_all_day"] or len(text) == 10
        moment = parse_utc(text[:10] if whole_day else text)
        if moment is None:
            return None
        span.append(datetime.combine(moment.date(), time.min, tzinfo=tz) if whole_day else moment)
    return tuple(span)


def task_deadline(due_date, due_time, tz):
    if not due_date:
        return None
    try:
        d = date.fromisoformat(str(due_date)[:10])
    except ValueError:
        return None
    try:
        t = datetime.strptime(str(due_time)[:5], "%H:%M").time() if due_time else time(23, 59)
    except ValueError:
        t = time(23, 59)
    return datetime.combine(d, t, tzinfo=tz)


# Visible = not on a calendar connection the student hid (calendar_connections.is_visible).
VISIBLE_EVENT_SQL = """
    SELECT e.id, e.title, e.start_time, e.end_time, e.is_all_day, e.source, e.transparency,
           e.planner_task_id, (c.id IS NOT NULL AND NOT c.is_visible) AS hidden
      FROM events e
      LEFT JOIN calendar_connections c ON c.id = e.connection_id
     WHERE e.user_id = %s AND e.is_deleted = 0
       AND e.end_time >= %s AND e.start_time < %s
"""


def busy_between(conn, user_id, start, end):
    """The events and study blocks that take time between two moments (as they are stored, in UTC). As everywhere, whole days, calendars that are
    switched off and what is marked as free take none, and neither does a deadline from another calendar: it ends when it starts."""
    return conn.execute(
        """SELECT e.id, e.title, e.start_time, e.end_time, e.planner_task_id, e.source = ANY(%s) AS is_study_block
             FROM events e LEFT JOIN calendar_connections c ON c.id = e.connection_id
            WHERE e.user_id = %s AND e.is_deleted = 0 AND e.is_all_day = 0 AND e.transparency <> 'transparent' AND (c.id IS NULL OR c.is_visible)
              AND e.start_time < %s AND e.end_time > %s AND e.end_time > e.start_time
            ORDER BY e.start_time, e.id""", (list(STUDY_BLOCK_SOURCES), user_id, end, start)).fetchall()


def study_blocks_since(conn, user_id, since_utc):
    """The movable study blocks rebalance may touch: Syllabix-owned, linked to a task, starting
    at/after ``since_utc`` ('YYYY-MM-DD HH:MM:SS', UTC)."""
    return [dict(r) for r in conn.execute(
        """SELECT id, planner_task_id, title, start_time, end_time, updated_at
             FROM events
            WHERE user_id = %s AND is_deleted = 0 AND source = ANY(%s)
              AND planner_task_id IS NOT NULL AND start_time >= %s
            ORDER BY start_time, id""",
        (user_id, list(STUDY_BLOCK_SOURCES), since_utc),
    ).fetchall()]


def called_after(title, name, former=None):
    """The title of a study block whose task is called ``name`` now: "Study: Essay (1/2)" becomes "Study: History essay (1/2)". One that the
    student or Syllabix AI has chosen stays. ``former``: what the task was called until now, if that is known."""
    before = ".*?" if former is None else re.escape(former[:248])              # (with "Study: " before it, a title has no room for more)
    for known in (re.escape(name), before):
        found = re.fullmatch(rf"(Study: |Review: )(?:{known})( \(\d+/\d+\))?", title)
        if found:
            return f"{found[1]}{name}{found[2] or ''}"[:255]
    return title


def blocks_fingerprint(blocks):
    """SHA-256 over the blocks a plan was computed against. Rebalance apply recomputes it under
    the schedule lock; any manual move, delete, rename or concurrent apply changes it."""
    rows = sorted(
        (b["id"], b["planner_task_id"], b["title"], str(b["start_time"]), str(b["end_time"]),
         str(b["updated_at"]))
        for b in blocks
    )
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def blocks_seen(conn, user_id, now):
    """What a plan has to remember of the study blocks from ``now`` on. Ask before reading the plan's inputs:
    a block that is moved while the plan is being made then counts as a change, too."""
    since = utc_text(now)
    return {"blocks_since": since, "blocks_fingerprint": blocks_fingerprint(study_blocks_since(conn, user_id, since))}


def _clamp(value, lo, hi, default):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def logged_minutes(conn, user_id):
    """``{task id: minutes of finished focus sessions}``"""
    return {r["task_id"]: int(r["minutes"] or 0) for r in conn.execute(
        """SELECT task_id, SUM(duration_minutes) AS minutes FROM focus_sessions
            WHERE user_id = %s AND status = 'completed' AND task_id IS NOT NULL GROUP BY task_id""",
        (user_id,),
    ).fetchall()}


def top_level(parents, task_id):
    """The outermost task that this one belongs to. ``parents``: {task id: id of its parent or None}"""
    seen = set()
    while parents.get(task_id) is not None and task_id not in seen:
        seen.add(task_id)
        task_id = parents[task_id]
    return task_id


def dependency_edges(conn, user_id):
    """Pairs of a task and the task that has to be done before it (either may be deleted by now)."""
    return [(r["task_id"], r["depends_on_task_id"]) for r in conn.execute(
        "SELECT task_id, depends_on_task_id FROM task_dependencies WHERE user_id = %s", (user_id,)).fetchall()]


def load_inputs(conn, user_id, now=None, overrides=None):
    """Build ``(tasks, events, existing_blocks, cfg, meta)`` for the optimizer."""
    overrides = overrides or {}
    tz = user_zone(conn, user_id)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    prefs = get_prefs(conn, user_id)
    velocity = focus_velocity(conn, user_id)
    profile = telemetry_engine.get_profile(conn, user_id, tz=tz)
    horizon_days = int(overrides.get("horizon_days") or prefs["horizon_days"])

    rows = [dict(r) for r in conn.execute(
        """SELECT id, parent_id, title, subject, due_date, due_time, estimated_minutes,
                  priority, difficulty, origin, completed, calibration_opt_out
             FROM planner_tasks
            WHERE user_id = %s AND is_deleted = 0""",
        (user_id,),
    ).fetchall()]
    by_id = {r["id"]: r for r in rows}
    children = {}
    for r in rows:
        if r["parent_id"] is not None and not r["completed"]:
            children.setdefault(r["parent_id"], []).append(r["id"])

    def excluded(r):
        return r["subject"] in EXCLUDED_TASK_SUBJECTS or r.get("origin") == "google"

    @cache
    def leaves(tid):
        return [leaf for child in children.get(tid, ()) for leaf in leaves(child)] or [tid]

    logged = logged_minutes(conn, user_id)
    after = {}
    for task_id, dep_id in dependency_edges(conn, user_id):
        if task_id in by_id and dep_id in by_id:
            after.setdefault(task_id, []).append(dep_id)

    def inherited_deadline(tid):
        cur = by_id.get(tid)
        while cur is not None:
            if cur["due_date"]:
                return task_deadline(cur["due_date"], cur["due_time"], tz)
            cur = by_id.get(cur["parent_id"]) if cur["parent_id"] is not None else None
        return None

    def ancestors(tid):
        out, cur = [], by_id.get(tid)
        while cur is not None and cur["parent_id"] is not None and cur["parent_id"] not in out:
            out.append(cur["parent_id"])
            cur = by_id.get(cur["parent_id"])
        return out

    @cache
    def needed(tid):
        """What has to be done before this: all that is open below the tasks that it, or one above it, waits for."""
        return {leaf for one in (tid, *ancestors(tid)) for dep in after.get(one, ()) for leaf in leaves(dep)
                if not by_id[leaf]["completed"]} - {tid}

    candidates = []
    for r in rows:
        if r["completed"] or excluded(r) or children.get(r["id"]):
            continue
        est = max(5, int(r["estimated_minutes"] or 30))
        # Cognitive Engine v3: per-course / per-size multipliers learned from this student's focus
        # sessions (telemetry_engine), unless they chose "use my estimate" for this task.
        multiplier = 1.0 if r.get("calibration_opt_out") else telemetry_engine.calibrate(profile, est, r["subject"])["multiplier"]
        calibrated = est * multiplier
        remaining = max(15, int(round(calibrated - logged.get(r["id"], 0))))
        candidates.append(TaskSpec(
            id=r["id"], title=r["title"], remaining_minutes=remaining,
            deadline=inherited_deadline(r["id"]),
            priority=int(r["priority"] or 2), difficulty=int(r.get("difficulty") or 2),
            course=r["subject"] or "", estimate=est,
        ))

    far = datetime.max.replace(tzinfo=timezone.utc)
    candidates.sort(key=lambda t: (t.deadline or far, t.priority, t.id))
    rank = {t.id: n for n, t in enumerate(candidates)}
    # What a task waits for comes along, and before it. So wherever this ends, all that is in can be done, even if there is a circle.
    waits, opened = {}, set()
    stack = sorted((t.id for t in candidates[:MAX_TASKS]), key=lambda tid: (bool(needed(tid)), rank[tid]), reverse=True)
    while stack and len(waits) < MOST_AT_ONCE:
        tid = stack[-1]
        if tid not in opened:
            opened.add(tid)
            stack += sorted((d for d in needed(tid) if d in rank and d not in opened), key=rank.get, reverse=True)
        elif stack.pop() not in waits:
            waits[tid] = tuple(sorted(needed(tid) & waits.keys()))
    tasks = [replace(t, depends_on=waits[t.id]) for t in candidates if t.id in waits]

    day0 = now.date()
    lo = (day0 - timedelta(days=1)).isoformat()
    hi = (day0 + timedelta(days=horizon_days + 1)).isoformat()
    events, existing = [], []
    now_utc = now.astimezone(timezone.utc)
    for r in conn.execute(VISIBLE_EVENT_SQL, (user_id, lo, hi)).fetchall():
        span = event_span(r, tz)
        if span is None:
            continue
        start, end = span
        is_study = r["source"] in STUDY_BLOCK_SOURCES
        events.append(CalendarEvent(
            id=r["id"], start=start, end=end, is_all_day=bool(r["is_all_day"]),
            transparency=r["transparency"], calendar_hidden=bool(r["hidden"]),
            is_study_block=is_study, task_id=r["planner_task_id"], title=r["title"],
        ))
        if is_study and r["planner_task_id"] and start >= now_utc:
            existing.append((r["planner_task_id"], start, end))
    events += [CalendarEvent(id=study_hours.CLOSED_ID, start=start, end=end, title="Outside your study hours")
               for start, end in study_hours.closed(prefs, now, horizon_days, prefs["buffer_minutes"])]
    work_start, work_end, work_days = study_hours.widest(prefs)

    cfg = SchedulerConfig(
        tz=tz,
        now=now,
        horizon_days=horizon_days,
        work_start=work_start,
        work_end=work_end,
        work_days=work_days,
        peak_start=minutes_of_day(prefs["peak_start"]),
        peak_end=minutes_of_day(prefs["peak_end"]),
        buffer_minutes=prefs["buffer_minutes"],
        block_minutes=prefs["block_minutes"],
        max_daily_minutes=prefs["max_daily_minutes"],
        iterations=_clamp(overrides.get("iterations"), MIN_ITERATIONS, MAX_ITERATIONS, DEFAULT_ITERATIONS),
        time_budget_ms=_clamp(overrides.get("time_budget_ms"), MIN_BUDGET_MS, MAX_BUDGET_MS, DEFAULT_BUDGET_MS),
        seed=(user_id * 1_000_003 + day0.toordinal()) % (2 ** 31),
        velocity_cv=velocity["cv"],
        energy_curve=profile.relative_energy(),
        user_profile=telemetry_engine.to_rule_profile(profile),
    )
    # FSRS: memory-unit reviews that come due in the horizon become short tasks with a release
    # window, so MCTS places each one just before retention would drop below its target.
    import fsrs_scheduler
    try:
        with conn.transaction():                    # a savepoint: the caller may have written something already
            review_tasks, review_map = fsrs_scheduler.review_specs(conn, user_id, cfg, task_deadline)
    except Exception:  # noqa: BLE001 - reviews are additive; never block a rebalance on them
        review_tasks, review_map = [], {}
    meta = {"velocity": velocity, "prefs": prefs, "timezone": str(tz), "review_map": review_map,
            "sustainable_daily_minutes": profile.sustainable_daily_minutes}
    return tasks + review_tasks, events, existing, cfg, meta
