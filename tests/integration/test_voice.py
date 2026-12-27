"""Voice input for Syllabix AI (backend/voice.py), against a stand-in for AssemblyAI that checks every request (support/fakes.py):
one key switches it on, what is said comes back as clean text, nothing of it is kept, and every failure has words of its own."""
import io
import logging
import re
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit

import pytest
from flask import g

import voice

SECOND = b"\x01\x02" * voice.RATE
SAID = b"\x10\x20" * (voice.RATE * 3)           # three seconds
MIC = 'id="voiceMic"'


@pytest.fixture
def say(client):
    def send(sound=SAID, who=client, **kw):
        return who.raw.post("/api/ai/voice", data=sound, content_type="audio/pcm", headers=who._headers({}), **kw)
    return send


def page(who):
    return who.raw.get("/ai").get_data(as_text=True)


# --------------------------------------------------------------------------- one key
def test_without_a_key_there_is_no_microphone_and_nothing_is_sent(client, say, assemblyai, monkeypatch):
    assert MIC in page(client) and assemblyai.key not in page(client)                           # (the key stays on the server)
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", " ")
    r = say()
    assert MIC not in page(client) and "voice.js" not in page(client)
    assert (r.status_code, r.get_json()["code"]) == (503, "VOICE_NOT_CONFIGURED") and not assemblyai.heard


