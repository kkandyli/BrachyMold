"""Shared pytest fixtures and path configuration for BrachyMold tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure backend/ is importable as a root so `from app.main import app` works
# regardless of the current working directory.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(scope="session", autouse=True)
def _isolated_sessions_dir(tmp_path_factory):
    from app.state import session_store

    sessions_dir = tmp_path_factory.mktemp("brachymold_sessions")
    session_store.set_sessions_dir(sessions_dir)
    yield sessions_dir


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
