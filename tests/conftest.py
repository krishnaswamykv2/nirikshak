import pytest


@pytest.fixture(autouse=True)
def _no_real_ollama(monkeypatch, tmp_path):
    """No test talks to a real Ollama: point the default client at a closed port, and use a
    per-test replay path so a recorded run in the repo can't leak into tests by accident."""
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    monkeypatch.delenv("NIRIKSHAK_DEMO_REPLAY", raising=False)
    from nirikshak.agents import graph
    monkeypatch.setattr(graph, "REPLAY_PATH", tmp_path / "no_recorded_run.json")


@pytest.fixture(scope="session")
def seeded_ledger(tmp_path_factory):
    """One simulated shift + drift alert, built once per session (takes ~10 s)."""
    db = tmp_path_factory.mktemp("seed") / "ledger.db"
    mp = pytest.MonkeyPatch()
    mp.setenv("NIRIKSHAK_DB", str(db))
    try:
        from nirikshak import data_source as ds
        assert ds.ensure_ledger() is None
    finally:
        mp.undo()
    return db


@pytest.fixture
def ledger(tmp_path, monkeypatch, seeded_ledger):
    """A fresh ledger file per test: a copy of the session's seeded ledger."""
    import shutil
    db = tmp_path / "ledger.db"
    shutil.copyfile(seeded_ledger, db)
    monkeypatch.setenv("NIRIKSHAK_DB", str(db))
    return db
