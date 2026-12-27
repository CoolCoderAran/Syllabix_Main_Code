"""The mail engine (backend/email_service.py) with Resend stubbed in-process: signed tokens
(purpose-separated, expiring), the graceful fallback when Resend isn't configured (dev links
logged, never in production), the newsletter welcome + RFC 8058 one-click unsubscribe, delivery
off the request thread (proved with a held send, not timing), and the verify banner. Ported from
the never-run backend/mail_engine_smoke.py."""
import logging
import re
import threading
import uuid
from types import SimpleNamespace

import pytest
import resend
from flask import render_template_string, session
from werkzeug.security import generate_password_hash

import app as appmod
import calendar_engine
import db
import email_service
import password_reset

PW = "Str0ng-Passw0rd!"
BASE = "https://app.example.com"


@pytest.fixture(autouse=True)
def mail(monkeypatch, resend_fake, sql, caplog):
    caplog.set_level(logging.DEBUG, logger="syllabix.email")
    monkeypatch.setattr(email_service, "_warned_unconfigured", False)
    monkeypatch.setenv("EMAIL_SEND_SYNC", "1")
    monkeypatch.setenv("APP_BASE_URL", BASE)
    sql("DELETE FROM auth_throttle")
    yield resend_fake
    email_service.wait_for_pending(10)


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("RESEND_FROM_EMAIL", "Syllabix <hi@example.com>")


@pytest.fixture
def unconfigured(monkeypatch):
    for key in ("RESEND_API_KEY", "RESEND_FROM_EMAIL", "RESEND_FROM", "RENDER", "FLASK_ENV"):
        monkeypatch.delenv(key, raising=False)


def unique(local="user"):
    return f"{local}@{uuid.uuid4().hex[:8]}.edu"


def fresh(app):
    c = app.test_client()
    c.get("/signup")
    return c


def token(c):
    with c.session_transaction() as s:
        return s["csrf_token"]


def post(c, path, data=None, ajax=True, ip="9.9.9.9"):
    headers = {"X-CSRF-Token": token(c), "X-Forwarded-For": ip}
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    return c.post(path, data=data or {}, headers=headers)


def last_link(mail, path):
    m = re.search(r"https://app\.example\.com/" + path + r"/([\w\-\.]+)", mail.emails[-1]["html"])
    return m.group(1) if m else None


def log_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "syllabix.email"]


# --------------------------------------------------------------------------- tokens
def test_tokens_round_trip_and_are_purpose_separated(app):
    with app.app_context():
        v = email_service.make_verification_token("A@B.com")
        u = email_service.make_unsubscribe_token("A@B.com")
        assert email_service.read_verification_token(v) == ("ok", "a@b.com")
        assert email_service.read_unsubscribe_token(u) == ("ok", "a@b.com")
        forged = v[:-5] + ("B" if v[-5] == "A" else "A") + v[-4:]           # another signature every time ("xx" at the end isn't always)
        assert email_service.read_verification_token(forged)[0] == "invalid"
        assert email_service.read_unsubscribe_token("junk")[0] == "invalid"
        assert email_service.read_unsubscribe_token(v)[0] == "invalid" and email_service.read_verification_token(u)[0] == "invalid"


@pytest.mark.parametrize("content", [{}, {"email": ""}, {"email": 5}, "ada@example.com", ["ada@example.com"], None])
def test_a_link_we_signed_without_an_address_opens_nothing(app, content):
    with app.app_context():
        token = email_service._serializer(email_service.VERIFY_SALT).dumps(content)
        assert email_service.read_verification_token(token) == ("invalid", None)
    assert app.test_client().get(f"/verify-email/{token}").status_code == 400


def test_token_lifetimes(app, monkeypatch):
    assert email_service.VERIFY_MAX_AGE_SECONDS == 48 * 3600
    with app.app_context():
        v = email_service.make_verification_token("a@b.com")
        u = email_service.make_unsubscribe_token("a@b.com")
        monkeypatch.setattr(email_service, "VERIFY_MAX_AGE_SECONDS", -1)                # instead of sleeping
        assert email_service.read_verification_token(v)[0] == "expired"
        assert email_service.read_unsubscribe_token(u)[0] == "ok"                       # never expires


# --------------------------------------------------------------------------- not configured
def test_without_resend_signup_works_and_the_dev_link_is_logged(app, sql, unconfigured, mail, caplog):
    email = unique("dev")
    r = post(fresh(app), "/signup", {"email": email, "password": PW, "newsletter": "true"})
    assert r.status_code == 200 and r.get_json()["success"]
    assert mail.emails == [] and mail.contacts == []
    lines = log_lines(caplog)
    assert any("not configured" in x and "RESEND_API_KEY" in x for x in lines)
    dev = [x for x in lines if "DEV EMAIL" in x and "welcome-verify" in x]
    assert dev and "/verify-email/" in dev[0]
    link = re.search(r"/verify-email/([\w\-\.]+)", dev[0]).group(1)
    assert app.test_client().get(f"/verify-email/{link}").status_code == 200
    assert sql.scalar("SELECT email_verified FROM users WHERE email = %s", email) is True


