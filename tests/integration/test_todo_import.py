"""Import from Microsoft To Do: to Microsoft and back, what comes along, what never comes twice, and whatever can go wrong on the way.
Microsoft is support/microsoft_todo.py. How a single note, day or rhythm is understood: tests/unit/test_todo_import.py."""
import contextlib
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
import requests

import ownership
import throttle
import todo_import
from calendar_providers import base, microsoft
from support.fakes import FakeResp
from support.microsoft_todo import FakeToDo

WEEKLY = {"pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["monday", "wednesday"]}, "range": {"type": "noEnd"}}
MONTHLY = {"pattern": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": 1}, "range": {"type": "noEnd"}}
COMING = "2030-05-20"               # a Monday


@pytest.fixture
def microsoft_is_set_up(monkeypatch):
    monkeypatch.setenv("MS_CLIENT_ID", "client")
    monkeypatch.setenv("MS_CLIENT_SECRET", "secret")
    monkeypatch.setattr(todo_import, "WAITS", (0, 0))


@pytest.fixture
def ada(client, monkeypatch, sql, microsoft_is_set_up):
    """A student with a To Do list. ``ada.imports()`` presses the button and does what the page does then -> the answer."""
    todo = FakeToDo()
    monkeypatch.setattr(base.http, "request", todo.request)

    def leave(**body):
        r = client.post("/planner/import/todo", json=body)
        assert r.status_code == 200, r.get_json()
        return r.get_json()["url"]

    def arrive(address):
        """What the page sends to go on."""
        r = client.raw.get(address)
        there = urlparse(r.headers["Location"])
        assert (r.status_code, there.path) == (302, "/planner")
        came = {name: values[0] for name, values in parse_qs(there.query).items()}
        came["state"] = came.pop("todo")
        return came

    def finish(came):
        return client.post("/planner/import/todo/finish", json=came)

    def imports(**body):
        r = finish(arrive(todo.login(leave(**body))))
        assert r.status_code == 200, r.get_json()
        return r.get_json()

    def tasks(deleted=0):
        return sql("SELECT * FROM planner_tasks WHERE user_id = %s AND is_deleted = %s AND parent_id IS NULL ORDER BY id", client.user_id, deleted)
    return SimpleNamespace(todo=todo, client=client, id=client.user_id, leave=leave, arrive=arrive, finish=finish, imports=imports, tasks=tasks,
                           titles=lambda: sorted(task["title"] for task in tasks()))


# --------------------------------------------------------------------------- the whole way
def test_one_press_brings_everything_that_is_open(ada, sql):
    ada.todo.add("Essay draft", "📚 English", due=COMING, importance="high", steps=["Outline", "Write it"], done_steps=["Pick a topic"],
                 note='<html><head><title>x</title></head><body><div>Two pages.</div><div>See <a href="https://school.example/essay">the task</a></div></body></html>')
    ada.todo.add("Water the plants", recurrence=WEEKLY, due=COMING, importance="low")
    ada.todo.add("Call grandma", "Family")
    ada.todo.add("Old homework", status="completed")
    ada.todo.add("Your invoice", "Flagged Emails")
    answer = ada.imports()
    assert (answer["imported"], answer["summary"], answer["details"]) == (3, "Imported 3 tasks with 2 steps from Microsoft To Do", "Microsoft account: maya@outlook.example.")
    keys = ("title", "subject", "priority", "due_date", "due_time", "recurrence", "notes", "estimated_minutes", "origin", "completed")
    assert [tuple(task[key] for key in keys) for task in ada.tasks()] == [
        ("Water the plants", "General", 3, COMING, "23:59", "weekly:mon,wed", "", 30, "todo", 0),
        ("Essay draft", "English", 1, COMING, "23:59", None, "Two pages.\nSee the task (https://school.example/essay)", 30, "todo", 0),
        ("Call grandma", "Family", 2, None, None, None, "", 30, "todo", 0)]
    essay = ada.tasks()[1]
    steps = sql("SELECT title, subject, priority, due_date, due_time, estimated_minutes FROM planner_tasks WHERE parent_id = %s ORDER BY id", essay["id"])
    assert [tuple(step.values()) for step in steps] == [("Outline", "English", 1, COMING, "23:59", 15), ("Write it", "English", 1, COMING, "23:59", 15)]
    listed = ada.client.get("/api/intelligence/revisions").get_json()["revisions"][0]
    assert (listed["id"], listed["summary"]) == (answer["revision_id"], answer["summary"])
    assert sql.scalar("SELECT COUNT(*) FROM ai_request_metrics WHERE user_id = %s AND endpoint = 'milestone:first_task'", ada.id) == 1


def test_what_is_done_never_comes(ada):
    ada.todo.filters = False                # even if Microsoft doesn't care what it is asked for
    ada.todo.add("Old homework", status="completed")
    ada.todo.add("Waiting for a book", status="waitingOnOthers")
    ada.imports()
    assert ada.titles() == ["Waiting for a book"]


def test_what_we_ask_microsoft_for(ada, monkeypatch):
    """To read tasks, once: no key that lasts, and not the calendars. It leads back to the address that is registered there already."""
    monkeypatch.setenv("APP_BASE_URL", "https://planner.example")
    ada.todo.login(ada.leave())
    assert ada.todo.wanted["scope"] == "User.Read Tasks.Read" == todo_import.SCOPES
    assert ada.todo.wanted["redirect_uri"] == "https://planner.example/api/calendar/microsoft/callback"
    assert ada.todo.wanted["code_challenge_method"] == "S256" and ada.todo.wanted["prompt"] == "select_account" and "login_hint" not in ada.todo.wanted
    assert "offline_access" in microsoft.SCOPES             # (that is what the calendars need)


def test_the_next_time_nobody_picks_an_account(ada, sql):
    ada.imports()
    assert sql.scalar("SELECT todo_account FROM users WHERE id = %s", ada.id) == "maya@outlook.example"         # the name of the login, not the mail address
    ada.imports()
    assert ada.todo.wanted["login_hint"] == "maya@outlook.example" and "prompt" not in ada.todo.wanted
    ada.imports(other_account=True)
    assert ada.todo.wanted["prompt"] == "select_account" and "login_hint" not in ada.todo.wanted


def test_the_key_is_kept_nowhere(ada, sql):
    ada.todo.add("Essay")
    ada.imports()
    [key] = ada.todo.keys
    everything = [sql(f'SELECT * FROM "{t["tablename"]}"') for t in sql("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    with ada.client.raw.session_transaction() as cookie:
        assert key not in str(everything) and key not in str(dict(cookie))


def test_the_long_request_sets_no_cookie(ada):
    """It takes seconds. Somebody who logs out in another tab meanwhile would be logged in again by the cookie of a late answer."""
    with ada.client.raw.session_transaction() as session:
        session.permanent = True                                                            # as after every login
    came = ada.arrive(ada.todo.login(ada.leave()))
    assert "Set-Cookie" not in ada.finish(came).headers


# --------------------------------------------------------------------------- never twice
def test_the_second_import_brings_only_what_is_new(ada):
    ada.todo.add("Essay", due=COMING)
    ada.imports()
    answer = ada.imports()
    assert (answer["imported"], answer["revision_id"], answer["summary"]) == (0, None, "Nothing new in Microsoft To Do")
    ada.todo.add("Lab report")
    answer = ada.imports()
    assert (answer["imported"], answer["summary"]) == (1, "Imported 1 task from Microsoft To Do")
    assert answer["details"] == "Microsoft account: maya@outlook.example. 1 task was here already." and ada.titles() == ["Essay", "Lab report"]


@pytest.mark.parametrize("since", ["ticked", "deleted", "changed", "deleted and cleared for good"])
def test_what_became_of_a_task_here_counts(ada, since):
    """It is still open in To Do, and still doesn't come back."""
    ada.todo.add("Essay", due=COMING)
    ada.imports()
    [task] = ada.tasks()
    if since == "ticked":
        ada.client.post(f"/planner/toggle/{task['id']}", json={"completed": True})
    elif since == "changed":
        ada.client.post(f"/planner/update/{task['id']}", json={"title": "Essay on Hamlet", "due_date": "2030-06-01"})
    else:
        ada.client.post(f"/planner/delete/{task['id']}", json={})
        if since != "deleted":
            assert ada.client.post("/api/settings/data/completed-tasks", json={"confirm": True}).get_json()["removed"] == 1
    before = ada.titles()
    assert ada.imports()["imported"] == 0 and ada.titles() == before


def test_an_import_that_was_undone_can_be_done_again(ada):
    ada.todo.add("Essay", steps=["Outline"])
    first = ada.imports()
    undone = ada.client.post(f"/api/intelligence/revisions/{first['revision_id']}/undo", json={})
    assert undone.status_code == 200 and ada.titles() == []
    again = ada.imports()
    assert (again["imported"], ada.titles()) == (1, ["Essay"])
    ada.client.post(f"/api/intelligence/revisions/{again['revision_id']}/undo", json={})            # and that back again: nothing is doubled
    ada.client.post(f"/api/intelligence/revisions/{again['revision_id']}/restore", json={})
    assert ada.titles() == ["Essay"] and ada.imports()["imported"] == 0 and ada.titles() == ["Essay"]


def test_a_task_that_was_typed_in_both_apps_isnt_doubled(ada, seed):
    mine = seed.task(ada.id, "lab Report", due_date=COMING)
    seed.task(ada.id, "Homework")
    ada.todo.add("Lab report", due=COMING)
    ada.todo.add("Homework", due=COMING)                # another day: another task
    answer = ada.imports()
    assert (answer["imported"], answer["details"]) == (1, "Microsoft account: maya@outlook.example. 1 task was here already.")
    ada.client.post(f"/planner/toggle/{mine}", json={"completed": True})
    assert ada.imports()["imported"] == 0               # from now on it is that one


def test_tasks_with_the_same_name_all_come(ada):
    for course in "Math", "Biology":
        ada.todo.add("Homework", course)
    ada.imports()
    ada.todo.add("Homework", "French")
    ada.imports()
    assert [(task["title"], task["subject"]) for task in ada.tasks()] == [("Homework", "Math"), ("Homework", "Biology"), ("Homework", "French")]


def test_a_task_that_was_moved_to_another_list_there(ada):
    """It has a new number then, and is still the same task."""
    task = ada.todo.add("Essay")
    ada.todo.make_list("English")
    ada.imports()
    ada.todo.move(task, "English")
    assert ada.imports()["imported"] == 0 and ada.titles() == ["Essay"]


def test_the_next_time_of_a_repeating_task(ada):
    """In To Do it is a new task with a new number, and here it is, too."""
    task = ada.todo.add("Vocabulary", due=COMING, recurrence=WEEKLY)
    ada.imports()
    task["status"] = "completed"
    ada.todo.add("Vocabulary", due="2030-05-22", recurrence=WEEKLY)
    assert ada.imports()["imported"] == 0
    [here] = ada.tasks()
    ada.client.post(f"/planner/toggle/{here['id']}", json={"completed": True})
    ada.todo.add("Vocabulary", due="2030-05-27", recurrence=WEEKLY)
    assert ada.imports()["imported"] == 0 and [task["completed"] for task in ada.tasks()] == [1, 0]


def test_the_sample_semester_is_nobodys_own_task(ada, sql):
    sql.insert("planner_tasks", user_id=ada.id, title="Essay", is_sample=True)
    ada.todo.add("Essay")
    assert ada.imports()["imported"] == 1


def test_two_tabs_at_once(ada, at_once):
    for n in range(5):
        ada.todo.add(f"Task {n}")
    address = ada.leave()
    came = [ada.arrive(ada.todo.login(address)) for _tab in range(2)]
    answers = at_once(*(lambda came=one: ada.finish(came) for one in came))
    assert sorted(r.get_json()["imported"] for r in answers) == [0, 5] and len(ada.tasks()) == 5


# --------------------------------------------------------------------------- what comes along
def test_a_list_is_a_course(ada, seed):
    seed.task(ada.id, "Read chapter 4", subject="AP Biology")
    for name in "ap biology", "🧪 AP Biology", "🛒", "  Trip   to Rome ", "Math", "🧮 math":
        ada.todo.add("Something", name)
    ada.imports()
    assert [task["subject"] for task in ada.tasks()][1:] == ["AP Biology", "AP Biology", "🛒", "Trip to Rome", "Math", "Math"]


def test_what_the_student_has_set_counts_for_new_tasks(ada):
    r = ada.client.post("/api/settings", json={"changes": {"default_task_minutes": 45, "default_due_time": "17:00", "default_subject": "School", "default_priority": 3}})
    assert r.status_code == 200, r.get_json()
    ada.todo.add("Essay", due=COMING)
    ada.imports()
    [task] = ada.tasks()
    assert (task["estimated_minutes"], task["due_time"], task["subject"], task["priority"]) == (45, "17:00", "School", 3)


@pytest.mark.parametrize("there, here", [("America/New_York", "America/New_York"), ("Australia/Sydney", "Asia/Hong_Kong"), ("Europe/London", "America/Los_Angeles")])
def test_a_task_is_due_on_the_same_day_as_there(ada, sql, there, here):
    ada.todo.zone = there
    sql("UPDATE users SET timezone = %s WHERE id = %s", here, ada.id)
    for day in "2030-01-01", "2030-03-31", "2030-07-04":
        ada.todo.add(day, due=day)
    ada.imports()
    assert [task["due_date"] for task in ada.tasks()] == [task["title"] for task in ada.tasks()]


def test_a_rhythm_that_syllabix_doesnt_have(ada):
    ada.todo.add("Pay rent", due=COMING, recurrence=MONTHLY)
    answer = ada.imports()
    assert ada.tasks()[0]["recurrence"] is None and "“Pay rent” repeats in a way that Syllabix doesn’t know, so it’s here once." in answer["details"]
    ada.todo.add("Backup", due=COMING, recurrence={"pattern": {"type": "weekly", "interval": 2, "daysOfWeek": ["friday"]}})
    ada.todo.add("Birthday", due=COMING, recurrence={"pattern": {"type": "absoluteYearly", "interval": 1}})
    assert "“Backup” and “Birthday” repeat in a way that Syllabix doesn’t know, so they’re here once." in ada.imports()["details"]


def test_odd_things_in_a_list(ada):
    """A repeating task without a day, characters that no database takes, a title of spaces, and nothing where something should be."""
    ada.todo.add("Stretch", recurrence={"pattern": {"type": "daily", "interval": 1}})
    ada.todo.add("Nul\0 and half an emoji \ud83d", note="a\0b", steps=["\0", "x" * 400])
    ada.todo.add(" \n ", body=None, dueDateTime={"dateTime": "soon", "timeZone": "UTC"}, importance=None, recurrence={"pattern": None})
    assert ada.imports()["summary"] == "Imported 3 tasks with 1 step from Microsoft To Do"
    stretch, odd, empty = ada.tasks()
    assert stretch["recurrence"] == "daily" and stretch["due_date"] and odd["title"] == "Nul and half an emoji" and odd["notes"] == "ab"
    assert (empty["title"], empty["due_date"], empty["notes"], empty["priority"]) == ("Untitled task", None, "", 2)


@pytest.mark.parametrize("steps, questions", [("always", 0), ("if asked", 0), ("never", 3), ("refused", 3)])
def test_the_steps_come_whatever_microsoft_does(ada, sql, steps, questions):
    """Its documentation doesn't say whether they are part of a task in a list."""
    ada.todo.steps = steps
    ada.todo.add("Essay", steps=["Outline", "Write"])
    ada.todo.add("Lab report", "Biology", steps=["Measure"])
    ada.todo.add("Call grandma")
    assert ada.imports()["summary"] == "Imported 3 tasks with 3 steps from Microsoft To Do"
    assert sum(url.endswith("/checklistItems") for _m, url, _p in ada.todo.asked) == questions
    assert sorted(row["title"] for row in sql("SELECT title FROM planner_tasks WHERE user_id = %s AND parent_id IS NOT NULL", ada.id)) == ["Measure", "Outline", "Write"]


# --------------------------------------------------------------------------- lists
@pytest.mark.parametrize("trouble", ["none", "the usual question leaves some out", "the better question is refused", "the better one is incomplete"])
def test_every_list_is_found(ada, trouble):
    for name in "Biology", "Chemistry":
        ada.todo.add(f"{name} homework", name)
    ada.todo.add("Call grandma")
    if trouble == "the usual question leaves some out":
        ada.todo.leaves_out = {"lists": ("Tasks", "Biology", "Chemistry")}          # "Flagged Emails" is all that some accounts get
    elif trouble == "the better question is refused":
        ada.todo.refuses = {"/lists/delta": 403}
    elif trouble == "the better one is incomplete":
        ada.todo.leaves_out = {"delta": ("Tasks", "Biology")}
    answer = ada.imports()
    assert (answer["imported"], answer["details"]) == (3, "Microsoft account: maya@outlook.example.")
    usual = [url for _m, url, _p in ada.todo.asked if url.endswith("/todo/lists")]
    assert len(usual) == (trouble in ("the better question is refused", "the better one is incomplete"))


def test_an_answer_that_cant_be_complete_is_not_called_nothing(ada):
    ada.todo.add("Essay")
    ada.todo.leaves_out = {"lists": ("Tasks",), "delta": ("Tasks",)}
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave())))
    assert (r.status_code, r.get_json()["code"], r.get_json()["other_account"]) == (403, "MICROSOFT_REFUSED", True)
    assert r.get_json()["details"] == "Microsoft account: maya@outlook.example."
    ada.todo.add("Lab report", "Biology")
    assert ada.imports()["details"] == "Microsoft account: maya@outlook.example. Microsoft may not have shown us all of your lists."


def test_a_list_that_was_deleted_there(ada):
    """It may still be named, with nothing but its number. That is no list that Microsoft doesn't show us."""
    ada.todo.lists["Gone"], ada.todo.refuses = {"id": "AQMkGONE==", "@removed": {"reason": "deleted"}}, {"AQMkGONE==/tasks": 404}
    answer = ada.imports()
    assert (answer["summary"], answer["details"]) == ("Nothing is open in Microsoft To Do", "Microsoft account: maya@outlook.example.")


@pytest.mark.parametrize("names, said", [
    (["Trip"], "Microsoft didn’t show us “Trip”."), (["Trip", "Band"], "Microsoft didn’t show us “Trip” and “Band”."),
    (["Trip", "Band", "Club", "Team"], "Microsoft didn’t show us “Trip”, “Band” and 2 more lists."),
    (["The surprise party for the best teacher in the world"], "Microsoft didn’t show us “The surprise party for the best teacher…”.")])
def test_a_list_that_microsoft_doesnt_show_stops_nothing(ada, names, said):
    ada.todo.add("Essay")
    for name in names:
        ada.todo.make_list(name, isOwner=False, isShared=True)
        ada.todo.refuses[f"{ada.todo.lists[name]['id']}/tasks"] = 404
    answer = ada.imports()
    assert (answer["imported"], answer["details"]) == (1, f"Microsoft account: maya@outlook.example. {said}")
    ada.todo.tasks["Tasks"].clear()                     # and nothing to do doesn't mean that nothing can be read
    answer = ada.imports()
    assert (answer["summary"], answer["details"]) == ("Nothing is open in Microsoft To Do", f"Microsoft account: maya@outlook.example. {said}")


def test_not_a_single_list_is_shown(ada):
    ada.todo.refuses = {"/tasks": 403}
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave())))
    assert (r.status_code, r.get_json()["error"]) == (403, todo_import.NOT_SHOWN)


