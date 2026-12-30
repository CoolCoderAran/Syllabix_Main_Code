"""Two things at the same time: never by accident, because it is asked or refused, and never without a word where it happens all the same."""
from datetime import datetime, timedelta, timezone

import pytest

DAY = "2030-01-08"
BIOLOGY = "“Biology” is at that time: Jan 8, 2030, 10:00 AM–11:00 AM."


@pytest.fixture
def add(client):
    return lambda title, start, end, **more: client.post("/api/calendar/events/add", json={
        "title": title, "start_time": f"{DAY}T{start}", "end_time": f"{DAY}T{end}", **more})


@pytest.fixture
def there(client, sql):
    return lambda: [r["title"] for r in sql("SELECT title FROM events WHERE user_id = %s AND is_deleted = 0 ORDER BY id", client.user_id)]


def test_a_taken_time_is_asked_about_first(add, there):
    """It was saved without a word: only dragging had ever looked."""
    assert add("Biology", "10:00", "11:00").status_code == 201
    r = add("Dentist", "10:30", "11:30")
    assert (r.status_code, r.get_json()["code"], r.get_json()["error"]) == (409, "TIME_TAKEN", BIOLOGY) and there() == ["Biology"]
    assert add("Dentist", "10:30", "11:30", anyway=True).status_code == 201 and there() == ["Biology", "Dentist"]        # they mean it


@pytest.mark.parametrize("start, end, status", [
    ("09:00", "10:00", 201), ("11:00", "12:00", 201), ("09:00", "10:01", 409), ("10:59", "12:00", 409), ("10:15", "10:45", 409), ("09:00", "12:00", 409), ("10:00", "11:00", 409)])
def test_right_before_and_right_after_is_free(add, start, end, status):
    add("Biology", "10:00", "11:00")
    assert add("Lab", start, end).status_code == status


def test_another_time_is_asked_about_and_other_words_are_not(client, sql, add):
    add("Biology", "10:00", "11:00")
    event = add("Dentist", "10:30", "11:30", anyway=True).get_json()["event_id"]

    def change(title, start, end, **more):
        return client.post(f"/api/calendar/events/update/{event}", json={"title": title, "start_time": f"{DAY}T{start}", "end_time": f"{DAY}T{end}", **more})
    assert change("Dr. Lee", "10:30", "11:30").status_code == 200                       # where it is has been answered before
    assert change("Dr. Lee", "14:00", "15:00").status_code == 200                       # (it isn't in its own way either)
    assert change("Dr. Lee", "14:30", "15:30").status_code == 200
    r = change("Dr. Lee", "10:45", "11:45")
    assert (r.status_code, r.get_json()["error"]) == (409, BIOLOGY)
    assert sql.scalar("SELECT start_time FROM events WHERE id = %s", event) == f"{DAY} 14:30:00"
    assert change("Dr. Lee", "10:45", "11:45", anyway=True).status_code == 200


def test_what_takes_no_time_is_in_nobodys_way(client, make_client, seed, sql, add):
    at = f"{DAY} 10:00:00", f"{DAY} 11:00:00"
    seed.event(client.user_id, "Spirit week", DAY, "2030-01-09", is_all_day=1)
    seed.event(client.user_id, "Canceled", *at, is_deleted=1)
    seed.event(client.user_id, "Marked as free", *at, transparency="transparent")
    seed.event(client.user_id, "Essay due", f"{DAY} 10:30:00", f"{DAY} 10:30:00")
    seed.event(make_client().user_id, "Somebody else’s", *at)
    off = sql.insert("calendar_connections", user_id=client.user_id, provider="ics", external_calendar_id="x", display_name="x", is_visible=False)
    seed.event(client.user_id, "In a calendar that is switched off", *at, provider="ics", connection_id=off)
    seed.task(client.user_id, "Homework", due_date=DAY, due_time="10:30")
    assert add("Lab", "10:00", "11:00").status_code == 201
    assert client.post("/api/calendar/events/add", json={"title": "Field day", "start_time": DAY, "end_time": "2030-01-09", "is_all_day": True}).status_code == 201


def test_for_a_study_block_it_says_who_gives_way(client, seed, add):
    seed.event(client.user_id, "Study: Essay", f"{DAY} 10:00:00", f"{DAY} 11:00:00", source="ai", planner_task_id=seed.task(client.user_id, "Essay"))
    assert add("Dentist", "10:30", "11:30").get_json()["error"] == ("“Study: Essay” is at that time: Jan 8, 2030, 10:00 AM–11:00 AM. "
                                                                 "If you save anyway, “Plan my week” finds another time for it.")


def test_syllabix_ai_adds_nothing_onto_something_else(client, sql, add, there):
    def apply(*blocks):
        return client.post("/api/calendar/apply-schedule", json={"blocks": [
            {"title": title, "date": DAY, "start_time": start, "end_time": end} for title, start, end in blocks]})
    add("Biology", "10:00", "11:00")
    r = apply(("Study: Essay", "09:00", "09:45"), ("Study: Lab", "10:30", "11:15"))
    assert (r.status_code, r.get_json()["code"]) == (409, "TIME_TAKEN") and there() == ["Biology"]
    assert r.get_json()["error"] == BIOLOGY + " Nothing was added. Ask Syllabix AI for another time."
    assert apply(("Study: Essay", "09:00", "09:45"), ("Study: Lab", "11:00", "11:45")).status_code == 201
    assert "“Study: Lab” is at that time" in apply(("Study: Talk", "11:30", "12:00")).get_json()["error"]          # what it has added before counts, too


def test_a_study_block_that_collides_says_so_everywhere(client, seed, sql):
    """An event from Google comes in whatever is there, and the Planner went on praising the time of the study block."""
    start = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=2)
    span = [(start + timedelta(hours=h)).strftime("%Y-%m-%d %H:%M:%S") for h in (0, 1)]
    task = seed.task(client.user_id, "Essay", due_date=(start + timedelta(days=5)).date().isoformat())
    block = seed.event(client.user_id, "Study: Essay", *span, source="ai", planner_task_id=task)

    def says():
        row = next(t for t in client.get("/planner/view").get_json()["tasks"] if t["id"] == task)["next_block"]["why"]
        feed = client.get("/api/calendar/feed", query_string={"start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat()}).get_json()["feed"]
        assert next(e for e in feed if e["id"] == block and e["entity_type"] == "event")["why"] == row
        assert row["text"] in client.get("/dashboard").get_data(as_text=True)
        return row
    assert says()["kind"] != "taken"                                                    # it is not in its own way
    other = seed.event(client.user_id, "Dentist", span[0], span[1], source="google", provider="google")
    assert says() == {"kind": "taken", "icon": "triangle-alert", "text": "At the same time as “Dentist”",
                      "facts": ["At the same time as “Dentist”", "“Plan my week” finds another time"]}
    sql("UPDATE events SET transparency = 'transparent' WHERE id = %s", other)
    assert says()["kind"] != "taken"
    sql("UPDATE events SET transparency = 'opaque', start_time = %s, end_time = %s WHERE id = %s",
        span[1], (start + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), other)
    assert says()["kind"] != "taken"                                                    # right after it
