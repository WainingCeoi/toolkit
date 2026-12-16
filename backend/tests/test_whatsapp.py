"""WhatsApp database availability."""

from toolkit_api.routers.whatsapp import get_whatsapp_database_path


def test_unavailable_database_is_not_created(client, tmp_path):
    missing = tmp_path / "ChatStorage.sqlite"
    client.app.dependency_overrides[get_whatsapp_database_path] = lambda: missing
    response = client.get("/api/whatsapp/chats")
    assert response.status_code == 503
    assert not missing.exists()