def test_without_resend_a_reset_request_is_answered_and_its_link_is_not_logged(app, unconfigured, mail, caplog):
    email = unique("dev")
    post(fresh(app), "/signup", {"email": email, "password": PW})
    caplog.clear()
    r = post(fresh(app), "/forgot-password", {"email": email}, ip="1.1.1.9")
    assert r.status_code == 200 and r.get_json()["success"]
    assert mail.emails == [] and "/reset-password/" not in caplog.text


def test_a_missing_sender_is_named_and_nothing_is_sent(app, unconfigured, monkeypatch, mail, caplog):
    monkeypatch.setenv("RESEND_API_KEY", "re_x")
    email = unique("dev")
    post(fresh(app), "/signup", {"email": email, "password": PW})
    caplog.clear()
    monkeypatch.setattr(email_service, "_warned_unconfigured", False)
    post(fresh(app), "/forgot-password", {"email": email}, ip="1.1.1.2")
    assert any("missing RESEND_FROM_EMAIL" in x for x in log_lines(caplog)) and mail.emails == []


def test_in_production_the_reset_link_is_never_logged(app, unconfigured, monkeypatch, caplog):
    email = unique("prod")
    post(fresh(app), "/signup", {"email": email, "password": PW})
    monkeypatch.setenv("RENDER", "1")
    monkeypatch.setattr(email_service, "_warned_unconfigured", False)
    caplog.clear()
    post(fresh(app), "/forgot-password", {"email": email}, ip="2.2.2.2")
    lines = log_lines(caplog)
    assert not any("/reset-password/" in x for x in lines) and any("not configured" in x for x in lines)


