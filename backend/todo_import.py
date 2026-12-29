"""Migrate from Microsoft To Do: one press in the Planner, and everything that is open there is here.

    POST /planner/import/todo           {other_account?: true} -> {url}: the page at Microsoft to go to
    GET  /api/calendar/microsoft/callback       The one address that is registered at Microsoft leads on to the Planner (``back``),
    POST /planner/import/todo/finish    {state, code | error}      which shows at once and asks for the rest with this.

The first time, a student picks the account at Microsoft and allows it. Later Microsoft asks nothing any more, so it is one press.

* **Once, and only to read.** We ask for Tasks.Read and for nothing that lasts: the key that we get is used for this import and stored
  nowhere. Nothing changes at Microsoft.
* **What comes along:** title, notes, due date, importance (a star is P1), the steps that are still to do, and how a task repeats if Syllabix
  can do that, too. A list is a course. Not what is done, no files, and no emails with a flag.
* **Never twice.** todo_imports remembers what has come. That doesn't come again if it was ticked, changed or deleted here since, only if the
  import was undone (revisions.revert). A task that somebody has typed in both apps isn't doubled either.
* **One change** in the history, so one Undo takes all of it back.

Microsoft closes its To Do apps on June 30, 2027. The interface that is read here stays for longer; how long, they haven't said yet. What it
does in real life isn't all in its documentation: see ``_Graph.lists``, ``_Graph.open_tasks``, ``_day`` and ``_plain``.
"""
from __future__ import annotations

import logging
import re
import secrets
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from datetime import time as clock_time
from html.parser import HTMLParser
from urllib.parse import quote

from flask import Blueprint, jsonify, redirect, request, session, url_for

import config
import db
import milestones
import planner
import planner_nlp
import safe_json
import settings_store
import throttle
from api import api_error, json_body, site_url, truthy
from auth import check_again, is_guest, pkce_pair, require_auth, same_secret
from calendar_providers import microsoft
from calendar_providers.base import HTTP_TIMEOUT, ProviderError, guarded, http
from revisions import RevisionRecorder
from timezones import count, parse_utc, plausible, user_zone

todo_import_bp = Blueprint("todo_import", __name__)
log = logging.getLogger("syllabix.todo")

SCOPES = "User.Read Tasks.Read"         # the first tells us the address of the account
LISTS = f"{microsoft.GRAPH}/me/todo/lists"
STATE = "todo."                 # so begins the state of these logins. (That of a calendar has no dot in it)
LOGIN_SECONDS = 15 * 60         # for picking an account, a password, a code on the phone...
IMPORTS = (10, 10 * 60)         # per student: how many, in how many seconds
MOST = 300                      # tasks at a time. The next press brings the next ones
PAGE = 100
AT_ONCE = 4                     # Microsoft answers no more questions about one mailbox at the same time
PATIENCE = 40                   # seconds for all questions together
WAITS = (1, 3, 8)               # seconds, before a question is asked once more that Microsoft had no time for
MOST_ANSWERS = 12_000_000       # bytes of all answers together: 13,000 tasks, and more than an account can hold (room.py)
MOST_MARKUP = 400_000           # characters of a note that are read, in case that next to nothing in it is text

BUSY = "Microsoft isn’t answering right now, so nothing was imported. Please try again in a few minutes."
NOT_ALLOWED = ("Syllabix didn’t get permission to read your tasks, so nothing was imported. With a school account, the school may have to "
               "allow it first.")
TOO_LATE = "That took too long, so nothing was imported. Please try again."
NO_LOGIN = "Microsoft didn’t accept the login, so nothing was imported. Please try again."
NOT_SHOWN = "Microsoft doesn’t show the tasks of this account to other apps, so nothing was imported."
TOO_MUCH = "There is more in this Microsoft To Do than Syllabix can read, so nothing was imported."


def available() -> bool:
    """Is it set up on this server, and is this somebody with an account of their own?"""
    return config.microsoft_client().configured and not is_guest()


def offer(conn, user_id) -> str:
    """How the Planner shows it. "new": this student has never done it, so it stands out in the row above the list. "used": it is in the
    menu, for the next time. "": not at all."""
    row = conn.execute("SELECT todo_account FROM users WHERE id = %s", (user_id,)).fetchone() if available() else None
    return "" if row is None else "used" if row["todo_account"] else "new"