def test_many_tasks_in_many_lists(ada, monkeypatch):
    monkeypatch.setattr(todo_import, "MOST", 50)
    ada.todo.page = 7
    for n in range(120):
        ada.todo.add(f"Task {n}", f"List {n % 30}")
    five = threading.Barrier(todo_import.AT_ONCE + 1)

    def wait_for_a_fifth_question(path):                    # while there are four without an answer. It must not come
        if path.endswith("/tasks") and not five.broken:
            with contextlib.suppress(threading.BrokenBarrierError):
                five.wait(0.5)
    ada.todo.slow = wait_for_a_fifth_question
    first = ada.imports()
    assert first["imported"] == 50 and first["details"].endswith("Only 50 come at a time. Import again for the rest.")
    assert [ada.imports()["imported"], ada.imports()["imported"], ada.imports()["imported"]] == [50, 20, 0] and len(set(ada.titles())) == 120
    assert ada.todo.most_at_once == todo_import.AT_ONCE == 4                # Microsoft refuses a fifth question about one mailbox


# --------------------------------------------------------------------------- when something goes wrong
def test_microsoft_has_no_time_for_a_moment(ada):
    ada.todo.add("Essay")
    ada.todo.before = {"/tasks": [FakeResp(429, headers={"Retry-After": "1"}), FakeResp(503)], "/lists/delta": [requests.ConnectionError("down")]}
    assert ada.imports()["imported"] == 1


