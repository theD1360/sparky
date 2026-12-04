"""The thumbnail route must only serve bare file names inside uploads/."""

import pytest
from fastapi.testclient import TestClient

from servers.chat import app

client = TestClient(app)


@pytest.mark.parametrize(
    "file_id",
    [
        "file:../secret.png",
        "file:..%2Fsecret.png",
        "file:sub/dir.png",
        "file:/etc/x.png",
        "file:..\\secret.png",
        "file:..",
        "file:",
    ],
)
def test_thumbnail_rejects_paths_outside_uploads(file_id):
    response = client.get(f"/file_thumbnail/{file_id}")
    assert response.status_code == 400


def test_thumbnail_unknown_bare_name_is_not_found():
    response = client.get("/file_thumbnail/file:does-not-exist-1234.png")
    assert response.status_code == 404
