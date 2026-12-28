"""A Microsoft To Do of our own: the login and the part of Microsoft Graph that todo_import.py asks, with the habits of the real one.

    todo = FakeToDo()
    todo.add("Lab report", "Biology", due="2027-01-15", steps=["Read", "Write"])
    monkeypatch.setattr(base.http, "request", todo.request)

``steps``, ``filters``, ``leaves_out``, ``refuses``, ``before`` and ``slow`` say how difficult it is today.
"""
import base64
import hashlib
import itertools
import re
import threading
from datetime import date, datetime, timezone
from urllib.parse import parse_qs, unquote, urlencode, urlparse
from zoneinfo import ZoneInfo

from support.fakes import FakeResp

GRAPH = "https://graph.microsoft.com/v1.0"


def day_there(day, zone):
    """How Graph writes the day a task is due: the moment when it begins for the owner of the list, in UTC."""
    midnight = datetime.combine(date.fromisoformat(day), datetime.min.time(), ZoneInfo(zone)).astimezone(timezone.utc)
    return {"dateTime": midnight.strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": "UTC"}


class FakeToDo:
    def __init__(self, account="maya@outlook.example", zone="America/New_York"):
        self.account, self.zone = account, zone
        self.used, self.keys = set(), set()     # the codes of logins, and the keys that were given for them
        self.asked, self.at_once, self.most_at_once = [], 0, 0
        self.lists, self.tasks, self.numbers = {}, {}, itertools.count(1)
        self.steps = "if asked"         # do they come along with a task? "always", "if asked" ($expand), "never", or "refused" (that is an error)
        self.filters = True             # or does it answer with everything, whatever is asked for?
        self.leaves_out = {}            # {"lists" or "delta": the names of lists that aren't named there}
        self.refuses = {}               # {the end of an address: the status}
        self.before = {}                # {the end of an address: answers or errors that come before the right one}
        self.page = 100                 # no more on one page, whatever is asked for
        self.slow = lambda path: None   # is called before every answer, and may wait for something
        self.lock = threading.Lock()
        self.make_list("Tasks", wellknownListName="defaultList")
        self.make_list("Flagged Emails", wellknownListName="flaggedEmails")

    # -- what the student does in To Do
    def make_list(self, name, **more):
        number = f"AQMkADAw{next(self.numbers)}=="
        self.lists[name] = {"id": number, "displayName": name, "isOwner": True, "isShared": False, "wellknownListName": "none", **more}
        self.tasks[name] = []

    def add(self, title, to="Tasks", *, due=None, steps=(), done_steps=(), note="", **more):
        """``more``: any field as Graph calls it. Returns the task, which may be changed."""
        if to not in self.lists:
            self.make_list(to)
        task = {"id": f"AAMkAGVm{next(self.numbers)}AAA=", "title": title, "status": "notStarted", "importance": "normal", "isReminderOn": False,
                "createdDateTime": "2026-12-01T10:00:00.0000000Z", "body": {"content": note, "contentType": "html" if "<" in note else "text"},
                "checklistItems": [{"id": f"s{n}", "displayName": name, "isChecked": name in done_steps, "createdDateTime": f"2026-12-01T10:00:{n:02}Z"}
                                   for n, name in enumerate([*steps, *done_steps])][::-1], **more}         # (the last one comes first)
        if due:
            task["dueDateTime"] = day_there(due, self.zone)
        self.tasks[to].append(task)
        return task

    def move(self, task, to):
        """Into another list: there it has a new number."""
        for tasks in self.tasks.values():
            tasks[:] = [one for one in tasks if one is not task]
        task["id"] = f"AAMkAGVm{next(self.numbers)}AAA="
        self.tasks[to].append(task)

    # -- the login
    def login(self, address, **answer):
        """Somebody opens the page that the app sent them to and allows what it asks for. Returns the address they are sent on to.
        (The code is what that page was asked, so e2e/todo_import.e2e.js can make one, too.)"""
        asked = urlparse(address).query
        self.wanted = self._fields(asked)
        code = f"M{next(self.numbers)}.{base64.b64encode(asked.encode()).decode()}"
        return f"{self.wanted['redirect_uri']}?{urlencode({'state': self.wanted['state'], **(answer or {'code': code})})}"

    @staticmethod
    def _fields(query):
        return {name: values[0] for name, values in parse_qs(query).items()}

    def _give_key(self, data):
        code, refused = data["code"], FakeResp(400, {"error": "invalid_grant", "error_description": "AADSTS54005"})
        if code in self.used or "." not in code:                # each works once
            return refused
        self.used.add(code)
        login = self._fields(base64.b64decode(code.split(".")[1]).decode())
        challenge = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if challenge != login["code_challenge"] or data["redirect_uri"] != login["redirect_uri"] or not data["client_secret"]:
            return refused
        key = f"EwB-KEY-{next(self.numbers)}-0123456789"
        self.keys.add(key)
        return FakeResp(200, {"access_token": key, "expires_in": 3600, "token_type": "Bearer", "scope": login["scope"]})

    # -- the server
    def request(self, method, url, params=None, headers=None, data=None, timeout=None, **_kw):
        with self.lock:
            self.asked.append((method, url, params))
            self.at_once += 1
            self.most_at_once = max(self.most_at_once, self.at_once)
            other = next((answers.pop(0) for end, answers in self.before.items() if answers and urlparse(url).path.endswith(end)), None)
        try:
            self.slow(urlparse(url).path)
            if isinstance(other, Exception):
                raise other
            assert timeout is None or timeout > 0
            return other or self._answer(method, url, params, headers, data)
        finally:
            with self.lock:
                self.at_once -= 1

    def _answer(self, method, url, params, headers, data):
        if "login.microsoftonline.com" in url:
            return self._give_key(data)
        assert method == "GET" and url.startswith(GRAPH), f"{method} {url}: an import only reads"
        if (headers or {}).get("Authorization", "").removeprefix("Bearer ") not in self.keys:
            return FakeResp(401, {"error": {"code": "InvalidAuthenticationToken"}})
        parts = urlparse(url)
        path = unquote(parts.path).removeprefix("/v1.0")
        query = {**self._fields(parts.query), **(params or {})}
        for end, status in self.refuses.items():
            if path.endswith(end):
                return FakeResp(status, {"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}})
        if path == "/me":
            return FakeResp(200, {"mail": f"mail.{self.account}", "userPrincipalName": self.account})
        if path in ("/me/todo/lists", "/me/todo/lists/delta"):
            left_out = self.leaves_out.get(path.rsplit("/", 1)[1], ())
            return self._page(url, path, query, [one for name, one in self.lists.items() if name not in left_out])
        name = next(name for name, one in self.lists.items() if one["id"] == path.split("/")[4])
        steps = re.fullmatch(r"/me/todo/lists/[^/]+/tasks/([^/]+)/checklistItems", path)
        if steps:
            return self._page(url, path, query, next(task["checklistItems"] for task in self.tasks[name] if task["id"] == steps[1]))
        if "$expand" in query and self.steps == "refused":
            return FakeResp(400, {"error": {"code": "RequestBroker--ParseUri", "message": "Could not find a property named 'checklistItems'"}})
        assert query["$filter"] == "status ne 'completed'"
        along = self.steps == "always" or (self.steps == "if asked" and query.get("$expand") == "checklistItems")
        tasks = [{k: v for k, v in task.items() if along or k != "checklistItems"} for task in self.tasks[name] if task["status"] != "completed" or not self.filters]
        if 'outlook.body-content-type="html"' not in headers.get("Prefer", ""):         # as text, a note comes without its lines
            tasks = [{**task, "body": {"contentType": "text", "content": re.sub(r"<[^>]*>", "", task["body"]["content"])}} for task in tasks]
        return self._page(url, path, query, tasks)

    def _page(self, url, path, query, everything):
        skip, size = int(query.get("$skip", 0)), min(int(query.get("$top", 10)), self.page)
        answer = {"value": everything[skip:skip + size]}
        if skip + size < len(everything):
            answer["@odata.nextLink"] = f"{url.split('?')[0]}?{urlencode({**query, '$skip': skip + size})}"
        elif path.endswith("/delta"):
            answer["@odata.deltaLink"] = f"{url.split('?')[0]}?$deltatoken=x"
        return FakeResp(200, answer)
