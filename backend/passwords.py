"""Hashing passwords, two at a time.

Each one takes 32 MB on purpose (scrypt), and keeps a processor busy. A class that logged in at the same moment needed 400 MB, on a server that
has 512, and side by side it took no less time.
"""
import threading

from werkzeug import security

_places = threading.BoundedSemaphore(2)


def generate_password_hash(password):
    with _places:
        return security.generate_password_hash(password)


def check_password_hash(known, password):
    with _places:
        return security.check_password_hash(known, password)
