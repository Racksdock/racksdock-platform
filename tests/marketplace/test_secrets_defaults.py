"""No secret has a value that can be read in the source: an unset session key or admin token is random per start."""

import hashlib
import hmac

from fastapi.testclient import TestClient
from racksdock_subnet.verifier.config import TrustConfig

from racksdock_platform.marketplace.app import create_app
from racksdock_platform.marketplace.config import Settings

PUBLISHED = ("dev-secret-change-me", "dev-admin-token")  # the defaults this code shipped with until 2026-12


def test_unset_session_key_and_admin_token_are_random_per_start(monkeypatch):
    for key in ("RACKSDOCK_SECRET", "RACKSDOCK_ADMIN_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    a, b = Settings.from_env(), Settings.from_env()
    assert a.secret != b.secret and a.admin_token != b.admin_token
    assert Settings().secret != Settings().secret and Settings().admin_token != Settings().admin_token
    for s in (a, b, Settings()):
        assert len(s.secret) >= 32 and len(s.admin_token) >= 32
        assert s.secret not in PUBLISHED and s.admin_token not in PUBLISHED
    monkeypatch.setenv("RACKSDOCK_SECRET", "configured-session-key")
    monkeypatch.setenv("RACKSDOCK_ADMIN_TOKEN", "configured-admin-token")
    c = Settings.from_env()
    assert (c.secret, c.admin_token) == ("configured-session-key", "configured-admin-token")


def test_a_cookie_or_admin_token_built_from_the_old_defaults_is_refused(tmp_path):
    app = create_app(Settings(db_url=f"sqlite:///{tmp_path}/m.db", chain_kind="mock", chain_file=tmp_path / "chain.json", platform_key_path=tmp_path / "platform.key",
                              trust=TrustConfig(mode="dev", dev_ca_dir=tmp_path / "devca")), background=False)
    c = TestClient(app)
    uid = "usr_0123456789abcdef"
    forged = uid + "." + hmac.new(PUBLISHED[0].encode(), uid.encode(), hashlib.sha256).hexdigest()
    assert app.state.signer.verify(forged) is None
    assert app.state.signer.verify(app.state.signer.sign(uid)) == uid
    assert c.get("/v1/admin/settings", headers={"X-Admin-Token": PUBLISHED[1]}).status_code == 403
    assert c.get("/v1/admin/settings").status_code == 403
    assert c.get("/v1/admin/settings", headers={"X-Admin-Token": app.state.settings.admin_token}).status_code == 200
