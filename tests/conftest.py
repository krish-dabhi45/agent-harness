import pytest

@pytest.fixture(autouse=True)
def _private_lock_dir(tmp_path_factory, monkeypatch):
    # Service workspace locks default to ~/.local/state; keep test runs out of the real home directory.
    monkeypatch.setenv('AGENT_HARNESS_LOCK_DIR', str(tmp_path_factory.mktemp('locks')))
