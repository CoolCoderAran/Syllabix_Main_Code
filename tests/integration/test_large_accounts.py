"""How much one account can hold, and what the server does with one that holds a lot.

A page with every task is put together in memory and takes many times what their texts take. A visitor of the demo could write 40 MB of notes in 17
seconds, and each of four ordinary pages after that needed more than the whole server has: it was ended, again and again, for everybody.
"""
import contextlib
import csv
import io
import json
import threading
import tracemalloc

import pytest
from flask import g
from psycopg.pq import TransactionStatus

import calendar_engine as engine
import calendar_sync
import dashboard_data
import db
import planner_view
import room
import syllabus_ingest
import task_export
import throttle
from support.calendar_fakes import vcal, vevent
from support.clock import days_ahead

FULL = {"Your account is full. Settings → Your data can delete completed tasks for good.", "Your calendar is full. Delete events that you no longer need."}


@pytest.fixture
def side_by_side(monkeypatch):
    """``side_by_side(module, "name", 4)``: this function only goes on once four are in it together."""
    def watch(module, name, count):
        real, all_there = getattr(module, name), threading.Barrier(count, timeout=20)

        def watched(*args, **kwargs):
            all_there.wait()
            return real(*args, **kwargs)
        monkeypatch.setattr(module, name, watched)
    return watch


class Turn:
    """Instead of the lock in throttle.py: it knows how many have come to it."""
    def __init__(self):
        self.lock, self.came = threading.Lock(), threading.Semaphore(0)
        self.release = self.lock.release

    def acquire(self, timeout):
        self.came.release()
        return self.lock.acquire(timeout=timeout)


@pytest.fixture
def one_by_one(monkeypatch):
    """``one_by_one(module, "name", 4)`` -> a list: how many were in this function together, each time that it was called. The first call waits
    until all four stand in line."""
    def watch(module, name, count):
        real, turn, inside, seen = getattr(module, name), Turn(), [], []
        monkeypatch.setattr(throttle, "_turn", turn)

        def watched(*args, **kwargs):
            inside.append(1)
            if not seen:
                assert all(turn.came.acquire(timeout=20) for _ in range(count))
            seen.append(len(inside))
            try:
                return real(*args, **kwargs)
            finally:
                inside.pop()
        monkeypatch.setattr(module, name, watched)
        return seen
    return watch


def together(*calls):
    """What these functions return when they are called at the same time."""
    results = [None] * len(calls)

    def run(i):
        results[i] = calls[i]()
    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def lecture(uid, day):
    at = days_ahead(day)[:10].replace("-", "")
    return vevent(uid, "Seminar", f"{at}T100000Z", f"{at}T110000Z")


def opened(client, path):
    """The status, once all of the answer has been read."""
    with client.raw.get(path) as r:
        return r.status_code


# --------------------------------------------------------------------------- one after the other
@pytest.mark.parametrize("path, module, name", [
    ("/planner", planner_view, "build_view"), ("/planner/view", planner_view, "build_view"), ("/planner/export", task_export, "task_rows"),
    ("/calendar/export.ics", engine, "feed_events"),
    ("/dashboard", dashboard_data, "build"),
    (f"/api/calendar/feed?start={days_ahead(0)[:10]}&end={days_ahead(9)[:10]}", calendar_sync.trust, "for_blocks")])
def test_the_pages_of_large_accounts_are_made_one_after_the_other(make_client, seed, side_by_side, one_by_one, monkeypatch, path, module, name):
    small, large = make_client(), make_client()
    for c, notes in (small, "x"), (large, "x" * (room.MUCH + 1)):
        seed.task(c.user_id, "Essay", notes=notes, due_date=days_ahead(1)[:10])
    with monkeypatch.context() as patch:
        patch.setattr(module, name, getattr(module, name))
        side_by_side(module, name, 4)
        assert together(*[lambda: opened(small, path)] * 4) == [200] * 4
    seen = one_by_one(module, name, 4)
    assert together(*[lambda: opened(large, path)] * 4) == [200] * 4 and set(seen) == {1}