# ---------------------------------------------------------------------------
# To Microsoft and back
# ---------------------------------------------------------------------------

@todo_import_bp.route("/planner/import/todo", methods=["POST"])
@require_auth
def start(user_id):
    """Not a plain link: whoever has allowed it before isn't asked again, so a link on some other website could start an import."""
    if not available():
        return api_error("Microsoft To Do can’t be reached from here at the moment.", "NOT_CONFIGURED", 503)
    row = db.get_db().execute("SELECT todo_account FROM users WHERE id = %s", (user_id,)).fetchone()
    account = row["todo_account"] if row and not truthy(json_body().get("other_account")) else None
    verifier, challenge = pkce_pair()
    state = STATE + secrets.token_urlsafe(24)
    session["ms_oauth"] = {"state": state, "verifier": verifier, "ts": int(time.time())}
    return jsonify({"url": microsoft.authorization_url(state, microsoft.redirect_uri(site_url()), challenge, SCOPES, account)})


def back():
    """The browser comes back from Microsoft (calendar_hub.microsoft_callback) and goes on to the Planner, which calls ``finish``. The
    import isn't done right here, because it takes seconds: an answer that late must not bring a cookie, or it would log a student in again
    who has logged out in another tab meanwhile."""
    came = {name: request.args[name] for name in ("code", "error") if name in request.args}
    return redirect(url_for("planner.planner_index", todo=request.args["state"], **came))


@todo_import_bp.route("/planner/import/todo/finish", methods=["POST"])
@require_auth
def finish(user_id):
    with throttle.waiting() as may:
        return _finish(user_id) if may else api_error(BUSY, "MICROSOFT_BUSY", 502)


def _finish(user_id):
    came, login = json_body(), session.get("ms_oauth") or {}            # (it stays there, see ``back``. Microsoft takes a code only once)
    if came.get("error"):
        busy = came["error"] in ("server_error", "temporarily_unavailable")
        return api_error(BUSY, "MICROSOFT_BUSY", 502) if busy else api_error(NOT_ALLOWED, "NOT_ALLOWED", 403)
    if not same_secret(came.get("state"), login.get("state")) or not came.get("code") or time.time() - login.get("ts", 0) > LOGIN_SECONDS:
        return api_error(TOO_LATE, "TOO_LATE", 409)
    wait = throttle.acquire(("todo_import", user_id, *IMPORTS))
    if wait:
        return throttle.refusal(wait)
    came_before = _came_before(db.get_db(), user_id)
    db.release_db()                     # Microsoft may take its time
    try:
        key = microsoft.exchange_code(str(came["code"]), microsoft.redirect_uri(site_url()), login["verifier"], SCOPES).get("access_token")
        if not key:
            raise ProviderError(NO_LOGIN, "oauth")
    except ProviderError as exc:
        return _failed(exc, NO_LOGIN)
    account = microsoft.account_label(key, "userPrincipalName")         # the name that somebody logs in with. Their mail address may be another
    whose = [f"Microsoft account: {account}."] if account else []
    try:
        found = _read(_Graph(key), came_before)
    except ProviderError as exc:
        return _failed(exc, TOO_MUCH if exc.code == "too_large" else NOT_SHOWN, other_account=True, details=" ".join(whose))

    conn = db.get_db()
    db.lock_user_schedule(conn, user_id)            # imports in two tabs take turns
    check_again(conn, user_id)
    result = _bring_in(conn, user_id, found)
    if account:
        conn.execute("UPDATE users SET todo_account = %s WHERE id = %s", (account, user_id))
    conn.commit()
    return jsonify({"success": True, **result, "details": " ".join(whose + result["details"])})


def _failed(exc, text, **extra):
    log.warning("Import from Microsoft To Do failed: %s (HTTP %s)", exc.code, exc.status)
    return api_error(BUSY, "MICROSOFT_BUSY", 502) if exc.retryable else api_error(text, "MICROSOFT_REFUSED", 403, **extra)


# ---------------------------------------------------------------------------
# What is there
# ---------------------------------------------------------------------------

