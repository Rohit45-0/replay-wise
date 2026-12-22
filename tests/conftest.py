import pytest
from fastapi.testclient import TestClient

from replywise.config import Settings
from replywise.main import create_app


@pytest.fixture
def client(tmp_path):
    database_path = tmp_path / "replywise-test.sqlite3"
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{database_path.as_posix()}",
        cors_origins=["http://localhost:3000"],
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client