def test_the_planner_of_a_large_account_fetches_its_tasks(client, seed):
    """Inside of the page they would be in memory up to eight times: escaped, joined and encoded."""
    def embedded():
        with client.raw.get("/planner") as r:
            page = r.get_data(as_text=True)
        return json.loads(page.partition('id="planner-data">')[2].partition("</script>")[0]), len(page)
    seed.task(client.user_id, "Essay", notes="A line")
    view, _size = embedded()
    assert [t["title"] for t in view["tasks"]] == ["Essay"] and not view.get("later")
    seed.task(client.user_id, "Reading", notes="<" * (room.MUCH + 1))
    view, size = embedded()
    assert view["later"] is True and view["tasks"] == view["all_tasks"] == [] and view["tz"] == "UTC" and size < 200_000
    with client.raw.get("/planner/view") as r:
        assert {t["title"] for t in r.get_json()["tasks"]} == {"Essay", "Reading"}


def test_the_address_for_other_calendars_waits_its_turn_too(client, seed, one_by_one):
    address = client.post("/api/calendar/subscription/enable").get_json()["url"]
    seed.event(client.user_id, "Seminar", days_ahead(1, "10:00"), days_ahead(1, "11:00"), source="calendar", description="x" * (room.MUCH + 1))
    seen = one_by_one(engine, "feed_events", 3)
    assert together(*[lambda: opened(client, address[address.index("/calendar/feed/"):])] * 3) == [200] * 3 and set(seen) == {1}


def test_the_next_one_waits_until_the_answer_has_been_sent(client, make_client, seed, monkeypatch):
    """Until then it is in memory, and somebody with a bad connection takes a while to read it."""
    monkeypatch.setattr(throttle, "PATIENCE", 0.05)
    seed.task(client.user_id, "Essay", notes="x" * (room.MUCH + 1))
    first = client.raw.get("/planner")
    page, answer = client.raw.get("/planner"), client.get("/planner/view")             # (neither gets the turn)
    assert page.status_code == 503 and "Syllabix is busy right now. Please try again in a moment." in page.get_data(as_text=True)
    assert (answer.status_code, answer.get_json()["error"]) == (503, "Syllabix is busy right now. Please try again in a moment.")
    assert make_client().raw.get("/planner").status_code == 200                       # nobody else notices
    first.close()
    assert opened(client, "/planner") == 200


def test_an_answer_that_nobody_reads_does_not_keep_the_others_waiting_for_long(client, make_client, seed, monkeypatch):
    """A phone that loses its connection: it can take a quarter of an hour until our side notices."""
    monkeypatch.setattr(room, "LONGEST", 0.05)
    other = make_client()
    for c in client, other:
        seed.task(c.user_id, "Essay", notes="x" * (room.MUCH + 1))
    first = client.raw.get("/planner/view")
    assert opened(other, "/planner/view") == 200
    first.close()                                       # (it has given its turn back already, and must not do that twice)
    assert opened(other, "/planner/view") == 200 and not throttle._turn.locked() and not throttle._waits


def test_only_what_a_page_shows_counts(client, seed, one_by_one):
    """Three calendars full of long descriptions don't make the planner any larger."""
    seed.event(client.user_id, "Seminar", days_ahead(1, "10:00"), days_ahead(1, "11:00"), description="x" * (room.MUCH + 1))
    seen = one_by_one(planner_view, "build_view", 0)
    assert opened(client, "/planner") == opened(client, "/planner/view") == 200 and seen == [1, 1]
    assert not throttle._turn.came.acquire(blocking=False)
    assert opened(client, "/dashboard") == 200 and throttle._turn.came.acquire(blocking=False)


def test_an_error_does_not_keep_the_turn(client, seed, monkeypatch):
    monkeypatch.setattr(throttle, "PATIENCE", 0.05)
    seed.task(client.user_id, "Essay", notes="x" * (room.MUCH + 1))
    assert opened(client, "/planner/export?format=pdf") == 400 and opened(client, "/planner") == 200


def test_files_are_read_one_after_the_other(make_client, one_by_one, use_ai):
    use_ai()
    seen = one_by_one(engine, "import_ics_text", 3)
    others = [make_client() for _ in range(3)]

    def send(c, path):
        return lambda: c.raw.post(path, data={"file": (io.BytesIO(vcal(lecture("a@x", 1)).encode()), "a.ics")},
                                  headers={"X-CSRF-Token": c.csrf, "X-Requested-With": "XMLHttpRequest"}).status_code
    assert together(*[send(c, "/api/calendar/ics/import") for c in others]) == [201] * 3 and set(seen) == {1}
    seen = one_by_one(syllabus_ingest, "extract_pdf_text", 3)
    assert together(*[send(c, "/api/intelligence/ingest") for c in others]) == [400] * 3 and set(seen) == {1}