class _Graph:
    """Microsoft Graph, asked with the key of one student until the time is up. A ProviderError is ``retryable`` if Microsoft only has
    no time, and otherwise a no."""

    def __init__(self, key):
        self.headers = {"Authorization": f"Bearer {key}", "Prefer": 'outlook.body-content-type="html"'}     # (as text, notes lose their lines)
        self.until = time.monotonic() + PATIENCE
        self.room = MOST_ANSWERS

    def _ask(self, url, params):
        left = self.until - time.monotonic()
        if left <= 0:
            raise ProviderError("The time is up.", "slow", retryable=True)
        resp = guarded(lambda: http.request("GET", url, params=params, headers=self.headers, timeout=min(left, HTTP_TIMEOUT)))
        if resp.status_code == 200:
            self.room -= len(resp.content)
            if self.room < 0:
                raise ProviderError(TOO_MUCH, "too_large")
            try:
                return safe_json.loads(resp.content)
            except ValueError:                  # the login page of some Wi-Fi, say
                pass
        busy = resp.status_code in (200, 429) or resp.status_code >= 500
        raise ProviderError("Microsoft gave no answer.", "busy" if busy else "refused", retryable=busy, status=resp.status_code)

    def get(self, url, params=None):
        for wait in WAITS:
            try:
                return self._ask(url, params)
            except ProviderError as exc:
                if not exc.retryable or time.monotonic() + wait >= self.until:
                    raise
            time.sleep(wait)
        return self._ask(url, params)

    def all(self, url, params=None):
        """What is on this page and on all that follow."""
        found = []
        while url:
            page = self.get(url, params)
            found += page.get("value") or []
            url, params = page.get("@odata.nextLink"), None
        return found

    def lists(self):
        """All but the one for emails with a flag. For some accounts, Microsoft leaves lists out if it is asked for the lists, but not if it is
        asked for what has changed in them since ever. That it might refuse: by its documentation, only apps that may write are to ask so."""
        found = {}
        for url in f"{LISTS}/delta", LISTS:
            try:
                found.update((one["id"], one) for one in self.all(url) if "@removed" not in one)
            except ProviderError as exc:
                if exc.code != "refused":
                    raise
            if _complete(found.values()):
                break
        return [one for one in found.values() if one.get("wellknownListName") != "flaggedEmails"]

    def open_tasks(self, todo_list):
        """What is open in it, or None if Microsoft doesn't show this list. (There are shared ones like that.)"""
        asked = {"$filter": "status ne 'completed'", "$top": PAGE}
        for steps in {"$expand": "checklistItems"}, {}:             # without them if that isn't possible: see with_steps
            try:
                return [{**task, "list": todo_list} for task in self.all(_address(todo_list), {**asked, **steps}) if task.get("status") != "completed"]
            except ProviderError as exc:
                if exc.code != "refused":
                    raise
        return None

    def with_steps(self, task):
        """Whether the steps come along with a task isn't documented. If they haven't, they are asked for one by one."""
        return task if "checklistItems" in task else {**task, "checklistItems": self.all(f"{_address(task['list'], task)}/checklistItems")}


def _complete(lists):
    """Has Microsoft shown us all of them? The one for all that is in no other can't be deleted, so everybody has it."""
    return any(one.get("wellknownListName") == "defaultList" for one in lists)


def _address(todo_list, task=None):
    return f"{LISTS}/{quote(todo_list['id'], safe='')}/tasks" + (f"/{quote(task['id'], safe='')}" if task else "")


def _each(ask, things):
    """The answers for all of them, a few questions at a time. If one fails, the rest isn't asked any more."""
    pool = ThreadPoolExecutor(AT_ONCE)
    try:
        return list(pool.map(ask, things))
    finally:
        pool.shutdown(cancel_futures=True)


def _read(graph, came_before):
    """``tasks``: what is open there and hasn't come before, at most MOST, and whether there is ``more``. ``open``: the numbers of all that is
    open. ``hidden``: the lists that Microsoft doesn't show, and ``complete``: whether it has named them all."""
    lists = graph.lists()
    answers = _each(graph.open_tasks, lists)
    there = [task for tasks in answers for task in tasks or ()]
    if not there and (not _complete(lists) or all(tasks is None for tasks in answers)):         # "nothing is open" would only be a guess
        raise ProviderError("Microsoft shows no tasks, and not all lists.", "refused")
    new = [task for task in there if task["id"] not in came_before]
    return {"tasks": _each(graph.with_steps, new[:MOST]), "more": len(new) > MOST, "open": {task["id"] for task in there},
            "hidden": [str(one.get("displayName")) for one, tasks in zip(lists, answers) if tasks is None], "complete": _complete(lists)}