@pytest.mark.parametrize("answer", [FakeResp(429), FakeResp(503), FakeResp(200, content=b"<html>Welcome to our Wi-Fi</html>"), FakeResp(200, []), requests.Timeout()],
                         ids=["throttled", "busy", "not JSON", "a list", "slow"])
@pytest.mark.parametrize("where", ["/token", "/lists/delta", "/tasks", "/checklistItems"])
def test_microsoft_has_no_time_at_all(ada, answer, where):
    ada.todo.add("Essay", steps=["Outline"])
    ada.todo.steps, ada.todo.before = "never", {where: [answer] * 9}
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave())))
    nonsense = where == "/token" and not isinstance(answer, Exception)            # (there, whatever isn't a key is a no)
    assert (r.status_code, r.get_json()["error"]) == ((403, todo_import.NO_LOGIN) if nonsense else (502, todo_import.BUSY))
    assert ada.tasks() == [] and "other_account" not in r.get_json()


def test_there_is_an_end_to_the_patience(ada, monkeypatch):
    came = ada.arrive(ada.todo.login(ada.leave()))
    monkeypatch.setattr(todo_import, "PATIENCE", 0)
    before = len(ada.todo.asked)
    assert ada.finish(came).get_json()["code"] == "MICROSOFT_BUSY"
    assert not any("/todo/" in url for _m, url, _p in ada.todo.asked[before:])


