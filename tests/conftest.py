import pytest
from racksdock_subnet.verifier.config import TrustConfig

from racksdock_platform.marketplace.app import create_app
from racksdock_platform.marketplace.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(db_url=f"sqlite:///{tmp_path}/m.db", base_url="http://test", chain_kind="mock", chain_file=tmp_path / "chain.json", platform_key_path=tmp_path / "platform.key",
                    probe_timeout_s=1.0, challenge_timeout_s=20.0, trust=TrustConfig())


@pytest.fixture
def app(settings):
    return create_app(settings, background=False)
