"""Web push: a message from this server to a browser that is closed, by way of the push service of its maker (RFC 8030).

A message is encrypted for that one browser (RFC 8291). Google, Apple, Mozilla and Microsoft pass it on and can't read it. The
signature that goes with it (VAPID, RFC 8292) shows them that it comes from the server the student has allowed to send. Its key is
made out of SECRET_KEY, so there is nothing to set up. After a change of SECRET_KEY the push services refuse what is sent to browsers
from before; each of them gets the new key when Syllabix is opened there the next time (static/notify.js).
"""
from __future__ import annotations

import base64
import json
import os
import re
import struct
import time
from email.utils import parseaddr
from functools import lru_cache
from typing import NamedTuple

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import config

# Where the browsers of this world get their messages from. A browser says itself where, and this server sends nothing to any other
# address: otherwise a student could make it knock on doors for them.
SERVICES = (
    "fcm.googleapis.com", "android.googleapis.com", "jmt17.google.com",         # Chrome, Edge on phones, Opera, Samsung Internet, Brave
    ".push.services.mozilla.com",                                               # Firefox
    ".push.apple.com",                                                          # Safari, and every app on an iPhone's or iPad's home screen
    ".notify.windows.com",                                                      # Edge on computers
)
ADDRESS = re.compile(r"https://([a-z0-9-]+(?:\.[a-z0-9-]+)+)/[!-\[\]-~]{1,1900}")       # nothing in it that two programs could read in two ways
TIMEOUT = (5, 10)           # seconds, to connect and to answer
SIGNATURE_HOURS = 6         # a new one so often. Apple wants no more than one an hour, and none that is good for more than a day

_CURVE = ec.SECP256R1()
_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


class Answer(NamedTuple):
    """What became of a message: ``"sent"``, ``"gone"`` (that browser doesn't want any more), ``"refused"`` (and will be again), or
    ``"later"``, if the service asks for it after so many seconds or can't be reached."""
    outcome: str
    wait: int = 0


SENT, GONE, REFUSED, UNREACHABLE = Answer("sent"), Answer("gone"), Answer("refused"), Answer("later")


def _base64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _bytes(text: str) -> bytes:
    """Raises ValueError for what isn't base64."""
    return base64.b64decode(text.rstrip("=") + "=" * (-len(text.rstrip("=")) % 4), altchars=b"-_", validate=True)


def _hkdf(length: int, secret: bytes, salt: bytes | None, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


# ---------------------------------------------------------------------------
# Who we are (RFC 8292)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _our_key(secret: str):
    """(private key, public key as browsers want it)"""
    number = int.from_bytes(_hkdf(48, secret.encode(), None, b"syllabix/web-push/v1"), "big") % (_ORDER - 1) + 1
    key = ec.derive_private_key(number, _CURVE)
    return key, _base64(_point(key.public_key()))


def _point(key) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key() -> str:
    """What a browser subscribes with (``applicationServerKey``)."""
    return _our_key(config.secret_key())[1]


def _contact() -> str:
    """Whom the push services can ask if something is wrong with our messages. Apple takes none without it."""
    site = config.base_url()
    return site if site.startswith("https://") else f"mailto:{parseaddr(config.mail_sender())[1] or 'webmaster@localhost'}"


@lru_cache(maxsize=64)
def _signature(service: str, contact: str, secret: str, period: int) -> str:
    key, public = _our_key(secret)
    parts = {"typ": "JWT", "alg": "ES256"}, {"aud": service, "exp": (period + 2) * SIGNATURE_HOURS * 3600, "sub": contact}
    signed = ".".join(_base64(json.dumps(part, separators=(",", ":")).encode()) for part in parts)
    r, s = utils.decode_dss_signature(key.sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={signed}.{_base64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public}"


# ---------------------------------------------------------------------------
# The message (RFC 8291, in the format of RFC 8188)
# ---------------------------------------------------------------------------

def encrypt(message: bytes, p256dh: str, auth: str, *, salt: bytes | None = None, own_key=None) -> bytes:
    """``message`` so that only the browser with these keys can read it. (``salt`` and ``own_key`` are for the example of the RFC.)"""
    browser, secret = _bytes(p256dh), _bytes(auth)
    own_key, salt = own_key or ec.generate_private_key(_CURVE), salt or os.urandom(16)
    own_point = _point(own_key.public_key())
    shared = own_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, browser))
    shared = _hkdf(32, shared, secret, b"WebPush: info\0" + browser + own_point)
    key, nonce = _hkdf(16, shared, salt, b"Content-Encoding: aes128gcm\0"), _hkdf(12, shared, salt, b"Content-Encoding: nonce\0")
    return salt + struct.pack("!IB", 4096, len(own_point)) + own_point + AESGCM(key).encrypt(nonce, message + b"\x02", None)


# ---------------------------------------------------------------------------
# A browser's address
# ---------------------------------------------------------------------------

def origin(endpoint: str) -> str:
    """``https://fcm.googleapis.com`` of an address there."""
    return "/".join(endpoint.split("/")[:3])


def is_push_service(endpoint: str) -> bool:
    if origin(endpoint) in config.push_services():
        return True
    parts = ADDRESS.fullmatch(endpoint)
    return parts is not None and any(parts[1] == service or service.startswith(".") and parts[1].endswith(service) for service in SERVICES)


def are_keys(p256dh: str, auth: str) -> bool:
    """Could something be encrypted with them?"""
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, _bytes(p256dh))
        return len(_bytes(p256dh)) == 65 and len(_bytes(auth)) == 16
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def _seconds(text: str | None) -> int:
    """``Retry-After``. It may be a date, too: then the usual wait has to do."""
    return min(int(text), 24 * 3600) if (text or "").strip().isdecimal() else 0


def send(http, endpoint: str, p256dh: str, auth: str, message: bytes, *, seconds: int, urgent: bool, topic: str = "") -> Answer:
    """Hand one message over. If the device is switched off, the service keeps it for so many ``seconds``. ``urgent`` ones wake a phone
    that is saving power. A newer message with the same ``topic`` takes the place of one that is still waiting."""
    headers = {"Authorization": _signature(origin(endpoint), _contact(), config.secret_key(), int(time.time() // (SIGNATURE_HOURS * 3600))),
               "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
               "TTL": str(max(1, seconds)), "Urgency": "high" if urgent else "normal", **({"Topic": topic} if topic else {})}
    try:
        reply = http.post(endpoint, data=encrypt(message, p256dh, auth), headers=headers, timeout=TIMEOUT, allow_redirects=False)
    except requests.RequestException:
        return UNREACHABLE
    if reply.ok and reply.status_code < 300:
        return SENT
    if reply.status_code in (404, 410):
        return GONE
    if reply.status_code == 429 or reply.status_code >= 500:
        return Answer("later", _seconds(reply.headers.get("Retry-After")))
    return REFUSED