@pytest.mark.parametrize("answer, code, text", [
    ({"error": "access_denied"}, "NOT_ALLOWED", todo_import.NOT_ALLOWED), ({"error": "temporarily_unavailable"}, "MICROSOFT_BUSY", todo_import.BUSY),
    ({"code": "of-somebody-else"}, "MICROSOFT_REFUSED", todo_import.NO_LOGIN), ({"nonsense": "1"}, "TOO_LATE", todo_import.TOO_LATE)],
    ids=["not allowed", "Microsoft is down", "a wrong code", "nothing"])
def test_a_login_that_comes_to_nothing(ada, answer, code, text):
    ada.todo.add("Essay")
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave(), **answer)))
    assert (r.get_json()["code"], r.get_json()["error"]) == (code, text) and r.status_code in (403, 409, 502) and ada.tasks() == []


def test_a_login_works_once_and_only_in_time(ada, monkeypatch):
    ada.todo.add("Essay")
    came = ada.arrive(ada.todo.login(ada.leave()))
    assert ada.finish({**came, "state": "todo.guessed"}).get_json()["code"] == "TOO_LATE"
    assert ada.finish(came).status_code == 200
    assert ada.finish(came).get_json()["code"] == "MICROSOFT_REFUSED"
    came, now = ada.arrive(ada.todo.login(ada.leave())), time.time()
    monkeypatch.setattr(time, "time", lambda: now + todo_import.LOGIN_SECONDS + 1)
    assert ada.finish(came).get_json()["code"] == "TOO_LATE"


