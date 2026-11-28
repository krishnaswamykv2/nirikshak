import pytest


@pytest.fixture(autouse=True)
def _no_real_ollama(monkeypatch, tmp_path):
    """No test talks to a real Ollama: point the default client at a closed port, and use a
    per-test replay path so a recorded run in the repo can't leak into tests by accident."""
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    monkeypatch.delenv("NIRIKSHAK_DEMO_REPLAY", raising=False)
    from nirikshak.agents import graph
    monkeypatch.setattr(graph, "REPLAY_PATH", tmp_path / "no_recorded_run.json")
