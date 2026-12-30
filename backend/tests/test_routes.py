"""Route-level tests with the repo layer faked: no network, no Supabase."""
import pytest
from fastapi.testclient import TestClient
from people_db import OWNER_ID
from phase1_support import OWNER, MemDB
from pydantic import ValidationError

from app import config, db as dbmod
from app.routers import applications as routes
from app.schemas import ApplicationCreate, ApplicationUpdate

ROW = {
    "app_code": "APP-001",
    "company": "Acme",
    "role": "AI Engineer",
    "status": "Waiting for Reply",
    "platform": "LinkedIn",
    "date_applied": "2026-11-10",
    "last_update_date": "2026-11-10",
    "updated_at": "2026-11-25T10:00:00+00:00",
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "true")
    monkeypatch.setenv("ALLOWED_EMAIL", OWNER)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    config.get_settings.cache_clear()
    from app.main import app

    db = MemDB()  # only who is asking is read from it: everything about applications is faked below
    monkeypatch.setattr(dbmod, "_real_client", lambda: db)
    yield TestClient(app, headers={"Origin": "http://localhost:3000"})
    config.get_settings.cache_clear()


def test_requires_auth_when_bypass_off(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "false")
    config.get_settings.cache_clear()
    from app.main import app

    assert TestClient(app).get("/applications").status_code == 401
    c = TestClient(app, headers={"Origin": "http://localhost:3000"})
    assert c.patch("/applications/APP-001", json={"notes": "x", "expected_updated_at": "t"}).status_code == 401
    config.get_settings.cache_clear()


def test_patch_writes_only_given_fields_as_user(client, monkeypatch):
    seen = {}

    def fake_update(c, code, changes, *, expected_updated_at, actor):
        seen.update(whose=c.user_id, code=code, changes=changes, expected=expected_updated_at, actor=actor)
        return {**ROW, **changes}

    monkeypatch.setattr(routes.repo, "update_application", fake_update)
    r = client.patch("/applications/APP-001", json={"notes": "  hello ", "expected_updated_at": "TS"})
    assert r.status_code == 200
    assert seen == {"whose": OWNER_ID, "code": "APP-001", "changes": {"notes": "hello"}, "expected": "TS", "actor": "user"}


def test_patch_conflict_returns_409_with_current_row(client, monkeypatch):
    monkeypatch.setattr(routes.repo, "update_application", lambda *a, **k: None)
    monkeypatch.setattr(routes.repo, "get_application", lambda c, code: ROW)
    r = client.patch("/applications/APP-001", json={"notes": "x", "expected_updated_at": "stale"})
    assert r.status_code == 409
    assert r.json()["detail"]["current"]["app_code"] == "APP-001"


def test_patch_missing_row_is_404_and_empty_patch_is_422(client, monkeypatch):
    monkeypatch.setattr(routes.repo, "update_application", lambda *a, **k: None)
    monkeypatch.setattr(routes.repo, "get_application", lambda c, code: None)
    assert client.patch("/applications/APP-999", json={"notes": "x", "expected_updated_at": "t"}).status_code == 404
    assert client.patch("/applications/APP-001", json={"expected_updated_at": "t"}).status_code == 422


def test_create_is_attributed_to_user_and_never_sets_app_code(client, monkeypatch):
    seen = {}

    def fake_insert(c, data, *, actor):
        seen.update(whose=c.user_id, data=data, actor=actor)
        return {**ROW, "app_code": "APP-170"}

    monkeypatch.setattr(routes.repo, "insert_application", fake_insert)
    r = client.post("/applications", json={"company": " Acme ", "role": "AI Engineer", "notes": ""})
    assert r.status_code == 201
    assert seen["actor"] == "user" and seen["whose"] == OWNER_ID
    assert "app_code" not in seen["data"] and "updated_by" not in seen["data"]
    assert seen["data"]["company"] == "Acme"
    assert "notes" not in seen["data"]  # blank -> omitted
    assert seen["data"]["date_applied"] and seen["data"]["last_update_date"]  # defaulted to Dubai today


def test_client_cannot_send_actor_or_code(client):
    body = {"company": "A", "role": "B"}
    assert client.post("/applications", json={**body, "updated_by": "claude"}).status_code == 422
    assert client.post("/applications", json={**body, "app_code": "APP-1"}).status_code == 422


# ---- schemas -----------------------------------------------------------------------------------------------


def test_create_validation():
    with pytest.raises(ValidationError):
        ApplicationCreate(company="", role="x")
    with pytest.raises(ValidationError):
        ApplicationCreate(company="a", role="b", status="Hired")
    with pytest.raises(ValidationError):
        ApplicationCreate(company="a", role="b", platform="Facebook")
    assert ApplicationCreate(company="a", role="b", location="  ").location is None


def test_update_rejects_null_for_required_columns_but_allows_clearing_nullable():
    with pytest.raises(ValidationError):
        ApplicationUpdate(expected_updated_at="t", company=None)
    with pytest.raises(ValidationError):
        ApplicationUpdate(expected_updated_at="t", status=None)
    u = ApplicationUpdate(expected_updated_at="t", notes=None, last_follow_up_date=None)
    assert u.model_dump(exclude_unset=True, exclude={"expected_updated_at"}) == {"notes": None, "last_follow_up_date": None}
