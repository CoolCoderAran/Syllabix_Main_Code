"""Messages to browsers (backend/web_push.py): the encryption with the example of the RFC, whom this server sends anything to, and what it
makes of the answers. That a browser can read them, and a strict push service takes them, is in tests/integration/test_reminders_sent.py."""
import json
import re
import time

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ec

import web_push
from support.push import to_bytes, to_text

GOOGLE = "https://fcm.googleapis.com/fcm/send/abc:DEF-1_2"
KEY, SECRET = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg"       # of the RFC


class Http:
    """In place of requests.Session: gives this answer and remembers what was asked."""

    def __init__(self, status=201, headers=None, error=None):
        self.status, self.headers, self.error, self.asked = status, headers or {}, error, []

    def post(self, url, **request):
        self.asked.append((url, request))
        if self.error:
            raise self.error
        reply = requests.Response()
        reply.status_code, reply.headers = self.status, requests.structures.CaseInsensitiveDict(self.headers)
        return reply


def send(http, **more):
    return web_push.send(http, GOOGLE, KEY, SECRET, b"{}", **{"seconds": 60, "urgent": True, **more})


def test_the_example_of_the_rfc():
    """RFC 8291, section 5: the same keys and salt give the same bytes."""
    server = ec.derive_private_key(int.from_bytes(to_bytes("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    sealed = web_push.encrypt(b"When I grow up, I want to be a watermelon", KEY, SECRET, salt=to_bytes("DGv6ra1nlYgDCS1FRnbzlw"), own_key=server)
    assert to_text(sealed) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                               "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_the_same_message_never_looks_the_same_twice():
    one, two = (web_push.encrypt(b"{}", KEY, SECRET) for _ in range(2))
    assert one[:16] != two[:16] and one[21:86] != two[21:86] and one[86:] != two[86:]


def test_the_longest_message_is_as_long_as_every_service_takes():
    assert len(web_push.encrypt(b"x" * 3993, KEY, SECRET)) == 4096


@pytest.mark.parametrize("address", [
    GOOGLE, "https://web.push.apple.com/QHFj_x", "https://api.push.apple.com/3/device/1", "https://updates.push.services.mozilla.com/wpush/v2/gAAA",
    "https://wns2-by3p.notify.windows.com/w/?token=BQYAAAC%2bT%3d", "https://android.googleapis.com/gcm/send/x",
])
def test_the_push_services_of_the_browsers(address):
    assert web_push.is_push_service(address)


@pytest.mark.parametrize("address", [
    "", "fcm.googleapis.com/x", "http://fcm.googleapis.com/x", "https://fcm.googleapis.com", "https://fcm.googleapis.com/", "https://fcm.googleapis.com:8443/x",
    "https://fcm.googleapis.com@evil.example/x", "https://fcm.googleapis.com.evil.example/x", "https://evilpush.apple.com/x", "https://push.apple.com/x",
    "https://evil.example\\.push.apple.com/x", "https://evil.example/.push.apple.com/x", "https://evil.example#.push.apple.com/x", "https://.push.apple.com/x",
    "https://web.push.apple.com\n.evil.example/x", "https://web.push.apple.com/x y", "https://web.push.apple.com/\\x", "https://WEB.push.apple.com/x", "https://127.0.0.1/x",
    "https://169.254.169.254/latest", "https://web.push.apple.com/" + "x" * 1901, "file:///etc/passwd", "https://wéb.push.apple.com/x",
])
def test_nobody_else(address):
    """Whoever could make up an address could have this server knock at any door for them, also behind its own firewall."""
    assert not web_push.is_push_service(address)


def test_the_operator_can_add_one(monkeypatch):
    monkeypatch.setenv("PUSH_SERVICES", "https://push.example.org/, http://127.0.0.1:9999")
    assert web_push.is_push_service("https://push.example.org/abc") and web_push.is_push_service("http://127.0.0.1:9999/x")
    assert not web_push.is_push_service("https://push.example.org.evil.example/abc") and not web_push.is_push_service("http://127.0.0.1:99990/x")


@pytest.mark.parametrize("key, secret, fine", [
    (KEY, SECRET, True), (KEY + "=", SECRET + "==", True), ("", "", False), (KEY[:-4], SECRET, False), (KEY, SECRET[:-3], False), (KEY, SECRET * 2, False),
    ("B" + "A" * 86, SECRET, False), ("not base64!", SECRET, False), (KEY, "é" * 22, False),
])
def test_keys_that_can_be_used(key, secret, fine):
    assert web_push.are_keys(key, secret) == fine


def test_the_key_of_this_server_stays_the_same_as_long_as_its_secret(monkeypatch):
    first = web_push.public_key()
    assert len(to_bytes(first)) == 65 and web_push.public_key() == first
    monkeypatch.setenv("SECRET_KEY", "another one")
    assert web_push.public_key() != first


def test_the_signature_is_used_again_for_hours(monkeypatch):
    """Apple refuses servers that make a new one more than once an hour."""
    http, now = Http(), [web_push.SIGNATURE_HOURS * 3600 * 80000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    signatures = []
    for hours in (0, 1, web_push.SIGNATURE_HOURS - 0.01, web_push.SIGNATURE_HOURS):
        now[0] = web_push.SIGNATURE_HOURS * 3600 * 80000 + hours * 3600
        send(http)
        signatures.append(http.asked[-1][1]["headers"]["Authorization"])
        claims = json.loads(to_bytes(re.match(r"vapid t=[\w-]+\.([\w-]+)\.", signatures[-1])[1]))
        assert claims["aud"] == "https://fcm.googleapis.com" and 3600 < claims["exp"] - now[0] < 24 * 3600
    assert len(set(signatures[:3])) == 1 and signatures[3] != signatures[0]


@pytest.mark.parametrize("site, sender, contact", [
    ("https://planner.example.org", "", "https://planner.example.org"), ("", "Syllabix <hello@example.org>", "mailto:hello@example.org"),
    ("http://localhost:5000", "", "mailto:webmaster@localhost"),
])
def test_a_push_service_can_ask_somebody(monkeypatch, site, sender, contact):
    monkeypatch.setenv("APP_BASE_URL", site)
    monkeypatch.setenv("EMAIL_FROM", sender)
    http = Http()
    send(http)
    assert json.loads(to_bytes(http.asked[0][1]["headers"]["Authorization"].split(".")[1]))["sub"] == contact


def test_what_goes_with_a_message():
    http = Http()
    send(http, seconds=90, urgent=True)
    send(http, seconds=0, urgent=False, topic="timer")
    [(url, first), (_url, second)] = http.asked
    assert url == GOOGLE and first["allow_redirects"] is False and first["timeout"] == web_push.TIMEOUT
    assert (first["headers"]["TTL"], first["headers"]["Urgency"], first["headers"].get("Topic")) == ("90", "high", None)
    assert (second["headers"]["TTL"], second["headers"]["Urgency"], second["headers"]["Topic"]) == ("1", "normal", "timer")          # (Apple takes no 0)
    assert first["headers"]["Content-Encoding"] == "aes128gcm" and GOOGLE.rsplit("/")[-1] not in str(first["headers"])


@pytest.mark.parametrize("status, headers, answer", [
    (201, {}, ("sent", 0)), (200, {}, ("sent", 0)), (202, {}, ("sent", 0)), (404, {}, ("gone", 0)), (410, {}, ("gone", 0)),
    (400, {}, ("refused", 0)), (401, {}, ("refused", 0)), (403, {}, ("refused", 0)), (413, {}, ("refused", 0)), (302, {"Location": "http://127.0.0.1/"}, ("refused", 0)),
    (429, {"Retry-After": "120"}, ("later", 120)), (429, {}, ("later", 0)), (503, {"Retry-After": "Sun, 27 Dec 2026 01:00:00 GMT"}, ("later", 0)),
    (500, {"Retry-After": "-5"}, ("later", 0)), (502, {"Retry-After": "99999999"}, ("later", 86400)),
])
def test_what_an_answer_means(status, headers, answer):
    assert send(Http(status, headers)) == answer


@pytest.mark.parametrize("error", [requests.ConnectionError("no route"), requests.Timeout("too slow"), requests.exceptions.SSLError("not them")])
def test_a_service_that_cannot_be_reached(error):
    assert send(Http(error=error)) is web_push.UNREACHABLE
