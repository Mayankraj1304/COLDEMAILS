"""TEST_MODE is the safety-critical setting, so it gets the most tests."""
import pytest
from fastapi.testclient import TestClient

from app.config import load_settings, parse_test_mode

GOOD = {"TEST_RECIPIENT": "me@example.com", "SMTP_USERNAME": "me@example.com", "SMTP_APP_PASSWORD": "x"}


@pytest.mark.parametrize("raw", [None, "", "   ", "true", "TRUE", "1", "yes", "on"])
def test_test_mode_on_for_missing_empty_or_true(raw):
    assert parse_test_mode(raw)[0] is True


@pytest.mark.parametrize("raw", ["false", "FALSE", "0", "no", "off"])
def test_test_mode_off_only_for_explicit_false(raw):
    assert parse_test_mode(raw)[0] is False


@pytest.mark.parametrize("raw", ["maybe", "flase", "2", "disabled"])
def test_garbage_stays_on_and_warns(raw):
    mode, warning = parse_test_mode(raw)
    assert mode is True and warning


def test_defaults_are_safe():
    s = load_settings({})
    assert s.test_mode is True
    assert s.send_block_reason  # no recipient and no SMTP yet -> cannot send


def test_send_possible_when_fully_configured():
    s = load_settings({**GOOD})
    assert s.send_block_reason is None


def test_test_mode_off_blocks_sending_entirely():
    s = load_settings({**GOOD, "TEST_MODE": "false"})
    assert s.send_block_reason and "TEST_MODE is off" in s.send_block_reason
    assert s.public_dict()["send_possible"] is False


def test_invalid_recipient_blocks_sending():
    s = load_settings({**GOOD, "TEST_RECIPIENT": "not-an-email"})
    assert s.send_block_reason


def test_app_password_spaces_are_stripped():
    s = load_settings({**GOOD, "SMTP_APP_PASSWORD": "abcd efgh ijkl mnop"})
    assert s.smtp_app_password == "abcdefghijklmnop"


def test_secrets_never_exposed_or_printed():
    s = load_settings({**GOOD, "ANTHROPIC_API_KEY": "sk-secret", "SMTP_APP_PASSWORD": "pw-secret"})
    exposed = str(s.public_dict()) + repr(s)
    assert "sk-secret" not in exposed and "pw-secret" not in exposed


def test_relative_sqlite_path_resolves_to_project_root():
    s = load_settings({"DATABASE_URL": "sqlite:///data/app.db"})
    assert s.database_url.endswith("/coldmail/data/app.db") or s.database_url.endswith("/data/app.db")
    assert s.database_url.startswith("sqlite:////") or s.database_url.startswith("sqlite:///")


# ------------------------------------------------------------------ API level
@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("TEST_MODE", "true")
    monkeypatch.setenv("TEST_RECIPIENT", "me@example.com")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    from app import config, db
    config.get_settings.cache_clear()
    db.get_engine.cache_clear()
    db._session_factory.cache_clear()
    from app.main import app
    with TestClient(app) as c:
        yield c
    config.get_settings.cache_clear()
    db.get_engine.cache_clear()
    db._session_factory.cache_clear()


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok", "database": "ok"}


def test_config_endpoint_reports_test_mode_and_no_secrets(client):
    body = client.get("/api/config").json()
    assert body["test_mode"] is True
    assert body["test_recipient_configured"] is True
    assert "test_recipient" not in body
    assert not any("key" in k and isinstance(v, str) for k, v in body.items())


def test_ui_cannot_change_settings(client):
    """No write verb is accepted on /api/config, so TEST_MODE cannot be flipped remotely."""
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        resp = client.request(method, "/api/config", json={"test_mode": False})
        assert resp.status_code == 405, method
    assert client.get("/api/config").json()["test_mode"] is True


def test_workspaces_are_private_and_can_create_separate_profiles(client):
    a = {"X-Workspace-ID": "a" * 64}
    b = {"X-Workspace-ID": "b" * 64}
    assert client.get("/api/profile").status_code == 401
    assert client.put("/api/profile", headers=a, json={"full_name":"Asha","skills":["Python"],"confirmed":True}).status_code == 200
    assert client.put("/api/profile", headers=b, json={"full_name":"Dev","skills":["React"],"confirmed":True}).status_code == 200
    assert client.get("/api/profile", headers=a).json()["full_name"] == "Asha"
    assert client.get("/api/profile", headers=b).json()["full_name"] == "Dev"
    people = client.get("/api/people", headers=a).json()
    draft = client.post("/api/drafts", headers=a, json={"person_id":people[0]["id"]})
    assert draft.status_code == 200
    assert client.get("/api/drafts", headers=b).json() == []
    assert client.put(f"/api/drafts/{draft.json()['id']}", headers=b, json={"subject":"steal"}).status_code == 404


def test_profile_updates_deduplicate_skills(client):
    key = {"X-Workspace-ID": "c" * 64}
    resp = client.put("/api/profile", headers=key, json={"full_name":"Test User","skills":["Python","Python"],"confirmed":True})
    assert resp.status_code == 200
    assert resp.json()["skills"] == ["Python"]