# --------------------------------------------------------------------------- newsletter welcome + unsubscribe
def test_newsletter_welcome_and_one_click_unsubscribe(app, sql, configured, mail):
    c = fresh(app)
    email = unique("news")
    r = c.post("/subscribe", data={"email": email.upper(), "csrf_token": token(c)}, headers={"X-Forwarded-For": "8.8.8.1"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/#updates")
    assert len(mail.emails) == 1 and mail.emails[0]["to"] == [email] and "on the list" in mail.emails[0]["subject"]
    headers = mail.emails[0].get("headers", {})
    ulink = last_link(mail, "unsubscribe")
    assert ulink and ulink in headers.get("List-Unsubscribe", "")
    assert headers.get("List-Unsubscribe-Post") == "List-Unsubscribe=One-Click"
    assert f"/unsubscribe/{ulink}" in mail.emails[0]["html"] and f"/unsubscribe/{ulink}" in mail.emails[0]["text"]
    assert mail.contacts and mail.contacts[0]["email"] == email and mail.contacts[0]["unsubscribed"] is False
    mail.clear()
    c.post("/subscribe", data={"email": email, "csrf_token": token(c)}, headers={"X-Forwarded-For": "8.8.8.2"})
    assert mail.emails == []                                                             # no second welcome
    anon = app.test_client()
    r = anon.get(f"/unsubscribe/{ulink}")
    assert r.status_code == 200 and "Unsubscribe?" in r.get_data(as_text=True)          # GET changes nothing
    assert sql.one("SELECT 1 AS x FROM newsletter_subscribers WHERE email = %s", email)
    r = anon.post(f"/unsubscribe/{ulink}")                                               # one click, no CSRF token
    assert r.status_code == 200 and "You’re unsubscribed" in r.get_data(as_text=True)
    assert sql.one("SELECT 1 AS x FROM newsletter_subscribers WHERE email = %s", email) is None
    assert any(u["email"] == email and u["unsubscribed"] is True for u in mail.updates)
    mail.clear()
    c.post("/subscribe", data={"email": email, "csrf_token": token(c)}, headers={"X-Forwarded-For": "8.8.8.5"})
    assert len(mail.emails) == 1                                                         # re-subscribing: a fresh welcome


def test_signup_with_the_newsletter_box_sends_exactly_one_email(app, sql, configured, mail):
    email = unique("nina")
    post(fresh(app), "/signup", {"email": email, "password": PW, "newsletter": "true"}, ip="8.8.8.3")
    assert len(mail.emails) == 1 and "/unsubscribe/" in mail.emails[0]["html"] and "/verify-email/" in mail.emails[0]["html"]
    mail.clear()
    post(fresh(app), "/signup", {"email": unique("omar"), "password": PW}, ip="8.8.8.4")
    assert "/unsubscribe/" not in mail.emails[0]["html"]
    with app.app_context():
        ut = email_service.make_unsubscribe_token(email)
    anon = app.test_client()
    assert sql.scalar("SELECT newsletter_subscribed FROM users WHERE email = %s", email) is True
    anon.post(f"/unsubscribe/{ut}")
    assert sql.scalar("SELECT newsletter_subscribed FROM users WHERE email = %s", email) is False
    assert sql.one("SELECT 1 AS x FROM users WHERE email = %s", email)                  # the account itself stays
    assert anon.post(f"/unsubscribe/{ut}").status_code == 200                            # twice is harmless
    assert anon.get("/unsubscribe/nope").status_code == 400 and anon.post("/unsubscribe/nope").status_code == 400


# --------------------------------------------------------------------------- delivery off the request thread
def test_forgot_password_answers_before_a_slow_provider_delivers(app, configured, monkeypatch, mail):
    email = unique("slow")
    post(fresh(app), "/signup", {"email": email, "password": PW}, ip="4.0.0.1")
    mail.clear()
    monkeypatch.delenv("EMAIL_SEND_SYNC")
    gate = mail.hold()
    for i in range(3):
        assert post(fresh(app), "/forgot-password", {"email": email if i < 2 else unique("x")}, ip=f"4.1.0.{i}").status_code == 200
    assert mail.emails == []                                                             # nothing delivered yet
    gate.set()
    email_service.wait_for_pending(10)
    assert len(mail.emails) == 2                                                         # the two real accounts' links


def test_a_server_without_a_free_thread_loses_the_mail_not_the_sign_up(app, sql, configured, monkeypatch, mail, caplog):
    def no_thread(_self):
        raise RuntimeError("can't start new thread")
    email, reader = unique("busy"), unique("reader")
    with monkeypatch.context() as busy:
        busy.delenv("EMAIL_SEND_SYNC")
        busy.setattr(threading.Thread, "start", no_thread)
        c = fresh(app)
        assert post(c, "/signup", {"email": email, "password": PW, "newsletter": "true"}, ip="4.4.0.1").status_code == 200
        assert post(fresh(app), "/subscribe", {"email": reader}, ip="4.4.0.2").status_code == 302
    assert c.get("/dashboard").status_code == 200 and sql.one("SELECT 1 AS x FROM newsletter_subscribers WHERE email = %s", reader)
    assert mail.emails == mail.contacts == []
    for lost in ("welcome/verification email", "newsletter welcome email", "change of the Resend contacts"):
        assert any(lost in line for line in log_lines(caplog)), lost
    email_service.wait_for_pending(10)                                                   # nobody waits for a thread that never ran


def test_the_contact_list_may_know_less_than_we_do(app, configured, monkeypatch, mail, caplog):
    def unknown(*_args, **_kw):
        raise RuntimeError("Contact not found")
    monkeypatch.setattr(resend.Contacts, "update", staticmethod(unknown))
    monkeypatch.setattr(resend.Contacts, "remove", staticmethod(unknown))
    with app.app_context():
        assert email_service.sync_newsletter_contact("ada@example.com", subscribed=False)
        assert email_service.remove_newsletter_contact("ada@example.com")
    assert mail.contacts == [{"email": "ada@example.com", "unsubscribed": True}]          # an opt-out counts all the same
    lines = [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "syllabix.email"]
    assert lines == [("INFO", "No Resend contact to remove for a deleted account.")]


def test_a_provider_failure_inside_the_background_thread_is_logged_not_raised(app, configured, monkeypatch, mail, caplog):
    email = unique("fail")
    post(fresh(app), "/signup", {"email": email, "password": PW}, ip="4.3.0.0")
    monkeypatch.delenv("EMAIL_SEND_SYNC")
    mail.fail = True
    r = post(fresh(app), "/forgot-password", {"email": email}, ip="4.3.0.1")
    email_service.wait_for_pending(10)
    assert r.status_code == 200 and any("failed" in x.lower() for x in log_lines(caplog))


# --------------------------------------------------------------------------- the verify banner
def render_banner(app, user_id=None):
    with app.test_request_context("/"):
        if user_id is not None:
            session.update(user_id=user_id, sv=0, username="u", csrf_token="T")
        return render_template_string('{% include "partials/verify_banner.html" %}')


def test_the_verify_banner_is_self_contained_and_only_for_unverified_users(app, make_user, sql):
    uid = make_user(email_verified=False)
    b = render_banner(app, uid)
    address = sql.scalar("SELECT email FROM users WHERE id = %s", uid)
    assert 'id="spvb"' in b and 'data-endpoint="/resend-verification"' in b and "Send it again" in b
    assert f"We’ve sent a link to {address}." in b and "when you signed up" not in b
    assert "x-data" not in b and "Dismiss" in b                                          # no Alpine / Tailwind
    assert "sessionStorage" in b and 'method="POST" action="/resend-verification"' in b  # no-JS fallback
    assert "spvb" not in render_banner(app)                                              # signed out
    sql("UPDATE users SET email_verified = TRUE WHERE id = %s", uid)
    assert "spvb" not in render_banner(app, uid)


# --------------------------------------------------------------------------- another address
@pytest.fixture
def moved(make_client, configured, mail, sql):
    """A student with a password and an address that is certainly theirs -> their client. ``ask(address)`` is what the settings do,
    ``open(browser)`` opens the link that went there last, and ``to(address)`` is both, by the student who is logged in."""
    c = make_client(password_hash=generate_password_hash(PW), email=unique("old"), email_verified=True, verified_by_owner=True)
    c.old = sql.scalar("SELECT email FROM users WHERE id = %s", c.user_id)
    c.ask = lambda address: c.post("/api/settings", json={"changes": {"email": address}, "password": PW})
    c.path = lambda: next(re.search(r"https://app\.example\.com(/verify-email/[\w\-\.]+)", m["html"]).group(1) for m in reversed(mail.emails) if "/verify-email/" in m["html"])
    c.open = lambda browser=None: (browser or c.raw).get(c.path())
    c.account = lambda: sql.one("SELECT email, email_verified FROM users WHERE id = %s", c.user_id)
    c.waits = lambda: sql.scalar("SELECT new_email FROM users WHERE id = %s", c.user_id)
    c.mails = lambda: [(m["to"][0], m["subject"]) for m in mail.emails]
    c.link = lambda: next(re.search(r"https://app\.example\.com(/restore-address/[\w\-\.]+)", m["html"]).group(1) for m in mail.emails if m["to"][0] == c.old)

    def to(address):
        sql("DELETE FROM auth_throttle")
        assert c.ask(address).get_json()["confirmation_sent"] is True and "That’s your address now" in c.open().get_data(as_text=True)
        assert c.account() == {"email": address, "email_verified": True} and c.waits() is None
    c.to = to
    return c


def title(r):
    return re.search(r'<h1 class="auth-title">(.+?)</h1>', r.get_data(as_text=True)).group(1)


def test_a_new_address_waits_until_its_link_is_opened_and_then_the_old_one_is_told(moved, app, mail, sql):
    new = unique("new")
    answer = moved.ask(new).get_json()
    assert answer["confirmation_sent"] is True and (answer["settings"]["email"], answer["settings"]["new_email"]) == (moved.old, new)
    assert moved.account() == {"email": moved.old, "email_verified": True} and moved.mails() == [(new, "Confirm your new email address")]
    assert f"We’ve sent a link to {new}. Until you open it, {moved.old} stays your address." in moved.raw.get("/planner").get_data(as_text=True)
    post(fresh(app), "/forgot-password", {"email": new})                                         # nobody gets in with it yet
    assert len(mail.emails) == 1 and post(fresh(app), "/login", {"email": new, "password": PW}).status_code == 401
    with db.get_pool().connection() as conn:
        way_in = f"/reset-password/{password_reset.issue(conn, moved.old)}"
    assert app.test_client().get(way_in).status_code == 200
    page = moved.open()
    assert app.test_client().get(way_in).status_code == 400                                       # it went to an address that isn't theirs any more
    assert page.status_code == 200 and title(page) == "That’s your address now" and new in page.get_data(as_text=True)
    assert sql.one("SELECT email, email_verified, verified_by_owner, new_email FROM users WHERE id = %s", moved.user_id) == {
        "email": new, "email_verified": True, "verified_by_owner": True, "new_email": None}
    assert moved.mails()[1:] == [(moved.old, "Your Syllabix email address was changed")]
    assert "spvb" not in moved.raw.get("/planner").get_data(as_text=True)
    assert title(moved.open()) == "Email verified" and len(moved.mails()) == 2                    # opened once more: nothing else happens
    assert post(fresh(app), "/login", {"email": new, "password": PW}).status_code == 200
    assert post(fresh(app), "/login", {"email": moved.old, "password": PW}).status_code == 401


@pytest.mark.parametrize("confirmed, sends_mail", [(False, True), (True, False)], ids=["never-confirmed", "server-without-mail"])
def test_an_address_makes_way_at_once_if_it_was_never_confirmed_or_nothing_can_be(make_client, mail, monkeypatch, sql, request, confirmed, sends_mail):
    """The first may have been mistyped, and then a stranger reads what goes there. In the second case nobody could ever open a link."""
    request.getfixturevalue("configured" if sends_mail else "unconfigured")
    c, new = make_client(password_hash=generate_password_hash(PW), email_verified=confirmed), unique("new")
    r = c.post("/api/settings", json={"changes": {"email": new}, "password": PW}).get_json()
    assert (r["settings"]["email"], r["settings"]["new_email"], r["confirmation_sent"]) == (new, "", sends_mail)
    assert sql.one("SELECT email, email_verified, verified_by_owner FROM users WHERE id = %s", c.user_id) == {"email": new, "email_verified": False, "verified_by_owner": False}
    assert [m["to"][0] for m in mail.emails] == [new] * sends_mail
    if sends_mail:
        assert f"We’ve sent a link to {new}. Then you can get back in" in c.raw.get("/planner").get_data(as_text=True)


@pytest.mark.parametrize("who", ["nobody", "a guest of the demo", "somebody else"])
def test_whoever_only_reads_mail_there_changes_nothing(moved, app, login, make_user, start_demo, who):
    """The owner of an address that somebody has put on their account, mistyped or on purpose."""
    new = unique("new")
    moved.ask(new)
    browser = {"nobody": app.test_client, "a guest of the demo": lambda: start_demo().raw, "somebody else": lambda: login(make_user()).raw}[who]()
    page = moved.open(browser)
    assert (page.status_code, title(page)) == ((403, "This is for another account") if who == "somebody else" else (200, "One more step"))
    assert new in page.get_data(as_text=True) and moved.old not in page.get_data(as_text=True)     # nor do they learn whose account it is
    assert moved.account() == {"email": moved.old, "email_verified": True} and moved.waits() == new and len(moved.mails()) == 1


@pytest.mark.parametrize("by", ["password", "Google", "password, much later"])
def test_a_login_leads_back_to_the_link_that_asked_for_it(moved, app, sql, monkeypatch, by):
    new, phone = unique("new"), app.test_client()
    moved.ask(new)
    assert title(moved.open(phone)) == "One more step" and 'href="/login"' in moved.open(phone).get_data(as_text=True)
    if by == "Google":
        sql("UPDATE users SET google_sub = %s WHERE id = %s", f"google-{new}", moved.user_id)
        for name in "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET":
            monkeypatch.setenv(name, "x")
        phone.get("/auth/google")
        with phone.session_transaction() as s:
            state = s["google_signin"]["state"]
        monkeypatch.setattr(appmod, "_google_claims", lambda *_args: {"email": moved.old, "email_verified": True, "sub": f"google-{new}"})
        leads_to = phone.get(f"/auth/google/callback?code=c&state={state}").headers["Location"]
    else:
        assert f'value="{new}"' not in phone.get("/login").get_data(as_text=True)                  # that isn't what they log in with yet
        if "later" in by:
            with phone.session_transaction() as s:
                s["log_in_for"] = {**s["log_in_for"], "ts": s["log_in_for"]["ts"] - 15 * 60}
        leads_to = post(phone, "/login", {"email": moved.old, "password": PW}).get_json()["redirect"]
    assert leads_to == ("/dashboard" if "later" in by else moved.path())
    assert moved.account()["email"] == moved.old
    assert title(moved.open(phone)) == "That’s your address now" and moved.account()["email"] == new


def test_a_new_address_that_waits_can_be_replaced_and_taken_back(moved, sql):
    first, second = unique("first"), unique("second")
    moved.ask(first)
    link = moved.path()
    sql("DELETE FROM auth_throttle")
    moved.ask(second)
    assert moved.waits() == second and moved.raw.get(link).status_code == 400                     # only the last one counts
    r = moved.post("/api/settings", json={"changes": {"email": moved.old}})                       # “Keep the old one” needs no password
    assert r.status_code == 200 and r.get_json()["settings"]["new_email"] == "" and "confirmation_sent" not in r.get_json()
    page = moved.open()
    assert (page.status_code, title(page)) == (400, "This link isn’t valid") and moved.account() == {"email": moved.old, "email_verified": True}
    assert moved.post("/resend-verification").get_json()["verified"] is True and len(moved.mails()) == 2


@pytest.mark.parametrize("certain", [True, False], ids=["the owner's for sure", "nobody knows whose"])
@pytest.mark.parametrize("what", ["a new password", "a new password by mail"])
def test_whoever_changes_the_password_ends_what_somebody_else_has_asked_for(moved, app, sql, what, certain):
    """Somebody who knew the password has asked for an address of theirs. Now they are out, but they still have the link: the student must not
    move the account by opening that."""
    sql("UPDATE users SET verified_by_owner = %s WHERE id = %s", certain, moved.user_id)
    moved.ask(unique("thief"))
    new_password, student = "Br4nd-New-Passw0rd!", moved
    if what == "a new password":
        assert moved.post("/api/settings/password", json={"current_password": PW, "new_password": new_password, "confirm_password": new_password}).status_code == 200
    else:
        with db.get_pool().connection() as conn:
            link = password_reset.issue(conn, moved.old)
        assert post(fresh(app), f"/reset-password/{link}", {"password": new_password}).status_code == 200
        student = SimpleNamespace(raw=fresh(app))
        assert post(student.raw, "/login", {"email": moved.old, "password": new_password}).status_code == 200
    assert moved.waits() is None and moved.open(student.raw).status_code == 400 and moved.account()["email"] == moved.old


def test_a_link_that_was_just_being_opened_when_the_others_were_logged_out(moved, app, at_once, monkeypatch):
    """...by the student, who has found somebody else in the account."""
    moved.ask(unique("thief"))
    thief, real, begun = moved.other_device(), appmod.get_authenticated_user_id, []

    def and_then_the_student_comes():
        user_id = real()
        if not begun:
            begun.append(True)
            [r] = at_once(lambda: moved.post("/api/settings/sessions/revoke", json={}))
            assert r.status_code == 200
        return user_id
    monkeypatch.setattr(appmod, "get_authenticated_user_id", and_then_the_student_comes)
    r = moved.open(thief.raw)
    assert begun and r.status_code == 302 and r.headers["Location"].endswith("/login") and moved.account()["email"] == moved.old


def test_an_address_that_somebody_else_has_by_now(moved, make_user):
    new = unique("wanted")
    moved.ask(new)
    make_user(email=new)
    page = moved.open()
    assert (page.status_code, title(page)) == (409, "This address is taken")
    assert moved.account() == {"email": moved.old, "email_verified": True} and moved.waits() is None and len(moved.mails()) == 1
    assert "spvb" not in moved.raw.get("/planner").get_data(as_text=True)                          # there is nothing left to wait for


def test_a_link_that_is_opened_twice_at_the_same_moment_tells_the_old_address_once(moved, at_once, meet):
    new = unique("new")
    moved.ask(new)
    meet(appmod, "get_authenticated_user_id")
    pages = at_once(lambda: moved.open(moved.other_device().raw), lambda: moved.open(moved.other_device().raw))
    assert sorted(map(title, pages)) == ["Email verified", "That’s your address now"] and moved.account()["email"] == new
    assert moved.mails()[1:] == [(moved.old, "Your Syllabix email address was changed")]


def test_the_link_to_a_new_address_can_be_sent_again(moved, sql):
    new = unique("new")
    moved.ask(new)
    assert moved.post("/resend-verification").status_code == 429 and moved.ask(new).get_json()["confirmation_sent"] is False       # one a minute
    sql("DELETE FROM auth_throttle")
    assert moved.post("/resend-verification").status_code == 200 and moved.mails() == [(new, "Confirm your new email address")] * 2
    assert title(moved.open()) == "That’s your address now"


def test_the_newsletter_goes_to_the_new_address_when_that_counts(moved, sql):
    assert moved.post("/api/settings", json={"changes": {"newsletter_subscribed": True}}).status_code == 200
    new = unique("new")

    def gets_it():
        return [r["email"] for r in sql("SELECT email FROM newsletter_subscribers WHERE email = ANY(%s)", [moved.old, new])]
    moved.ask(new)
    assert gets_it() == [moved.old]
    moved.open()
    assert gets_it() == [new]


def test_an_address_that_only_waits_on_somebodys_account_is_still_its_owners(moved, app, mail, sql):
    """The attack: put your address on my account, wait until you use it with "Forgot password", and within the week take the account back with
    “This wasn’t me”, the link that my old address gets. So your address never gets there."""
    yours = unique("yours")
    moved.ask(yours)
    you = app.test_client()
    assert title(moved.open(you)) == "One more step"
    you.get("/login")
    post(you, "/forgot-password", {"email": yours})
    assert post(you, "/signup", {"email": yours, "password": "Y0ur-0wn-Passw0rd!"}).status_code == 200
    with you.session_transaction() as s:
        assert s["user_id"] != moved.user_id
    assert not any("/reset-password/" in m["html"] or "/restore-address/" in m["html"] for m in mail.emails)
    assert title(moved.open()) == "This address is taken" and moved.account()["email"] == moved.old


def test_a_mistyped_address_gets_no_way_into_the_account(make_client, configured, mail, sql):
    """It was never confirmed, so it may be a stranger's. The notice would have been their key."""
    c = make_client(password_hash=generate_password_hash(PW), email=unique("typo"), email_verified=False)
    right = unique("right")
    assert c.post("/api/settings", json={"changes": {"email": right}, "password": PW}).status_code == 200
    assert [m["to"][0] for m in mail.emails] == [right]


def test_this_was_not_me(moved, app, sql, mail):
    """The link in the notice: the old address is back, everybody is signed out, and a new password can be chosen at once."""
    moved.to(unique("thief"))
    moved.to(unique("thief"))                                                                   # and once more, to cover it up
    post(fresh(app), "/forgot-password", {"email": moved.account()["email"]})
    thiefs_link = last_link(mail, "reset-password")
    victim = app.test_client()
    page = victim.get(moved.link())
    assert page.status_code == 200 and "Put your address back?" in page.get_data(as_text=True) and moved.old in page.get_data(as_text=True)
    assert moved.account()["email"] != moved.old and moved.get("/api/settings").status_code == 200        # looking changes nothing
    r = victim.post(moved.link(), data={"csrf_token": token(victim)})
    assert r.status_code == 302 and r.headers["Location"].startswith("/reset-password/")
    assert moved.account() == {"email": moved.old, "email_verified": True} and moved.get("/api/settings").status_code == 401
    assert victim.get(f"/reset-password/{thiefs_link}").status_code == 400
    r = post(victim, r.headers["Location"], {"password": "Br4nd-New-Passw0rd!", "confirm_password": "Br4nd-New-Passw0rd!"})
    assert r.status_code == 200 and post(fresh(app), "/login", {"email": moved.old, "password": "Br4nd-New-Passw0rd!"}).status_code == 200


@pytest.mark.parametrize("thorough", [False, True], ids=["thief", "thorough-thief"])
def test_whoever_had_moved_in_is_out_as_soon_as_the_address_is_back(moved, app, sql, mail, monkeypatch, thorough):
    """The thief knew the password, or the address couldn't have been changed. Their login with Google and the calendars they had connected
    used to go on working. A thief who sets a new password by mail as well, as if they owned the account, must not be able to end this link."""
    for name in "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET":
        monkeypatch.setenv(name, "x")
    theirs, uid, password = unique("thief"), moved.user_id, PW

    def google(address=theirs):
        c = app.test_client()
        c.get("/auth/google")
        with c.session_transaction() as s:
            state = s["google_signin"]["state"]
        monkeypatch.setattr(appmod, "_google_claims", lambda *_args: {"email": address, "email_verified": True, "sub": f"google-{address}"})
        c.get(f"/auth/google/callback?code=c&state={state}")
        with c.session_transaction() as s:
            return s.get("user_id") == uid
    moved.to(theirs)
    if thorough:
        password = "The-Th1ef-was-here!"
        post(fresh(app), "/forgot-password", {"email": theirs})
        assert post(fresh(app), f"/reset-password/{last_link(mail, 'reset-password')}", {"password": password}).status_code == 200
    with app.app_context():
        calendar_engine.create_connection(db.get_db(), uid, "google", "primary", access_token="a", refresh_token="r", can_write=True)
        link = f"/calendar/feed/{calendar_engine.ensure_feed_token(db.get_db(), uid)}.ics"

    def ways_in():
        sql("DELETE FROM auth_throttle")
        email = moved.account()["email"]
        return {"Google": google(), "password": post(fresh(app), "/login", {"email": email, "password": password}).status_code == 200,
                "private link": app.test_client().get(link).status_code == 200,
                "calendar": sql.one("SELECT 1 AS x FROM calendar_connections WHERE user_id = %s AND refresh_token_enc IS NOT NULL", uid) is not None}
    assert all(ways_in().values())
    victim = app.test_client()
    assert "every connected calendar" in victim.get(moved.link()).get_data(as_text=True)
    r = victim.post(moved.link(), data={"csrf_token": token(victim)})
    assert r.status_code == 302 and moved.account()["email"] == moved.old
    assert not any(ways_in().values())                                                          # before there is a new password, too
    assert google(moved.old) and not any(ways_in().values())                                    # the student needn't even choose one
    assert post(victim, r.headers["Location"], {"password": "Br4nd-New-Passw0rd!"}).status_code == 200
    assert not any(ways_in().values())
    assert post(fresh(app), "/login", {"email": moved.old, "password": "Br4nd-New-Passw0rd!"}).status_code == 200


@pytest.fixture
def uncertain(moved, sql):
    """The same, but nobody knows whether whoever has confirmed the address was the student. ``undo(password)`` uses the link of the notice."""
    sql("UPDATE users SET verified_by_owner = FALSE WHERE id = %s", moved.user_id)

    def undo(password=None, browser=None, ip="9.9.9.9"):
        browser = browser or moved.app.test_client()
        browser.get(moved.link())
        fields = {"csrf_token": token(browser), **({} if password is None else {"password": password})}
        return browser.post(moved.link(), data=fields, headers={"X-Forwarded-For": ip})
    moved.undo = undo
    return moved


def test_a_stranger_at_a_mistyped_address_gets_no_way_into_the_account(uncertain, app, mail):
    """They had opened the link in the mail, so the address counted as confirmed. When the student corrected it, the notice with “This wasn’t me”
    was their key: to the account, with the student locked out."""
    right = unique("right")
    uncertain.to(right)
    [notice] = [m for m in mail.emails if m["to"] == [uncertain.old]]
    assert "uses another address now" in notice["text"] and "You need the password that you had until now" in notice["html"]
    assert right not in notice["text"] + notice["html"]                                         # nor do they learn the student's address
    page = app.test_client().get(uncertain.link()).get_data(as_text=True)
    assert 'name="password"' in page and "Your password from before" in page and right not in page
    r = uncertain.undo()
    assert r.status_code == 403 and "That’s not the password you had." in r.get_data(as_text=True) and 'name="password"' in r.get_data(as_text=True)
    answers = [uncertain.undo(f"Guess-Number-{i}!", ip=f"7.7.7.{i}") for i in range(8)]
    assert [r.status_code for r in answers] == [403] * 7 + [429] and int(answers[-1].headers["Retry-After"]) > 0
    assert uncertain.undo(PW).status_code == 429                                                # not even with the right one now
    assert uncertain.account() == {"email": right, "email_verified": True} and uncertain.get("/api/settings").status_code == 200


SECOND, THIRD = "The-Th1ef-was-here!", "The-Th1ef-was-again!"


@pytest.mark.parametrize("steps", [["address"], ["address", SECOND], [SECOND, "address"], [SECOND, THIRD, "address"], ["address", "by mail"]],
                         ids=["address", "then-the-password", "password-first", "password-twice", "then-a-new-one-by-mail"])
def test_whoever_owns_the_account_takes_it_back_with_the_password_from_before(uncertain, app, sql, steps):
    """Whatever the thief changes, and in which order: they don't get the mail, and a stranger who does doesn't know the password."""
    now, theirs = PW, unique("thief")
    for step in steps:
        if step == "address":
            sql("DELETE FROM auth_throttle")
            r = uncertain.post("/api/settings", json={"changes": {"email": theirs}, "password": now})
            assert r.get_json()["confirmation_sent"] is True and title(uncertain.open()) == "That’s your address now"
        elif step == "by mail":
            with db.get_pool().connection() as conn:
                link = password_reset.issue(conn, theirs)
            assert post(fresh(app), f"/reset-password/{link}", {"password": SECOND}).status_code == 200
        else:
            assert uncertain.post("/api/settings/password", json={"current_password": now, "new_password": step, "confirm_password": step}).status_code == 200
            now = step
    victim = app.test_client()
    r = uncertain.undo(PW, victim)
    assert r.status_code == 302 and uncertain.account() == {"email": uncertain.old, "email_verified": True}
    assert sql("SELECT 1 FROM former_passwords WHERE user_id = %s", uncertain.user_id) == []       # it has done what it was kept for
    assert post(victim, r.headers["Location"], {"password": "Br4nd-New-Passw0rd!"}).status_code == 200
    assert uncertain.get("/api/settings").status_code == 401
    assert [post(fresh(app), "/login", {"email": uncertain.old, "password": p}).status_code for p in ("Br4nd-New-Passw0rd!", PW, SECOND, THIRD)] == [200, 401, 401, 401]


def test_the_password_from_before_is_the_one_of_a_week_ago_at_most(uncertain, sql):
    """Somebody who changes the password now and then: what they had a month ago opens nothing. The one they have now does."""
    def change(old, new):
        assert uncertain.post("/api/settings/password", json={"current_password": old, "new_password": new, "confirm_password": new}).status_code == 200
    change(PW, SECOND)
    sql("UPDATE former_passwords SET created_at = created_at - interval '8 days' WHERE user_id = %s", uncertain.user_id)
    change(SECOND, THIRD)
    assert uncertain.post("/api/settings", json={"changes": {"email": unique("new")}, "password": THIRD}).status_code == 200
    uncertain.open()
    assert [uncertain.undo(p).status_code for p in (PW, "", SECOND)] == [403, 403, 302]


def test_the_password_that_the_account_has_now_is_right_as_well(uncertain):
    """The student has moved the account, chosen a new password and wants the old address back after all."""
    uncertain.to(unique("new"))
    assert uncertain.post("/api/settings/password", json={"current_password": PW, "new_password": SECOND, "confirm_password": SECOND}).status_code == 200
    assert uncertain.undo(SECOND).status_code == 302 and uncertain.account()["email"] == uncertain.old


def test_a_link_that_asks_for_the_password_of_an_account_that_is_gone(uncertain, sql):
    uncertain.to(unique("new"))
    link = uncertain.link()
    sql("DELETE FROM users WHERE id = %s", uncertain.user_id)
    uncertain.link = lambda: link
    r = uncertain.undo(PW)
    assert r.status_code == 400 and "This link isn’t valid" in r.get_data(as_text=True)
    assert sql("SELECT 1 FROM former_passwords WHERE user_id = %s", uncertain.user_id) == []


def test_nothing_is_kept_where_the_link_is_enough(moved, sql):
    moved.to(unique("new"))
    assert moved.post("/api/settings/password", json={"current_password": PW, "new_password": SECOND, "confirm_password": SECOND}).status_code == 200
    assert sql("SELECT 1 FROM former_passwords WHERE user_id = %s", moved.user_id) == []
    page = moved.app.test_client().get(moved.link()).get_data(as_text=True)
    assert "Yes, put it back" in page and 'name="password"' not in page


def test_that_link_ends_after_a_week_and_opens_nothing_else(moved, app, sql, make_user, monkeypatch):
    moved.to(unique("new"))
    victim, link, new = app.test_client(), moved.link(), moved.account()["email"]
    with app.app_context():
        verify = email_service.make_verification_token(moved.old)
    for bad in ("garbage", link.rpartition("/")[2] + "x", verify):
        r = victim.get(f"/restore-address/{bad}")
        assert r.status_code == 400 and "This link isn’t valid" in r.get_data(as_text=True)
    assert victim.get(f"/verify-email/{link.rpartition('/')[2]}").status_code == 400                      # nor the other way round
    make_user(email=moved.old)                                                                  # somebody else has it now
    victim.get("/login")
    assert victim.post(link, data={"csrf_token": token(victim)}).status_code == 400 and moved.account()["email"] == new
    monkeypatch.setattr(email_service, "RESTORE_DAYS", -1)
    r = victim.get(link)
    assert r.status_code == 410 and "This link has expired" in r.get_data(as_text=True)


def test_the_link_never_reaches_a_log(moved, caplog):
    moved.to(unique("new"))
    record = logging.LogRecord("werkzeug", logging.INFO, "", 0, 'GET %s HTTP/1.1', (moved.link(),), None)
    assert password_reset.hide_links(record) and record.getMessage() == "GET /restore-address/... HTTP/1.1"
    assert not any("/restore-address/" in line for line in log_lines(caplog))


@pytest.mark.parametrize("path, needle", [
    ("/about", "Your planner plans for a week that never happens."), ("/forgot-password", "Reset your password"),
    ("/login", "Forgot password?"), ("/reset-password/garbage", "This link isn’t valid"),
    ("/unsubscribe/garbage", "This link isn’t valid"), ("/restore-address/garbage", "This link isn’t valid")])
def test_mail_related_pages_render(anon, path, needle):
    r = anon.get(path)
    assert r.status_code in (200, 400) and needle in r.get_data(as_text=True)


def test_the_about_page_contract(anon, app):
    b = anon.get("/about").get_data(as_text=True)
    assert all(f'href="/#{x}"' in b for x in ("demo", "engine", "how"))
    assert all(x in b for x in ("Zero-Friction Capture", "Context-Aware Pacing", "Deterministic Control"))
    assert 'href="/#demo"' in b and 'href="/signup"' in b
    assert 'x-data="newsletter"' in b and 'action="/subscribe"' in b and 'name="csrf_token"' in b
    assert all(f'href="/{x}"' in b for x in ("login", "signup", "about", "privacy", "terms"))
    assert "resend_verification" in app.view_functions and "verify_email" in app.view_functions


def test_a_mail_that_cannot_be_written_keeps_nobody_from_changing_the_address(moved, monkeypatch, caplog, sql):
    def broken(*_args, **_kw):
        raise RuntimeError("a template with a mistake in it")
    new = unique("new")
    with monkeypatch.context() as trouble:
        trouble.setattr(email_service, "_render", broken)
        r = moved.ask(new)
        assert r.status_code == 200 and r.get_json()["confirmation_sent"] is False and moved.waits() == new and moved.mails() == []
    sql("DELETE FROM auth_throttle")
    assert moved.post("/resend-verification").status_code == 200                                 # it still waits, and there is a button for that
    monkeypatch.setattr(email_service, "_render", broken)
    assert title(moved.open()) == "That’s your address now" and moved.account() == {"email": new, "email_verified": True}
    assert [to for to, _subject in moved.mails()] == [new]
    for what in "Could not prepare the notice about a new address.", "Could not prepare verification email.":
        assert what in log_lines(caplog)