def test_an_answer_without_a_key(ada, monkeypatch):
    came = ada.arrive(ada.todo.login(ada.leave()))
    monkeypatch.setattr(ada.todo, "_give_key", lambda data: FakeResp(200, {"token_type": "Bearer"}))
    assert ada.finish(came).get_json()["error"] == todo_import.NO_LOGIN


def test_a_mailbox_that_apps_cant_open(ada):
    """MailboxNotEnabledForRESTAPI: some accounts are like that."""
    ada.todo.refuses = {"/todo/lists": 404, "/todo/lists/delta": 404}
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave())))
    assert (r.status_code, r.get_json()["error"], r.get_json()["other_account"]) == (403, todo_import.NOT_SHOWN, True)


def test_when_too_many_wait_already(ada, monkeypatch):
    """Reading a list may take forty seconds, and all that time it keeps a thread of the server."""
    monkeypatch.setattr(throttle, "_places", 1)
    ada.todo.add("Essay")
    came = ada.arrive(ada.todo.login(ada.leave()))
    with ada.client.app.app_context(), throttle.waiting():
        r = ada.finish(came)
        assert (r.status_code, r.get_json()["code"], ada.tasks()) == (502, "MICROSOFT_BUSY", [])
    assert ada.finish(came).get_json()["imported"] == 1                 # nothing was used up


