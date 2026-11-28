import pytest
from fastapi.testclient import TestClient

from app import config


@pytest.fixture(autouse=True)
def network_not_paused():
    from app import net

    net.reset()
    yield
    net.reset()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "ONLINE", False)  # tests never hit the network
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "MARKET_VALUES_API_KEY", "")
    from app.main import app

    with TestClient(app) as c:
        yield c
