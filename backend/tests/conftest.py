"""Pytest fixtures providing isolated per-test SQLite WAL databases and FastAPI TestClient."""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Configure isolated test environment before importing app settings
os.environ["AUTO_SEED_DEMO_DATA"] = "false"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["LLM_PROVIDER"] = "fallback"
os.environ["LLM_API_KEY"] = ""
os.environ["AUTH_REQUIRED"] = "false"
os.environ["API_ACCESS_TOKEN"] = ""

from app.core.config import get_settings
from app.database.base import Base
from app.database.migrations import run_migrations
from app.database.session import build_engine, get_db
from app.main import app


@pytest.fixture()
def db_session(tmp_path):
    """Create a fresh isolated SQLite WAL database migrated cleanly via Alembic."""
    db_file = tmp_path / "test_voiceguard.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = build_engine(db_url)
    run_migrations(engine=engine)
    TestingSessionLocal = sessionmaker(
        autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
    )

    session = TestingSessionLocal()
    try:
        yield session, TestingSessionLocal, engine
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session, monkeypatch):
    """FastAPI TestClient wired to isolated per-test database session."""
    session, TestingSessionLocal, _engine = db_session

    # Patch global engine + SessionLocal used by background tasks and lifespan
    import app.database.session as session_mod
    import app.workers.tasks as tasks_mod

    monkeypatch.setattr(session_mod, "engine", _engine)
    monkeypatch.setattr(session_mod, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(tasks_mod, "SessionLocal", TestingSessionLocal)
    get_settings.cache_clear()

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    get_settings.cache_clear()