def test_an_account_with_more_than_we_can_read(ada, monkeypatch):
    """Nobody has that much in earnest, but whoever wants to stop the server does."""
    monkeypatch.setattr(todo_import, "MOST_ANSWERS", 30_000)
    for n in range(40):
        ada.todo.add(f"Task {n}", f"List {n % 4}", note="x" * 1000)         # each answer is small enough
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave())))
    assert (r.status_code, r.get_json()["error"], ada.tasks()) == (403, todo_import.TOO_MUCH, [])
    monkeypatch.setattr(todo_import, "MOST_ANSWERS", 300_000)
    assert ada.imports()["imported"] == 40


def test_an_account_without_a_name(ada, sql):
    ada.todo.refuses = {"/me": 403}
    ada.todo.add("Essay")
    assert ada.imports()["details"] == "" and sql.scalar("SELECT todo_account FROM users WHERE id = %s", ada.id) is None


def test_ten_imports_in_a_row_are_enough(ada):
    for _ in range(todo_import.IMPORTS[0]):
        ada.imports()
    r = ada.finish(ada.arrive(ada.todo.login(ada.leave())))
    assert r.status_code == 429 and r.get_json()["code"] == "RATE_LIMITED"


@pytest.mark.parametrize("meanwhile", ["DELETE FROM users WHERE id = %s", "UPDATE users SET session_version = session_version + 1 WHERE id = %s"],
                         ids=["the account is deleted", "all devices are logged out"])