def test_one_student_gets_half_of_the_places(app, monkeypatch):
    """Otherwise the questions of a single account would leave none for the rest of the class."""
    monkeypatch.setattr(throttle, "_places", 4)
    with app.app_context(), contextlib.ExitStack() as places:
        def ask(who):
            g._auth_user_id = who
            return places.enter_context(throttle.waiting())
        assert [ask(1) for _ in range(3)] == [True, True, False]
        assert [ask(2), ask(3), ask(4)] == [True, True, False]
    assert not throttle._waits


def test_guests_share_their_places_with_everybody_where_they_are(client, start_demo, seed):
    """Two demos would otherwise be enough to take all places from the whole site."""
    guest = start_demo("203.0.113.7")
    for c, whose in (guest, "guests at 203.0.113.7"), (client, client.user_id):
        seed.task(c.user_id, "Essay", notes="x" * (room.MUCH + 1))
        with c.raw.get("/planner/view") as answer:
            assert answer.status_code == 200 and set(throttle._waits) == {whose}


# --------------------------------------------------------------------------- what an account can hold
@pytest.fixture
def nearly_full(client, seed, monkeypatch):
    """There is room for one more task with a line of notes, but not for a long text."""
    monkeypatch.setattr(room, "MOST", 1500)
    client.task = seed.task(client.user_id, "Essay", notes="x" * 400, due_date=days_ahead(1)[:10], recurrence="daily")
    client.event = seed.event(client.user_id, "Practice", days_ahead(1, "10:00"), days_ahead(1, "11:00"), description="x" * 400)
    return client


def refused(r):
    return r.status_code == 409 and r.get_json()["error"] in FULL


def test_tasks_need_room(nearly_full, sql):
    c, long = nearly_full, "x" * 2000
    assert refused(c.post("/planner/add", json={"title": "Draft", "notes": long}))
    assert refused(c.post(f"/planner/update/{c.task}", json={"notes": long}))
    assert c.post("/planner/add", json={"title": "Draft", "notes": "One line"}).status_code == 201
    assert refused(c.post(f"/planner/toggle/{c.task}", json={"completed": True}))                    # (the next one has the same notes)
    assert c.post(f"/planner/update/{c.task}", json={"notes": "x" * 399}).status_code == 200           # shorter is always possible
    assert c.post("/planner/batch", json={"action": "edit", "task_ids": [c.task], "changes": {"priority": 1}}).status_code < 500
    assert sql("SELECT title, length(notes) AS notes, completed FROM planner_tasks WHERE user_id = %s ORDER BY id", c.user_id) == [
        {"title": "Essay", "notes": 399, "completed": 0}, {"title": "Draft", "notes": 8, "completed": 0}]
    room.MOST = 0
    assert c.post(f"/planner/update/{c.task}", json={"notes": "x" * 300}).status_code == 200 and refused(c.post(f"/planner/update/{c.task}", json={"notes": "x" * 301}))


def test_deleting_the_old_ones_makes_room(nearly_full, sql):
    c, draft = nearly_full, {"title": "Draft", "notes": "x" * 700}
    assert c.post(f"/planner/delete/{c.task}").status_code == 200 and refused(c.post("/planner/add", json=draft))       # (it can still be undone)
    assert c.post("/api/settings/data/completed-tasks", json={"confirm": True}).status_code == 200
    assert c.post("/planner/add", json=draft).status_code == 201


def test_events_need_room(nearly_full, sql):
    c, long = nearly_full, "x" * 2000
    at = {"start_time": days_ahead(2)[:10] + "T10:00", "end_time": days_ahead(2)[:10] + "T11:00", "anyway": True}
    assert refused(c.post("/api/calendar/events/add", json={"title": "Seminar", "description": long, **at}))
    assert refused(c.post(f"/api/calendar/events/update/{c.event}", json={"title": "Practice", "description": long, **at}))
    assert c.post("/api/calendar/events/add", json={"title": "Seminar", "description": "Room 4", **at}).status_code == 201
    assert sql("SELECT title, length(description) AS n FROM events WHERE user_id = %s ORDER BY id", c.user_id) == [{"title": "Practice", "n": 400}, {"title": "Seminar", "n": 6}]
    assert c.post(f"/api/calendar/events/delete/{c.event}").status_code == 200
    assert c.post("/api/calendar/events/add", json={"title": "Seminar", "description": "x" * 500, **at}).status_code == 201
    assert refused(c.post(f"/api/calendar/events/restore/{c.event}"))                                # it would be too much with that one


