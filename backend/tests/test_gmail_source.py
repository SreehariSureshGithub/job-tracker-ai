"""GmailSource batching/retry behaviour against a scripted fake of the Gmail client."""
import time

import pytest
from googleapiclient.errors import HttpError

from app import gmail


class Resp:
    def __init__(self, status):
        self.status = status
        self.reason = "x"


def err(status, reason=""):
    return HttpError(Resp(status), f'{{"error":{{"errors":[{{"reason":"{reason}"}}]}}}}'.encode())


class FakeBatch:
    def __init__(self, svc, callback):
        self.svc, self.cb, self.items = svc, callback, []

    def add(self, req, request_id=None):
        self.items.append((request_id, req))

    def execute(self):
        for rid, mid in self.items:
            outcome = self.svc.script.get(mid, [None]).pop(0) if self.svc.script.get(mid) else None
            if outcome is None:
                self.cb(rid, {"id": mid, "threadId": "t", "internalDate": "0", "payload": {"headers": []}}, None)
            else:
                self.cb(rid, None, outcome)


class FakeService:
    def __init__(self, script):
        self.script = script  # message id -> list of outcomes (None = success, else an HttpError)
        self.batches = 0

    def new_batch_http_request(self, callback):
        self.batches += 1
        return FakeBatch(self, callback)

    def users(self):
        return self

    def messages(self):
        return self

    def get(self, userId, id, **kw):
        return id


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)


def test_only_rate_limited_ids_are_retried():
    svc = FakeService({"b": [err(403, "rateLimitExceeded"), None]})
    out = gmail.GmailSource(svc)._batch_get(["a", "b", "c"], format="metadata")
    assert set(out) == {"a", "b", "c"} and svc.batches == 2


def test_deleted_messages_are_skipped():
    svc = FakeService({"b": [err(404)]})
    assert set(gmail.GmailSource(svc)._batch_get(["a", "b"], format="metadata")) == {"a"}


def test_persistent_rate_limit_raises_ratelimited():
    svc = FakeService({"a": [err(429)] * 10})
    with pytest.raises(gmail.RateLimited):
        gmail.GmailSource(svc)._batch_get(["a"], format="metadata")


def test_other_errors_are_not_swallowed():
    svc = FakeService({"a": [err(400)]})
    with pytest.raises(HttpError):
        gmail.GmailSource(svc)._batch_get(["a"], format="metadata")
