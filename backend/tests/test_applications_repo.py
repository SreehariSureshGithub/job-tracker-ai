"""The write helper must set updated_by on EVERY insert and update (spec section 4)."""
import pytest

from app import applications_repo as repo


class FakeQuery:
    def __init__(self, client, op, payload=None):
        self.client, self.op, self.payload, self.filters = client, op, payload, []

    def eq(self, col, val):
        self.filters.append((col, val))
        return self

    def execute(self):
        self.client.calls.append({"op": self.op, "payload": self.payload, "filters": self.filters})

        class Res:
            data = self.client.next_data

        return Res


class FakeClient:
    def __init__(self, next_data=None):
        self.calls, self.next_data = [], next_data if next_data is not None else [{"app_code": "APP-170"}]

    def table(self, name):
        assert name == "applications"
        return self

    def insert(self, payload):
        return FakeQuery(self, "insert", payload)

    def update(self, payload):
        return FakeQuery(self, "update", payload)


@pytest.mark.parametrize("actor", ["app", "user"])
def test_insert_sets_updated_by(actor):
    c = FakeClient()
    repo.insert_application(c, {"company": "X", "role": "Y"}, actor=actor)
    assert c.calls[0]["payload"]["updated_by"] == actor


@pytest.mark.parametrize("actor", ["app", "user"])
def test_update_sets_updated_by(actor):
    c = FakeClient()
    repo.update_application(c, "APP-001", {"notes": "hi"}, expected_updated_at="2026-11-25T10:00:00+00:00", actor=actor)
    assert c.calls[0]["payload"] == {"notes": "hi", "updated_by": actor}


def test_updated_by_cannot_be_smuggled_or_overridden():
    c = FakeClient()
    with pytest.raises(ValueError):
        repo.update_application(c, "APP-001", {"updated_by": "claude"}, expected_updated_at="x", actor="user")
    with pytest.raises(ValueError):
        repo.insert_application(c, {"company": "X", "role": "Y", "updated_by": "claude"}, actor="user")
    assert c.calls == []


@pytest.mark.parametrize("actor", ["claude", "", None, "admin"])
def test_invalid_actor_rejected(actor):
    c = FakeClient()
    with pytest.raises(ValueError):
        repo.insert_application(c, {"company": "X", "role": "Y"}, actor=actor)
    with pytest.raises(ValueError):
        repo.update_application(c, "APP-001", {"notes": "n"}, expected_updated_at="x", actor=actor)
    assert c.calls == []


def test_app_code_never_settable_on_insert_or_update():
    c = FakeClient()
    with pytest.raises(ValueError):
        repo.insert_application(c, {"app_code": "APP-999", "company": "X", "role": "Y"}, actor="user")
    with pytest.raises(ValueError):
        repo.update_application(c, "APP-001", {"app_code": "APP-999"}, expected_updated_at="x", actor="user")


def test_update_is_single_atomic_statement_filtered_on_updated_at():
    c = FakeClient()
    repo.update_application(c, "APP-001", {"status": "Offer"}, expected_updated_at="TS", actor="user")
    assert len(c.calls) == 1  # no read-then-write
    assert ("app_code", "APP-001") in c.calls[0]["filters"]
    assert ("updated_at", "TS") in c.calls[0]["filters"]


def test_update_returns_none_when_row_changed():
    c = FakeClient(next_data=[])
    assert repo.update_application(c, "APP-001", {"notes": "n"}, expected_updated_at="old", actor="user") is None


def test_update_requires_changes_and_expected_timestamp():
    c = FakeClient()
    with pytest.raises(ValueError):
        repo.update_application(c, "APP-001", {}, expected_updated_at="x", actor="user")
    with pytest.raises(ValueError):
        repo.update_application(c, "APP-001", {"notes": "n"}, expected_updated_at="", actor="user")
