"""Finishing a bank login on the device that started it: the remote redirect URL and the web app's /callback."""
from __future__ import annotations

import pytest

from coach.config import ConfigError, load_config

REMOTE = "https://finance.example.test/callback"
LOOPBACK = "https://localhost:8443/callback"
UI_OK = 'allow_remote = true\nremote_tls_ack = true\nallowed_hosts = ["finance.example.test"]\n'


def _cfg(tmp_path, ui=UI_OK, remote=REMOTE):
    p = tmp_path / "c.toml"
    eb = f'[enable_banking]\nredirect_url = "{LOOPBACK}"\n' + (f'remote_redirect_url = "{remote}"\n' if remote else "")
    p.write_text(eb + "[ui]\n" + ui)
    return load_config(p, env={})


def test_remote_redirect_needs_an_allowed_remote_host(tmp_path):
    assert _cfg(tmp_path).eb_remote_redirect_url == REMOTE
    with pytest.raises(ConfigError, match="allowed_hosts"):
        _cfg(tmp_path, ui="")                                                     # no remote UI at all
    with pytest.raises(ConfigError, match="allowed_hosts"):
        _cfg(tmp_path, remote="https://other.example.test/callback")              # host not allowed
    with pytest.raises(ConfigError, match="https"):
        _cfg(tmp_path, remote="http://finance.example.test/callback")


def test_redirect_for_picks_by_host(tmp_path):
    c = _cfg(tmp_path)
    assert c.redirect_for("finance.example.test") == REMOTE
    assert c.redirect_for("FINANCE.example.test:443") == REMOTE
    assert c.redirect_for("localhost:8765") == LOOPBACK
    assert c.redirect_for(None) == LOOPBACK
    plain = _cfg(tmp_path, remote=None)
    assert plain.eb_remote_redirect_url is None and plain.redirect_for("finance.example.test") == LOOPBACK


# ====================================================================== web connect + GET /callback (Task 2)

from fastapi.testclient import TestClient  # noqa: E402

from apihelpers import PORT, TODAY, Ctx, api, make_client, static_dir, world  # noqa: E402,F401
from coach.api.app import create_app  # noqa: E402
from helpers import FakeClient, session_payload  # noqa: E402

REMOTE_HOST = "finance.example.test"
CODE = "THECODE123"


@pytest.fixture
def rctx(world, tmp_path, monkeypatch):
    world.ui_allow_remote, world.ui_remote_tls_ack, world.ui_allowed_hosts = True, True, (REMOTE_HOST,)
    world.eb_app_id, world.eb_private_key_path, world.eb_redirect_url = "app", "/dev/null", LOOPBACK
    world.eb_remote_redirect_url = REMOTE
    fake = FakeClient(codes={CODE: session_payload("s-new", "Bank", "FR", [("u-new", "XX00TEST0001", "CHK")]),
                             "EMPTY": session_payload("s-empty", "Bank", "FR", [])})
    for mod in ("coach.api.jobs", "coach.api.routes.connections"):
        monkeypatch.setattr(f"{mod}.EnableBankingClient.from_config", classmethod(lambda cls, cfg: fake))
    app = create_app(world, insecure=True, port=PORT, static_dir=static_dir(tmp_path), inline_jobs=True)
    app.state.coach.clock = lambda: TODAY
    c = Ctx(app, make_client(app, base_url=f"https://{REMOTE_HOST}"), world)
    c.fake = fake
    c.anon = TestClient(app, base_url=f"https://{REMOTE_HOST}")       # the bank's redirect: no session cookie (SameSite=Strict)
    return c


def _start(rctx, **body) -> str:
    r = rctx.post("/connections/connect", {"bank": "Bank", "country": "FR", **body})
    assert r.status_code == 200, r.text
    return [c for c in rctx.fake.calls if c[1] == "/auth"][-1][2]["state"]


def _status(rctx) -> str:
    return rctx.get("/connections/auth/status").json()["state"]


def test_remote_connect_redirects_to_the_app(rctx):
    r = rctx.post("/connections/connect", {"bank": "Bank", "country": "FR"})
    d = r.json()
    assert r.status_code == 200 and d["state"] == "running" and d["url"].startswith("https://bank.test/auth")
    assert [c for c in rctx.fake.calls if c[1] == "/auth"][-1][2]["redirect_url"] == REMOTE
    assert "_state" not in d and "state=" not in str({k: v for k, v in d.items() if k != "url"})


def test_local_connect_keeps_the_loopback_flow(rctx, monkeypatch):
    seen = {}
    monkeypatch.setattr("coach.api.jobs.auth.connect_flow", lambda *a, **kw: seen.update(no_server=kw["no_server"]) or 0)
    r = rctx.client.post(api("/connections/connect"), json={"bank": "Bank", "country": "FR"},
                         headers={"X-CSRF-Token": rctx.csrf, "Host": f"localhost:{PORT}"})
    assert r.status_code == 200 and r.json()["state"] == "done" and seen == {"no_server": False}
    assert not [c for c in rctx.fake.calls if c[1] == "/auth"]


def test_remote_callback_completes_the_job(rctx):
    st = _start(rctx)
    r = rctx.anon.get("/callback", params={"state": st, "code": CODE})
    assert r.status_code == 200 and "Bank connected" in r.text and CODE not in r.text and st not in r.text
    assert r.headers["Cache-Control"] == "no-store" and r.headers["Referrer-Policy"] == "no-referrer"
    assert _status(rctx) == "done"
    assert rctx.sql("SELECT session_id FROM accounts WHERE uid='u-new'") == [("s-new",)]


def test_remote_callback_refuses_bad_state(rctx):
    st = _start(rctx)
    r = rctx.anon.get("/callback", params={"state": "nope", "code": CODE})
    assert r.status_code == 400 and "Bank connected" not in r.text and _status(rctx) == "running"
    assert rctx.anon.get("/callback", params={"state": st, "code": CODE}).status_code == 200
    again = rctx.anon.get("/callback", params={"state": st, "code": CODE})           # a reload of the same address
    assert again.status_code == 200 and "Bank connected" in again.text and _status(rctx) == "done"   # says so, exchanges nothing
    st2 = _start(rctx, replace=True)                                                    # Bank is connected now
    r = rctx.anon.get("/callback", params={"state": st2, "error": "access_denied"})
    assert r.status_code == 400 and "Connection failed" in r.text and _status(rctx) == "failed"
    assert len([c for c in rctx.fake.calls if c[1] == "/sessions"]) == 1                # only the first login was exchanged


def test_remote_callback_zero_accounts(rctx):
    st = _start(rctx)
    r = rctx.anon.get("/callback", params={"state": st, "code": "EMPTY"})
    assert "No accounts shared" in r.text and "Enable Banking" in r.text and _status(rctx) == "failed"


def test_stale_remote_connect_does_not_block(rctx):
    st = _start(rctx)
    rctx.state.jobs.auth_job.started_at = "2000-01-01T00:00:00+00:00"                  # she never came back
    late = rctx.anon.get("/callback", params={"state": st, "code": CODE})
    assert late.status_code == 400 and "took too long" in late.text and "already used" not in late.text
    r = rctx.post("/connections/connect", {"bank": "Bank", "country": "FR"})
    assert r.status_code == 200 and r.json()["state"] == "running"



def test_a_child_login_cannot_start_a_remote_connect():
    # the callback itself has no session (SameSite=Strict): the child guard is on the start of the flow (deny by default)
    from coach.api.app import child_allowed
    for path in ("/api/v1/connections/connect", "/api/v1/connections/reconnect", "/callback"):
        assert not child_allowed("POST", path) and not child_allowed("GET", path)
