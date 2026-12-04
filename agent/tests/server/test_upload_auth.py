"""File upload requires a logged-in user and never trusts a user id from the URL."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from middleware.auth_middleware import get_current_user
from servers.chat import app
from servers.chat import chat_server

client = TestClient(app)
FILE = {"file": ("note.txt", b"hello", "text/plain")}


def test_upload_without_token_is_rejected():
    response = client.post("/upload_file?chat_id=c1&user_id=victim", files=FILE)
    assert response.status_code in (401, 403)


def test_upload_uses_authenticated_user_not_query_user(monkeypatch):
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="attacker")
    # Only the victim has this chat open.
    manager = SimpleNamespace(repositories={"victim": {"c1": object()}})
    monkeypatch.setattr(chat_server, "_connection_manager", manager)
    try:
        response = client.post("/upload_file?chat_id=c1&user_id=victim", files=FILE)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    # Looked up under the attacker's own id, so the victim's chat is not found.
    assert response.status_code == 404
