"""How much an account can hold, and how its pages are made when it holds a lot.

A page with every task is put together in memory, where it takes many times what their texts take. 40 MB of notes made 800 MB of it: more than a small
server has, so it was ended, for everybody. So an account holds at most MOST (no student comes near that), and the pages of large ones are made one
after the other.
"""
import contextlib
import functools
import threading

from flask import abort, g, make_response

import db
import throttle

ROW = 300                       # what a task or an event takes besides its text
MUCH = 1_000_000                # a page with more than this waits for its turn,
LONGEST = 30                    # and nobody has it for more seconds than this, however slowly their browser reads
MOST = 10_000_000               # of tasks, and the same of events: 20,000 of them with a line or two each
_SIZE = f"SELECT COALESCE(SUM({ROW} + octet_length(title) + COALESCE(octet_length({{}}), 0)), 0) AS bytes FROM {{}} WHERE user_id = %s"
TASKS = _SIZE.format("notes", "planner_tasks")                          # deleted ones as well: they can come back
EVENTS = _SIZE.format("description", "events") + " AND is_deleted = 0"


def held(conn, user_id, what) -> int:
    return conn.execute(what, (user_id,)).fetchone()["bytes"]


def size(*texts) -> int:
    return sum(len(text.encode()) for text in texts if text)


def take(conn, user_id, more):
    """Before tasks take so many bytes more. An error (409) if there is no room for that."""
    left = g.setdefault("room", {}) if g else {}            # (a request may add hundreds of them)
    if user_id not in left:
        left[user_id] = MOST - held(conn, user_id, TASKS)
    left[user_id] -= more
    if left[user_id] < 0:
        abort(409, "Your account is full. Settings → Your data can delete completed tasks for good.")


def check_events(conn, user_id):
    """After an event was added or changed, and before that is committed."""
    if held(conn, user_id, EVENTS) > MOST:
        abort(409, "Your calendar is full. Delete events that you no longer need.")


def is_large(conn, user_id, *whats) -> bool:
    return sum(held(conn, user_id, what) for what in whats) >= MUCH


def in_turn(*whats):
    """For a view that shows everything an account holds of these."""
    def decorate(view):
        @functools.wraps(view)
        def shown(user_id, *args, **kwargs):
            if not is_large(db.get_db(), user_id, *whats):
                return view(user_id, *args, **kwargs)
            with contextlib.ExitStack() as turn:
                turn.enter_context(throttle.alone())
                response = make_response(view(user_id, *args, **kwargs))
                done = turn.pop_all().close
                late = threading.Timer(LONGEST, done)
                late.daemon = True
                late.start()
                response.call_on_close(late.cancel)
                response.call_on_close(done)            # once it has been sent: until then it is in memory
                return response
        return shown
    return decorate
