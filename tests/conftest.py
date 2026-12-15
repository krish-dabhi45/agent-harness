import pytest

@pytest.fixture(autouse=True)
def _private_lock_dir(tmp_path_factory, monkeypatch):
    # Service workspace locks default to ~/.local/state; keep test runs out of the real home directory.
    monkeypatch.setenv('AGENT_HARNESS_LOCK_DIR', str(tmp_path_factory.mktemp('locks')))

@pytest.fixture(autouse=True)
def _instant_retry_backoff(monkeypatch):
    # The kernel's retry policy really waits (2 s doubling); tests that simulate provider failures must not sleep.
    # tests/test_core.py checks the real delay values through kernel.delay() directly.
    from agent_harness import kernel
    monkeypatch.setattr(kernel, 'INITIAL_DELAY', 0.0)