# ---------------------------------------------------------------------------
# From there to here
# ---------------------------------------------------------------------------

def _day(due, tz):
    """The day on which a task is due. Microsoft names the moment when that day begins for its owner, in UTC: April 1 in Sydney is
    "2026-03-31T13:00:00". So it is the midnight here that is closest, because the student may have set another time zone in Syllabix."""
    moment = parse_utc((due or {}).get("dateTime"))
    if moment is None or not plausible(moment):
        return None
    if moment.time() == clock_time(0) or due.get("timeZone") not in (None, "UTC"):
        return moment.date()
    return (moment.astimezone(tz) + timedelta(hours=12)).date()


def _repeats(task):
    """``daily`` or ``weekly:mon,wed``. "" for a rhythm that Syllabix doesn't have, such as every month, and None if the task doesn't repeat."""
    pattern = (task.get("recurrence") or {}).get("pattern")
    if not pattern:
        return None
    days = {str(day)[:3].lower() for day in pattern.get("daysOfWeek") or ()}
    if pattern.get("interval") == 1 and pattern.get("type") == "daily":
        return "daily"
    if pattern.get("interval") == 1 and pattern.get("type") == "weekly" and days:
        return "weekly:" + ",".join(day for day in planner_nlp.DAY_KEYS if day in days)
    return ""


class _Words(HTMLParser):
    """The words of a page, with a line for each of its lines and the address of every link."""
    LINES = {"p", "div", "br", "li", "tr", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}
    SILENT = {"style", "script", "title"}

    def __init__(self):
        super().__init__()
        self.words, self.silent, self.link = [], False, None

    def handle_starttag(self, tag, attrs):
        self.silent = self.silent or tag in self.SILENT
        if tag in self.LINES:
            self.words.append("\n- " if tag == "li" else "\n")
        if tag == "a":
            self.link = (str(dict(attrs).get("href") or ""), len(self.words))

    def handle_endtag(self, tag):
        self.silent = self.silent and tag not in self.SILENT
        if tag == "a" and self.link:
            address, start = self.link
            if address.startswith(("https://", "http://")) and address.split("://")[1].rstrip("/") not in "".join(self.words[start:]):
                self.words.append(f" ({address})")
            self.link = None

    def handle_data(self, data):
        if not self.silent:
            self.words.append(re.sub(r"\s+", " ", data))


def _plain(body):
    """A note without its markup."""
    text = str((body or {}).get("content") or "")[:MOST_MARKUP]
    if (body or {}).get("contentType") == "html":
        page = _Words()
        page.feed(text)
        page.close()
        text = re.sub(r"\n-\s+", "\n- ", "\n".join(line.strip(" ") for line in "".join(page.words).split("\n")))
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()[:planner.MAX_NOTES_LENGTH]


def _line(text):
    return " ".join(str(text or "").split())[:planner.MAX_TITLE_LENGTH].strip()


def _course(todo_list, courses):
    """The list as a course: one of ``courses`` ({name in lower case: name}) if it is called the same, else a new one of them. None for the list
    of all that is in no other. (To Do shows an emoji at the beginning of a name as the picture of that list. It isn't part of the course.)"""
    if todo_list.get("wellknownListName") == "defaultList":
        return None
    name = " ".join(str(todo_list.get("displayName") or "").split())
    picture = "".join(c for c in name if c == " " or unicodedata.category(c) in ("So", "Sk", "Mn", "Cf"))
    name = (name.lstrip(picture) or name)[:100].strip()
    return courses.setdefault(name.casefold(), name) or None


def _came_before(conn, user_id):
    return {row["todo_id"]: row["task_id"] for row in conn.execute(
        "SELECT todo_id, task_id FROM todo_imports WHERE user_id = %s", (user_id,)).fetchall()}


def _alike(task):
    """Two tasks are the same if they are called the same and are due on the same day. One that repeats is due again and again."""
    return task["title"].casefold(), "repeats" if task["recurrence"] else task["due_date"]


