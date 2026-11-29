import pytest
from fastapi.testclient import TestClient

from app import config, db as store


@pytest.fixture(autouse=True)
def network_not_paused():
    from app import net

    net.reset()
    yield
    net.reset()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = tmp_path / "test.db"
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite:///{test_db.as_posix()}")
    monkeypatch.setattr(config, "ONLINE", False)  # tests never hit the network
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "MARKET_VALUES_API_KEY", "")
    store.clear_demo_copy()
    from app.main import app

    with TestClient(app) as c:
        yield c
    store.clear_demo_copy()
