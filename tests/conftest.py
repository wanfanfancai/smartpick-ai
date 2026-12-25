import os
import tempfile
from pathlib import Path

tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(tmp.name) / "test.db")
os.environ["STAFF_PIN"] = "1234"


def pytest_sessionfinish():
    from backend.core.repository import db

    db.dispose()
    tmp.cleanup()
