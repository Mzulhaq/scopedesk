import os

import pytest
from sqlalchemy.engine import URL

from scopedesk.store import Database, metadata


@pytest.fixture
def db(tmp_path):
    test_url = os.environ.get("TEST_DATABASE_URL")
    url = test_url or URL.create("sqlite", database=str(tmp_path / "scopedesk.db"))
    database = Database(url)
    try:
        if test_url:
            metadata.drop_all(database.engine)
        database.initialize()
        yield database
    finally:
        try:
            if test_url:
                metadata.drop_all(database.engine)
        finally:
            database.close()