def test_a_calendar_that_does_not_fit_is_not_imported(nearly_full, sql):
    c = nearly_full
    r = c.post("/api/calendar/ics/import", json={"text": vcal(*[lecture(f"{i}@x", i) for i in range(1, 9)])})
    assert (r.status_code, r.get_json()["code"]) == (400, "ICS_TOO_MANY")
    assert r.get_json()["error"] == "Your calendars hold more than Syllabix can keep. Remove one that you don’t need."
    assert sql.scalar("SELECT COUNT(*) FROM events WHERE user_id = %s", c.user_id) == 1 and sql.scalar("SELECT COUNT(*) FROM calendar_connections WHERE user_id = %s", c.user_id) == 0


# --------------------------------------------------------------------------- the export
def test_the_export_of_a_very_large_account_fits_into_memory(client, sql):
    """It had everything in memory several times over: 90 MB of imported calendars made 400 MB of it."""
    sql("""INSERT INTO events (user_id, title, description, start_time, end_time, source)
           SELECT %s, 'E' || g, repeat('text ', 1000), %s, %s, 'ics' FROM generate_series(1, 4000) g""", client.user_id, days_ahead(1, "10:00"), days_ahead(1, "11:00"))
    for kind in "json", "csv":
        r = client.raw.get(f"/settings/export?format={kind}", buffered=False)
        size, ends = 0, b""
        tracemalloc.start()
        try:
            for piece in r.iter_encoded():
                size, ends = size + len(piece), (ends + piece)[-100:]
            most = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
            r.close()
        assert r.status_code == 200 and size > 20_000_000 and most < 8_000_000, (kind, size, most)
        assert ends.rstrip().endswith(b"}" if kind == "json" else b"last_notification")


def test_an_export_that_is_still_being_sent_has_its_connection_to_itself(client, sql):
    """Flask gives the one of the request back to the pool before the first piece is sent. Somebody else would have got it, with the export in it."""
    sql("""INSERT INTO events (user_id, title, description, start_time, end_time, source)
           SELECT %s, 'E' || g, repeat('text ', 1000), %s, %s, 'ics' FROM generate_series(1, 300) g""", client.user_id, days_ahead(1, "10:00"), days_ahead(1, "11:00"))
    with client.raw.get("/settings/export?format=json", buffered=False) as r, contextlib.ExitStack() as others:
        pieces = r.iter_encoded()
        next(pieces)
        for _ in range(db.get_pool().max_size - 1):
            assert others.enter_context(db.get_pool().connection()).info.transaction_status == TransactionStatus.IDLE
        assert b"".join(pieces).count(b'"title": "E') > 250


def test_an_export_leaves_some_threads_for_the_others(client, monkeypatch):
    monkeypatch.setattr(throttle, "_places", 0)
    r = client.raw.get("/settings/export")
    assert r.status_code == 503 and "Syllabix is busy right now." in r.get_data(as_text=True)


def test_the_export_is_one_document(client, seed, sql):
    seed.task(client.user_id, "Essay", notes="Line 1\nLine 2, “quoted”")
    for i in range(3):
        seed.event(client.user_id, f"Seminar {i}", days_ahead(i, "10:00"), days_ahead(i, "11:00"))
    text = client.raw.get("/settings/export?format=json").get_data(as_text=True)
    data = json.loads(text)
    assert text == json.dumps(data, indent=2) and [e["title"] for e in data["events"]] == ["Seminar 0", "Seminar 1", "Seminar 2"] and data["rules"] == []
    rows = list(csv.reader(io.StringIO(client.raw.get("/settings/export").get_data(as_text=True))))
    assert rows[0] == ["TASKS"] and [row[1] for row in rows if len(row) == 9 and row[1].startswith("Seminar")] == ["Seminar 0", "Seminar 1", "Seminar 2"]
    assert [row[0] for row in rows if len(row) == 1] == ["TASKS", "FOCUS SESSIONS (UTC)", "CALENDAR EVENTS (UTC)", "MEMORY REVIEWS (UTC)", "SCHEDULING RULES", "SYLLABIX AI CHATS (UTC)",
                                                         "NOTEPAD", "text", "ACHIEVEMENTS", "FEEDBACK (UTC)", "NOTIFICATIONS (UTC)", "DEVICES WITH NOTIFICATIONS (UTC)"]
