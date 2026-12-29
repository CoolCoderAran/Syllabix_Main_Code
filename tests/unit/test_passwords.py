"""Hashing a password takes 32 MB on purpose. A class that logs in at the same moment must not need that for everybody at once."""
import re
import threading
from pathlib import Path

import pytest

import passwords


@pytest.mark.parametrize("name, args", [("generate_password_hash", ("secret",)), ("check_password_hash", ("a hash", "secret"))])
def test_two_at_a_time(monkeypatch, name, args):
    both_in, go_on, said = threading.Barrier(3, timeout=20), threading.Event(), []

    def slow(*given):
        both_in.wait()
        go_on.wait(20)
        return given
    monkeypatch.setattr(passwords.security, name, slow)
    threads = [threading.Thread(target=lambda: said.append(getattr(passwords, name)(*args))) for _ in range(2)]
    for thread in threads:
        thread.start()
    both_in.wait()
    third = passwords._places.acquire(blocking=False)
    go_on.set()
    for thread in threads:
        thread.join()
    assert third is False and said == [args] * 2
    assert passwords._places.acquire(blocking=False) and passwords._places.release() is None


def test_nothing_else_hashes_passwords():
    files = Path(passwords.__file__).parent.glob("*.py")
    assert [path.name for path in files if re.search(r"werkzeug(\.| import )security", path.read_text(encoding="utf-8"))] == ["passwords.py"]


def test_a_password_is_known_again():
    known = passwords.generate_password_hash("secret")
    assert passwords.check_password_hash(known, "secret") and not passwords.check_password_hash(known, "Secret")
