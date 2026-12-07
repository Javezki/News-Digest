import pytest


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    """Point the app at a temp SQLite DB and initialize the schema."""
    path = tmp_path / "test_news.db"
    monkeypatch.setenv("NEWS_DB", str(path))
    from app import db

    db.init_db()
    return path