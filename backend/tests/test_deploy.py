"""Deployment: the readiness endpoint the wake-up screen uses, and the Render Blueprint's rules (no secrets in it,
never AUTH_DISABLED or DEMO_MODE on the real service, nothing but DEMO_MODE / FRONTEND_URL on the demo)."""
import logging
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_demo import demo, visitor  # noqa: F401  (fixture)

from app import config, db as dbmod, main
from app.config import FORBIDDEN_IN_DEMO, Settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def real_app(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "false")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    app = main.create_app()
    yield app
    config.get_settings.cache_clear()


class FakeQuery:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    def __getattr__(self, name):  # table(), select(), limit() all chain
        return lambda *a, **k: self

    def execute(self):
        return self.behaviour()


def fake_client(behaviour):
    class C:
        def table(self, name):
            assert name == "users"  # so that a database without accounts is not ready
            return FakeQuery(behaviour)

    return C()


def test_ready_answers_only_ok_and_db_when_the_database_answers(real_app, monkeypatch):
    monkeypatch.setattr(dbmod, "_real_client", lambda: fake_client(lambda: type("R", (), {"data": [{"id": "x"}]})()))
    r = TestClient(real_app).get("/health/ready")
    assert r.status_code == 200 and r.json() == {"ok": True, "db": True}


def test_ready_says_not_ready_without_any_error_text_when_the_database_fails(real_app, monkeypatch, caplog):
    def boom():
        raise RuntimeError('connection to "db.secret-project.supabase.co" failed: password authentication failed')

    monkeypatch.setattr(dbmod, "_real_client", lambda: fake_client(boom))
    with caplog.at_level(logging.ERROR, logger="jobtracker"):
        logging.getLogger("jobtracker").propagate = True
        try:
            r = TestClient(real_app).get("/health/ready")
        finally:
            logging.getLogger("jobtracker").propagate = False
    assert r.status_code == 503 and r.json() == {"ok": False, "db": False}
    assert "secret-project" not in r.text and "password" not in r.text
    logged = "\n".join(x.getMessage() for x in caplog.records)
    assert "RuntimeError" in logged and "secret-project" not in logged


def test_ready_gives_up_on_a_database_that_does_not_answer(real_app, monkeypatch):
    monkeypatch.setattr(main, "READY_TIMEOUT", 0.2)
    monkeypatch.setattr(dbmod, "_real_client", lambda: fake_client(lambda: time.sleep(1.0)))
    t0 = time.monotonic()
    r = TestClient(real_app).get("/health/ready")
    assert r.status_code == 503 and r.json() == {"ok": False, "db": False} and time.monotonic() - t0 < 0.9


def test_ready_needs_no_sign_in_but_is_rate_limited(real_app, monkeypatch):
    monkeypatch.setattr(dbmod, "_real_client", lambda: fake_client(lambda: None))
    c = TestClient(real_app)
    codes = [c.get("/health/ready").status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    assert c.get("/health").status_code == 200  # liveness is never limited (Render's health check)


def test_health_stays_cheap_and_never_touches_the_database(real_app, monkeypatch):
    def no_db():
        raise AssertionError("/health must not query the database")

    monkeypatch.setattr(dbmod, "_real_client", no_db)
    assert TestClient(real_app).get("/health").json() == {"ok": True, "demo": False}


def test_the_demo_is_ready_once_its_seed_is_built_and_needs_no_visitor_id(demo):  # noqa: F811
    c = TestClient(demo)  # no X-Demo-Session: a readiness check is not a visitor
    r = c.get("/health/ready")
    assert r.status_code == 200 and r.json() == {"ok": True, "db": True}
    assert demo.state.demo_pool.sessions == {} and demo.state.demo_pool._base is not None  # warmed, no copy made


# ---- render.yaml ------------------------------------------------------------------------------------------------------


def services() -> dict[str, list[tuple[str, str]]]:
    """{service name: [(env key, the rest of its definition)]}, read without a YAML library."""
    out: dict[str, list[tuple[str, str]]] = {}
    current = None
    lines = (ROOT / "render.yaml").read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if m := re.match(r"\s+name: (\S+)", line):
            current = out.setdefault(m.group(1), [])
        elif (m := re.match(r"\s+- key: (\w+)", line)) and current is not None:
            current.append((m.group(1), lines[i + 1].strip()))
    return out


def test_the_blueprint_declares_every_real_setting_without_a_value():
    real = dict(services()["job-tracker-api"])
    assert "AUTH_DISABLED" not in real and "DEMO_MODE" not in real
    for key, rest in real.items():
        assert key == "PYTHON_VERSION" or rest == "sync: false", key
    settings = {f.upper() for f in Settings.model_fields} - {"AUTH_DISABLED", "DEMO_MODE"}
    assert settings <= set(real), settings - set(real)


def test_the_demo_blueprint_holds_no_real_credential():
    demo_env = dict(services()["job-tracker-demo-api"])
    assert set(demo_env) == {"PYTHON_VERSION", "DEMO_MODE", "FRONTEND_URL"}
    assert demo_env["DEMO_MODE"] == 'value: "true"'
    assert not {k.upper() for k in FORBIDDEN_IN_DEMO} & set(demo_env)


def test_the_blueprint_pins_the_python_version_and_runs_the_real_service_by_hand():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert text.count('PYTHON_VERSION\n        value: "3.15.2"') == 2
    real_block = text.split("name: job-tracker-demo-api")[0]
    assert "autoDeploy: false" in real_block and real_block.count("healthCheckPath: /health\n") == 1