def _sort_out(conn, user_id, found):
    """What isn't here yet, as pairs of the task there and its columns here, and for what is here the pairs of its numbers there and here."""
    tz, defaults, came_before = user_zone(conn, user_id), settings_store.get_task_defaults(user_id), _came_before(conn, user_id)
    courses, twins, theirs = {}, defaultdict(list), {came_before.get(number) for number in found["open"]}
    for row in conn.execute(
            """SELECT id, title, subject, due_date, recurrence, parent_id IS NULL AND completed = 0 AND NOT is_sample AS open FROM planner_tasks
                WHERE user_id = %s AND is_deleted = 0 ORDER BY id""", (user_id,)).fetchall():
        courses.setdefault(row["subject"].casefold(), row["subject"])
        if row["open"] and row["id"] not in theirs:         # it belongs to nothing that is open there: typed here, or moved to another
            twins[_alike(row)].append(row["id"])            # list there, which gives a task a new number

    new, here = [], [(number, came_before[number]) for number in found["open"] & came_before.keys()]
    for task in found["tasks"]:
        if task["id"] in came_before:                       # by now: there was an import in another tab
            continue
        repeats, due = _repeats(task), _day(task.get("dueDateTime"), tz)
        if repeats and due is None:
            due = planner_nlp.next_occurrence(repeats, datetime.now(tz).date())
        columns = {
            "title": _line(task.get("title")) or "Untitled task", "notes": _plain(task.get("body")), "recurrence": repeats or None,
            "due_date": due and due.isoformat(), "due_time": defaults["default_due_time"] if due else None,
            "priority": {"high": 1, "low": 3}.get(task.get("importance"), defaults["default_priority"]),
            "estimated_minutes": defaults["default_task_minutes"],
            "subject": _course(task["list"], courses) or defaults["default_subject"], "origin": "todo"}
        same = twins[_alike(columns)]
        if same:
            here.append((task["id"], same.pop(0)))
        else:
            new.append((task, columns))
    return new, here


def _bring_in(conn, user_id, found):
    """Adds what isn't here yet and says so in a few words. The caller commits."""
    new, here = _sort_out(conn, user_id, found)
    links, steps = list(here), 0
    recorder = RevisionRecorder(conn, user_id, "import") if new else None
    for task, columns in new:
        task_id = planner.insert_task(conn, user_id, **columns)
        recorder.created("task", task_id)
        links.append((task["id"], task_id))
        in_common = {name: columns[name] for name in ("subject", "priority", "due_date", "due_time", "origin")}
        for step in sorted(task["checklistItems"], key=lambda step: str(step.get("createdDateTime"))):
            if _line(step.get("displayName")) and not step.get("isChecked"):
                recorder.created("task", planner.insert_task(conn, user_id, parent_id=task_id, title=_line(step["displayName"]),
                                                             estimated_minutes=planner.STEP_MINUTES, **in_common))
                steps += 1
    conn.cursor().executemany("INSERT INTO todo_imports (user_id, todo_id, task_id) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                              [(user_id, *pair) for pair in links])
    if new:
        milestones.reach(conn, user_id, "first_task")
        summary = f"Imported {count(len(new), 'task')}" + (f" with {count(steps, 'step')}" if steps else "") + " from Microsoft To Do"
    else:
        summary = "Nothing new in Microsoft To Do" if here else "Nothing is open in Microsoft To Do"
    return {"imported": len(new), "revision_id": recorder.finish(summary) if new else None, "summary": summary,
            "details": _details(found, len(new), len(here), [columns["title"] for task, columns in new if _repeats(task) == ""])}


def _details(found, new, here, only_once):
    """What else there is to know, in whole sentences."""
    said = []
    if new and here:
        said.append(f"{count(here, 'task')} {'was' if here == 1 else 'were'} here already.")
    if only_once:
        said.append(_names(only_once, "more task") + (" repeats in a way that Syllabix doesn’t know, so it’s here once." if len(only_once) == 1
                                                      else " repeat in a way that Syllabix doesn’t know, so they’re here once."))
    if found["hidden"]:
        said.append(f"Microsoft didn’t show us {_names(found['hidden'], 'more list')}.")
    elif not found["complete"]:
        said.append("Microsoft may not have shown us all of your lists.")
    if found["more"]:
        said.append(f"Only {MOST} come at a time. Import again for the rest.")
    return said


def _names(names, more):
    """“Trip”, “Band” and 2 more lists"""
    parts = [f"“{name if len(name) <= 40 else name[:39].rstrip() + '…'}”" for name in names[:2]] + [count(len(names) - 2, more)] * (len(names) > 2)
    return ", ".join(parts[:-1]) + " and " * (len(parts) > 1) + parts[-1]
