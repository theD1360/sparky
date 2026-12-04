import os
import pytest
from fastapi.testclient import TestClient
from src.servers.chat.chat_server import app

client = TestClient(app)


@pytest.fixture
def test_file():
    # Create a dummy file for testing
    with open("test.txt", "w") as f:
        f.write("test content")
    yield "test.txt"
    os.remove("test.txt")


def test_upload_file(test_file):
    """Uploading requires a logged-in user; an anonymous request is rejected."""
    with open(test_file, "rb") as f:
        files = {"file": (test_file, f, "text/plain")}
        response = client.post(
            "/upload_file?chat_id=test_chat&user_id=test_user", files=files
        )

    assert response.status_code in (401, 403)


