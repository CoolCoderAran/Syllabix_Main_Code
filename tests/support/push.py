"""A push service of our own, and the browsers behind it: what Google, Apple, Mozilla and Microsoft do with a notification, as far as this
server can tell. It is strict where they are (Apple most of all), and a ``Browser`` reads its messages with code of its own, the way
RFC 8291 describes it for the receiver, so an error in backend/web_push.py can't be made twice."""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple
from urllib.parse import parse_qsl, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def to_text(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def to_bytes(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _derive(salt, secret, info, length):
    key = hmac.new(salt, secret, hashlib.sha256).digest()
    return hmac.new(key, info + b"\x01", hashlib.sha256).digest()[:length]


def _point(key):
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def declarative(message):
    """Can a browser show it and open its address by itself (https://w3c.github.io/push-api/#declarative-push-message)?"""
    told = message.get("notification")
    return (message.get("web_push") == 8030 and message.get("mutable") is True and isinstance(told, dict) and bool(told.get("title"))
            and all(isinstance(told.get(name), kind) for name, kind in (("title", str), ("body", str), ("tag", str), ("silent", bool), ("navigate", str)))
            and re.fullmatch(r"(https?://[\w.:-]+)?/[^\s]*", told["navigate"]) is not None)


class Received(NamedTuple):
    browser: str
    headers: dict
    message: dict           # as the service worker gets it


class Browser:
    """One browser with a subscription at this service."""

    def __init__(self, service, name):
        self.service, self.name, self._key, self._auth = service, name, ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        self.endpoint = f"{service.url}/push/{name}"
        self.subscription = {"endpoint": self.endpoint, "keys": {"p256dh": to_text(_point(self._key.public_key())), "auth": to_text(self._auth)}}

    def read(self, body):
        salt, size, length = body[:16], int.from_bytes(body[16:20], "big"), body[20]
        sender, sealed = body[21:21 + length], body[21 + length:]
        assert 0 < len(sealed) <= size, "one record"
        shared = self._key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
        secret = _derive(self._auth, shared, b"WebPush: info\x00" + _point(self._key.public_key()) + sender, 32)
        opened = AESGCM(_derive(salt, secret, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(
            _derive(salt, secret, b"Content-Encoding: nonce\x00", 12), sealed, None).rstrip(b"\x00")
        assert opened[-1:] == b"\x02", "the last record ends with a 2"
        return opened[:-1].decode()

    @property
    def messages(self):
        """What there is to show, with what our service worker knows besides."""
        return [{**received.message["notification"], **received.message["notification"]["data"]} for received in self.service.received if received.browser == self.name]


class PushService:
    """``service.browser()`` -> a new Browser. What arrives is in ``received``. ``answer(browser, 503, {"Retry-After": "40"})`` is what it
    says to the next message for that browser, instead of taking it.

    A real browser that is tested against it (tests/e2e) can't get messages from here: its script asks for them and hands them over.
    GET /browser gives it a subscription, /messages/<name> what has come for that one, and anything else runs one of the ``commands`` of the
    test: /tick?at=18:00 is ``commands["tick"]("18:00")``."""

    def __init__(self, application_server_key=None):
        self.received, self.refused, self.commands, self._answers, self._browsers, self._names = [], [], {}, {}, {}, iter(range(10**6))
        self.key = application_server_key
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                status, headers = service._take(self.path, dict(self.headers.items()), self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(status)
                for name, value in {"Content-Length": "0", **headers}.items():
                    self.send_header(name, value)
                self.end_headers()

            def do_GET(self):
                address = urlsplit(self.path)
                what, _, which = address.path.strip("/").partition("/")
                if what == "browser":
                    browser = service.browser()
                    found = {"name": browser.name, **browser.subscription}
                elif what == "messages":
                    found = [received.message for received in service.received if received.browser == which]
                else:
                    found = service.commands[what](*(value for _, value in parse_qsl(address.query)))
                body = json.dumps(found).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def browser(self):
        browser = Browser(self, f"browser-{next(self._names)}")
        self._browsers[browser.name] = browser
        return browser

    def answer(self, browser, status, headers=None, times=1):
        self._answers.setdefault(browser.name, []).extend([(status, headers or {})] * times)

    def _take(self, path, headers, body):
        name = path.removeprefix("/push/")
        browser = self._browsers.get(name)
        if browser is None:
            return 410, {}
        if self._answers.get(name):
            return self._answers[name].pop(0)
        wrong = self._wrong(headers, body)
        if wrong:
            self.refused.append(wrong)
            return wrong[0], {}
        message = json.loads(browser.read(body))
        self.received.append(Received(name, headers, message))
        if not declarative(message):
            self.refused.append((201, "NotDeclarative"))        # (no push service can see that, but a Safari without our service worker would show nothing)
        return 201, {}

    def _wrong(self, headers, body):
        """(status, why) if Apple's service would refuse this request, else None."""
        if not re.fullmatch(r"[1-9]\d*", headers.get("TTL", "")):
            return 400, "BadTtl"
        if headers.get("Urgency") not in ("very-low", "low", "normal", "high"):
            return 400, "BadUrgency"
        if not re.fullmatch(r"[\w-]{1,32}", headers.get("Topic", "x")):
            return 400, "BadWebPushTopic"
        if headers.get("Content-Encoding") != "aes128gcm":
            return 400, "BadWebPushRequest"
        if len(body) > 4096:
            return 413, "PayloadTooLarge"
        found = re.fullmatch(r"vapid t=([\w-]+\.[\w-]+)\.([\w-]+), k=([\w-]+)", headers.get("Authorization", ""))
        if not found:
            return 403, "BadAuthorizationHeader"
        signed, signature, key = found.groups()
        claims, raw = json.loads(to_bytes(signed.split(".")[1])), to_bytes(signature)
        if self.key and key != self.key:
            return 403, "VapidPkHashMismatch"
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), to_bytes(key)).verify(
            utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), signed.encode(), ec.ECDSA(hashes.SHA256()))
        if claims["aud"] != self.url or not time.time() < claims["exp"] <= time.time() + 24 * 3600 or not claims["sub"].startswith(("https://", "mailto:")):
            return 403, "BadJwtToken"
        return None
