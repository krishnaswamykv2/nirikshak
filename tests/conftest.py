import pytest


@pytest.fixture(autouse=True)
def _no_real_ollama(monkeypatch, tmp_path):
    """No test talks to a real Ollama: point the default client at a closed port, and use a
    per-test replay path so a recorded run in the repo can't leak into tests by accident."""
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    monkeypatch.delenv("NIRIKSHAK_DEMO_REPLAY", raising=False)
    # OEM supplier ledgers + knowledge base: per test, never outputs/suppliers (sign_report writes to the KB).
    monkeypatch.setenv("NIRIKSHAK_SUPPLIERS_DIR", str(tmp_path / "suppliers"))
    monkeypatch.delenv("NIRIKSHAK_SUPPLIER", raising=False)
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
def ledger(tmp_path, monkeypatch, seeded_ledger, suppliers):
    """A fresh ledger file per test: a copy of the session's seeded ledger (and of the supplier
    ledgers + KB, which the Complaints page reads for the known-pattern match)."""
    import shutil
    db = tmp_path / "ledger.db"
    shutil.copyfile(seeded_ledger, db)
    monkeypatch.setenv("NIRIKSHAK_DB", str(db))
    return db


@pytest.fixture(scope="session")
def seeded_suppliers(tmp_path_factory):
    """The four simulated supplier ledgers + KB (nirikshak.oem.suppliers.build), built once per session."""
    root = tmp_path_factory.mktemp("suppliers_seed")
    mp = pytest.MonkeyPatch()
    mp.setenv("NIRIKSHAK_SUPPLIERS_DIR", str(root / "suppliers"))
    mp.setenv("NIRIKSHAK_DB", str(root / "main.db"))
    try:
        from nirikshak.oem import suppliers
        suppliers.build(fresh=True)
    finally:
        mp.undo()
    return root / "suppliers"


@pytest.fixture
def suppliers(tmp_path, monkeypatch, seeded_suppliers):
    """A fresh copy of the seeded supplier folder per test (NIRIKSHAK_SUPPLIERS_DIR points at it)."""
    import shutil
    dst = tmp_path / "suppliers"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(seeded_suppliers, dst)
    monkeypatch.setenv("NIRIKSHAK_SUPPLIERS_DIR", str(dst))
    return dst
