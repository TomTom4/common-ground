import pytest


@pytest.fixture(autouse=True)
def isolated_state(tmp_path_factory, monkeypatch):
    """Running-server records go to a throwaway folder, never the user's cache.
    Subprocesses inherit the variable."""
    monkeypatch.setenv("COMMON_GROUND_STATE_DIR", str(tmp_path_factory.mktemp("state")))
