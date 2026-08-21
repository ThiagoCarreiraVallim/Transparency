import os

os.environ["DATABASE_URL"] = (
    "postgresql+asyncpg://transparency:transparency@localhost:59999/transparency_test"
)
os.environ["APP_ENV"] = "test"

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client():
    with TestClient(create_app()) as test_client:
        yield test_client