def test_what_happened_while_microsoft_was_asked(ada, sql, monkeypatch, meanwhile):
    ada.todo.add("Essay")
    came = ada.arrive(ada.todo.login(ada.leave()))
    read = todo_import._read

    def slowly(*args):
        found = read(*args)
        sql(meanwhile, ada.id)
        return found
    monkeypatch.setattr(todo_import, "_read", slowly)
    r = ada.finish(came)
    assert (r.status_code, r.get_json()["code"]) == (401, "AUTH_REQUIRED") and ada.tasks() == []


# --------------------------------------------------------------------------- who may
def test_a_server_without_microsoft(client, monkeypatch):
    for name in "MS_CLIENT_ID", "MS_CLIENT_SECRET":
        monkeypatch.delenv(name, raising=False)
    r = client.post("/planner/import/todo", json={})
    assert (r.status_code, r.get_json()["code"]) == (503, "NOT_CONFIGURED")
    for page in "/planner", "/docs":
        assert "To Do" not in client.get(page, xhr=False).get_data(as_text=True)


def test_it_stands_out_until_somebody_has_done_it(ada):
    """A tab of its own in the row above the list, and after that an entry of the menu. The guide knows both."""
    def pages():
        return [ada.client.get(page, xhr=False).get_data(as_text=True) for page in ("/planner", "/docs")]
    planner, guide = pages()
    assert 'id="plMigrate"' in planner and 'id="plImport"' in planner and planner.count("<span>Migrate from To Do</span>") == 1
    assert "Press <strong>Migrate from To Do</strong>" in guide and "also under Planner → Export." in guide
    ada.imports()
    planner, guide = pages()
    assert 'id="plMigrate"' not in planner and "<strong>Migrate from To Do</strong>" in planner and "Import &amp; export" in planner
    assert "Press <strong>Migrate from To Do</strong>" in guide and "also under Planner → Import &amp; export." in guide


def test_the_guide_of_an_account_that_was_deleted_just_now(ada, account_deleted_meanwhile):
    r = ada.client.get("/docs", xhr=False)
    assert r.status_code == 200 and "Migrate from To Do" not in r.get_data(as_text=True)


def test_a_guest_of_the_demo_has_no_account_to_import_from(start_demo, microsoft_is_set_up):
    guest = start_demo()
    assert "data-todo-import" not in guest.get("/planner", xhr=False).get_data(as_text=True)
    for address in "/planner/import/todo", "/planner/import/todo/finish":
        assert guest.post(address, json={}).get_json()["code"] == "NOT_IN_DEMO"


def test_whoever_takes_over_an_account_picks_their_own(ada, app, sql):
    """Else Microsoft would greet the owner with the address of whoever had it before."""
    ada.imports()
    with app.app_context():
        import db
        ownership.shut_out(db.get_db(), ada.id)
        db.get_db().commit()
    assert sql.scalar("SELECT todo_account FROM users WHERE id = %s", ada.id) is None


def test_connecting_a_calendar_still_goes_to_the_calendar(client, microsoft_is_set_up):
    there = parse_qs(urlparse(client.raw.get("/api/calendar/microsoft/connect").headers["Location"]).query)
    assert there["scope"] == [microsoft.SCOPES] and not there["state"][0].startswith(todo_import.STATE) and there["prompt"] == ["select_account"]
    r = client.raw.get(f"/api/calendar/microsoft/callback?state={there['state'][0]}&error=access_denied")
    assert r.headers["Location"] == "/calendar?outlook_error=access_denied"
