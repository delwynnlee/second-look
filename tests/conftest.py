import pytest


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    """Every test gets its own data, cache and site folders, and never sleeps or needs a key."""
    for k in ("data", "cache", "site"):
        monkeypatch.setenv(f"SL_{k.upper()}", str(tmp_path / k))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("MAX_RUN_USD", raising=False)
    monkeypatch.setattr("pipeline.harvest.time.sleep", lambda s: None)
    monkeypatch.setattr("pipeline.classify.time.sleep", lambda s: None)
    return tmp_path