def test_a_chat_that_cant_answer_needs_no_microphone(client, assemblyai, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    assert MIC not in page(client)


def test_only_the_chat_uses_it(client, assemblyai):
    for path in ("/dashboard", "/planner", "/calendar", "/focus", "/analytics", "/settings", "/docs"):
        html = client.raw.get(path).get_data(as_text=True)
        assert MIC not in html and "voice.js" not in html, path
    assert "quick_add.js" in client.raw.get("/dashboard").get_data(as_text=True)               # (their own way of listening)


# --------------------------------------------------------------------------- what is said, and what AssemblyAI gets
def test_what_is_said_comes_back_as_clean_text(client, say, assemblyai):
    assemblyai.answers = [{"text": "um can you plan uh friday no monday", "llm_response": " Can you plan Monday?\n"}]
    r = say()
    assert r.status_code == 200 and r.get_json() == {"success": True, "text": "Can you plan Monday?", "left": voice.PER_MONTH - 3}
    [request] = assemblyai.heard
    assert request.audio == SAID and request.seconds == 3
    assert request.settings["rewrite_mode"] == "smart" and "don't answer" in request.settings["llm_instruction"]


def test_assemblyai_gets_the_recording_and_nothing_about_the_student(client, say, assemblyai, sql):
    """The privacy policy says so."""
    student = sql.one("SELECT username, email, display_name FROM users WHERE id = %s", client.user_id)
    say()
    [request] = assemblyai.heard
    settings = str(request.settings)
    assert request.settings == voice.HOW                                                       # the same for everybody
    assert set(request.headers) <= {"Host", "User-Agent", "Accept-Encoding", "Accept", "Connection", "Authorization", "Content-Length", "Content-Type"}
    for secret in filter(None, student.values()):
        assert secret not in settings + str(request.headers) and secret.encode() not in request.body


def test_it_goes_to_the_eu_and_the_policy_says_the_same(anon):
    """AssemblyAI trains no model on what its servers in the EU get. Another address would break a promise."""
    address = urlsplit(voice.ADDRESS)
    assert (address.scheme, address.hostname) == ("https", "dictation.eu.assemblyai.com")
    policy = re.sub(r"\s+", " ", anon.get("/privacy").get_data(as_text=True))
    assert "how many seconds you have spoken there in the current month, for the limit of one hour a month" in policy
    assert "AssemblyAI" in policy and "servers in the European Union" in policy
    assert f"at most {voice.MOST_SECONDS // 60 and 'two'} minutes" in policy


def test_the_words_as_spoken_are_better_than_nothing(say, assemblyai):
    assemblyai.answers = [{"text": "um plan my week", "llm_response": None, "llm_error": "timeout"}]
    assert say().get_json()["text"] == "um plan my week"


def test_silence_is_no_error(say, assemblyai):
    assemblyai.answers = [{"text": "", "llm_response": None}]
    assert say().get_json() == {"success": True, "text": "", "left": voice.PER_MONTH - 3}


# --------------------------------------------------------------------------- nothing is kept
def test_neither_the_recording_nor_the_text_is_kept_or_logged(client, say, assemblyai, sql, caplog):
    assemblyai.answers = ["My secret is a dragon."]
    caplog.set_level(logging.DEBUG)
    assert say().get_json()["text"] == "My secret is a dragon."
    everything = caplog.text + "".join(str(sql(f'SELECT * FROM "{table["name"]}"')) for table in sql(
        "SELECT table_name AS name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"))
    assert "dragon" not in everything and assemblyai.key not in everything and repr(SAID[:40]) not in everything
    row = sql.one("SELECT * FROM ai_request_metrics WHERE user_id = %s AND endpoint = 'voice'", client.user_id)
    assert (row["status"], row["model"], row["error_code"]) == ("ok", "assemblyai-dictation-smart", None)


def test_no_database_connection_waits_for_assemblyai(app, client, say, assemblyai, monkeypatch):
    held, post = [], voice.requests.post
    monkeypatch.setattr(voice.requests, "post", lambda *a, **kw: held.append("db" in g) or post(*a, **kw))
    assert say().status_code == 200 and held == [False]


# --------------------------------------------------------------------------- failures
@pytest.mark.parametrize("answer, status, code, again", [
    ((401, {"title": "Unauthorized", "detail": "Invalid API key"}), 503, "VOICE_UNAVAILABLE", False),
    ((402, {"error": "Payment required"}), 503, "VOICE_UNAVAILABLE", False),
    ((429, {"title": "Too Many Requests"}), 503, "VOICE_BUSY", True),
    ((503, {"title": "Capacity Exceeded"}), 503, "VOICE_BUSY", True),
    ((400, {"title": "Bad Audio"}), 502, "VOICE_UNREADABLE", False),
    ((415, b"no"), 502, "VOICE_UNREADABLE", False),
    ((500, b"<html>"), 502, "VOICE_ERROR", True),
    ((504, ["odd"]), 502, "VOICE_ERROR", True),
    ((200, b"not json"), 502, "VOICE_ERROR", True),
    ((200, ["odd"]), 502, "VOICE_ERROR", True),
])
def test_every_no_of_assemblyai_has_words_for_the_student(client, say, assemblyai, sql, caplog, answer, status, code, again):
    assemblyai.answers = [answer]
    r = say()
    body = r.get_json()
    assert (r.status_code, body["code"], body["retryable"]) == (status, code, again)
    assert "AssemblyAI" not in body["error"] and "key" not in body["error"].lower()             # that is for the operator...
    if answer[0] != 200:
        assert f"AssemblyAI answered {answer[0]}: " in caplog.text                                # ...who finds it in the log
    assert sql.one("SELECT status, error_code FROM ai_request_metrics WHERE user_id = %s", client.user_id) == {"status": "error", "error_code": code}


def test_a_recording_never_goes_on_to_another_address(say, assemblyai):
    assemblyai.answers = [(307, {}, {"Location": assemblyai.address})]
    assert say().get_json()["code"] == "VOICE_ERROR" and len(assemblyai.heard) == 1


def test_a_service_that_hangs_or_is_gone(say, assemblyai, monkeypatch, caplog):
    gate = threading.Event()
    assemblyai.answers = [lambda request: gate.wait(10) and "Too late."]
    monkeypatch.setattr(voice, "PATIENCE", (1, 0.2))
    r = say()
    gate.set()
    assert (r.status_code, r.get_json()["code"], r.get_json()["retryable"]) == (504, "VOICE_TIMEOUT", True)
    monkeypatch.setattr(voice, "ADDRESS", "http://127.0.0.1:9/v1/transcribe/live")
    r = say()
    assert (r.status_code, r.get_json()["code"], r.get_json()["retryable"]) == (502, "VOICE_UNREACHABLE", True)
    assert re.findall(r"AssemblyAI didn't answer: (\w+)", caplog.text) == ["ReadTimeout", "ConnectionError"]


# --------------------------------------------------------------------------- limits
@pytest.mark.parametrize("sound, status, code", [
    (b"", 400, "VOICE_TOO_SHORT"), (SECOND[:voice.LEAST_BYTES - 2], 400, "VOICE_TOO_SHORT"), (SAID + b"\x01", 400, "VOICE_TOO_SHORT"),
    (SECOND * 120 + b"\x01\x02", 413, "VOICE_TOO_LONG"),
], ids=["nothing", "a click", "half a sample", "two minutes and a bit"])
def test_a_recording_has_a_length(say, assemblyai, sound, status, code):
    r = say(sound)
    assert (r.status_code, r.get_json()["code"]) == (status, code) and not assemblyai.heard


def test_the_shortest_and_the_longest_recording_are_taken(say, assemblyai):
    assert [say(sound).status_code for sound in (SECOND[:voice.LEAST_BYTES], SECOND * 120)] == [200, 200]
    assert [request.seconds for request in assemblyai.heard] == [voice.LEAST_SECONDS, voice.MOST_SECONDS]


def test_nobody_gets_around_the_length_by_not_saying_it(client, assemblyai):
    endless = io.BytesIO(SECOND * 600)
    r = client.raw.post("/api/ai/voice", input_stream=endless, content_type="audio/pcm",
                        headers=client._headers({"Transfer-Encoding": "chunked"}), environ_overrides={"wsgi.input_terminated": True})
    assert (r.status_code, r.get_json()["code"]) == (413, "VOICE_TOO_LONG") and not assemblyai.heard
    assert endless.tell() <= voice.MOST_BYTES + 1                                                   # the rest isn't even read


def test_every_student_has_their_own_limit(client, make_client, say, assemblyai, monkeypatch):
    monkeypatch.setattr(voice, "PER_MINUTE", 2)
    assert [say().status_code for _ in range(3)] == [200, 200, 429] and len(assemblyai.heard) == 2
    refused = say().get_json()
    assert "voice messages" in refused["error"] and refused["retryable"] and say(who=make_client()).status_code == 200


def test_what_cant_be_sent_costs_nothing_of_it(client, say, assemblyai, monkeypatch):
    monkeypatch.setattr(voice, "PER_MINUTE", 1)
    assert say(b"").status_code == 400 and say().status_code == 200


def test_it_is_not_for_strangers(anon, client, assemblyai):
    with anon.session_transaction() as session:
        session["csrf_token"] = "T"
    assert anon.post("/api/ai/voice", data=SAID, headers={"X-CSRF-Token": "T"}).status_code == 401
    assert client.raw.post("/api/ai/voice", data=SAID, content_type="audio/pcm").status_code == 403         # no token: another site asks
    assert not assemblyai.heard


def test_guests_of_the_demo_have_no_microphone(start_demo, say, assemblyai):
    guest = start_demo()
    r = say(who=guest)
    assert MIC not in page(guest) and (r.status_code, r.get_json()["code"]) == (403, "NOT_IN_DEMO") and not assemblyai.heard


# --------------------------------------------------------------------------- an hour a month
JANUARY = datetime(2027, 1, 20, 17, tzinfo=timezone.utc)


@pytest.fixture
def clock(monkeypatch):
    """``clock(moment)``: from now on it is that moment. It begins on January 20, 2027."""
    def at(moment):
        monkeypatch.setattr(voice, "right_now", lambda: moment)
    at(JANUARY)
    return at


@pytest.fixture
def spoken(sql, client):
    """``spoken(3590)``: so many seconds are used up. ``spoken()``: how many are."""
    def seconds(new=None, month="2027-01-01"):
        if new is None:
            return sql.scalar("SELECT seconds FROM voice_usage WHERE user_id = %s", client.user_id)
        sql("INSERT INTO voice_usage (user_id, month, seconds) VALUES (%s, %s, %s) ON CONFLICT (user_id) DO UPDATE SET month = EXCLUDED.month, seconds = EXCLUDED.seconds",
            client.user_id, month, new)
    return seconds


def usage(who):
    found = who.get("/api/settings/usage").get_json()
    return found["voice_seconds_used"], found["voice_seconds_limit"], found["voice_renews"]


def test_the_most_a_student_can_cost():
    """An hour of speech is $0.62."""
    assert voice.PER_MONTH == 60 * 60


def test_what_was_said_adds_up(client, say, assemblyai, clock, spoken):
    assert usage(client) == (0, 3600, "February 1")
    assert say(SECOND * 3).get_json()["left"] == 3597
    assert say(SECOND[:voice.LEAST_BYTES]).get_json()["left"] == 3596                             # (a second that has begun counts)
    assert usage(client) == (4, 3600, "February 1") and spoken() == 4


def test_after_an_hour_there_is_no_more(client, make_client, say, assemblyai, clock, spoken):
    spoken(3597)
    assert say(SECOND * 3).get_json()["left"] == 0                                                 # exactly the last ones
    r = say(SECOND)
    assert (r.status_code, r.get_json()["code"], r.get_json()["retryable"], r.get_json()["left"]) == (429, "VOICE_USED_UP", False, 0)
    assert r.get_json()["error"] == "You’ve used your hour of speaking for this month. You get a new one on February 1. Until then, please type."
    assert len(assemblyai.heard) == 1 and spoken() == 3600
    assert say(SECOND, who=make_client()).status_code == 200                                       # (everybody has their own)


def test_a_recording_that_is_longer_than_what_is_left(client, say, assemblyai, clock, spoken):
    spoken(3560)
    r = say(SECOND * 41)
    assert (r.status_code, r.get_json()["left"]) == (429, 40) and "Your hour for this month has only 40 seconds left" in r.get_json()["error"]
    assert not assemblyai.heard and spoken() == 3560
    assert say(SECOND * 40).status_code == 200


def test_a_new_month_is_a_new_hour(client, say, assemblyai, clock, spoken):
    spoken(3600)
    clock(datetime(2027, 1, 31, 23, 59, tzinfo=timezone.utc))
    assert say().status_code == 429 and usage(client) == (3600, 3600, "February 1")
    clock(datetime(2027, 2, 1, 0, 0, tzinfo=timezone.utc))
    assert usage(client) == (0, 3600, "March 1")
    assert say().get_json()["left"] == 3597 and usage(client) == (3, 3600, "March 1")
    clock(datetime(2027, 12, 5, tzinfo=timezone.utc))
    assert usage(client) == (0, 3600, "January 1")


def test_the_month_is_the_students(make_client, clock):
    clock(datetime(2027, 2, 1, 3, tzinfo=timezone.utc))
    assert [usage(make_client(tz))[2] for tz in ("America/New_York", "Asia/Tokyo")] == ["February 1", "March 1"]


def test_moving_to_another_time_zone_brings_no_new_hour(client, say, assemblyai, clock, spoken, sql):
    """At the turn of the month it is January in one place and February in the other: whoever goes back and forth has only the one hour of February."""
    clock(datetime(2027, 1, 31, 15, tzinfo=timezone.utc))
    spoken(3600)
    sql("UPDATE users SET timezone = 'Asia/Tokyo' WHERE id = %s", client.user_id)
    assert say(SECOND * 100).status_code == 200
    sql("UPDATE users SET timezone = 'America/New_York' WHERE id = %s", client.user_id)
    assert usage(client) == (100, 3600, "March 1") and say(SECOND * 100).get_json()["left"] == 3400
    sql("UPDATE users SET timezone = 'Asia/Tokyo' WHERE id = %s", client.user_id)
    assert say(SECOND * 100).get_json()["left"] == 3300


def test_what_was_not_written_down_costs_nothing(client, say, assemblyai, clock, spoken):
    spoken(3590)
    assemblyai.answers = [assemblyai.problem(503, "Capacity Exceeded", "later"), "Second try."]
    assert say(SECOND * 10).status_code == 503 and spoken() == 3590
    assert say(SECOND * 10).get_json() == {"success": True, "text": "Second try.", "left": 0}


def test_two_tabs_share_the_last_seconds(client, say, assemblyai, clock, spoken, at_once):
    spoken(3595)
    assert sorted(at_once(*[lambda: say(SECOND * 5).status_code] * 4)) == [200, 429, 429, 429] and spoken() == 3600


def test_the_page_knows_how_much_is_left(client, assemblyai, clock, spoken, sql):
    assert 'data-left="3600"' in page(client)
    spoken(3580)
    html = page(client)
    assert 'data-left="20"' in html and "You get a new one on February 1." in html
    sql("DELETE FROM users WHERE id = %s", client.user_id)
    assert spoken() is None


def test_the_settings_show_it_only_where_there_is_a_microphone(client, assemblyai, start_demo, monkeypatch):
    def settings(who):
        return 'id="voiceMeter"' in who.raw.get("/settings").get_data(as_text=True)
    assert settings(client) and not settings(start_demo())
    monkeypatch.delenv("ASSEMBLYAI_API_KEY")
    assert not settings(client)
