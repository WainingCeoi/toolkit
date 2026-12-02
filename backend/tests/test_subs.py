"""Optimized-IP Subscription API (/api/subs) + the public /sub/{id} route."""

from __future__ import annotations

import base64
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from toolkit_api.main import create_app

TROJAN_LINK = "trojan://s3cret-pass@origin.example.com:443#US"


@pytest.fixture
def tool_client(app_state, monkeypatch):
    # Pinning the host skips mDNS/LAN discovery; tests opt in to the token.
    monkeypatch.setenv("SUB_PUBLIC_HOST", "mac.local")
    monkeypatch.delenv("SUB_ACCESS_TOKEN", raising=False)
    app = create_app(state=app_state)
    with TestClient(app) as c:
        yield c


def _generate(client, **overrides):
    payload = {
        "node_links": TROJAN_LINK,
        "preferred_ips": "1.2.3.4",
        "name_prefix": "",
        "keep_original_host": True,
    }
    payload.update(overrides)
    return client.post("/api/subs/generate", json=payload)


def test_dedup_preview_describes_the_stored_subscription(tool_client):
    a = "trojan://pw@a.example.com:443#A"
    b = "trojan://pw@b.example.com:443#B"
    # The source hash sorts lines, so a reordered paste dedups to the same id.
    first = _generate(tool_client, node_links=f"{a}\n{b}").json()
    second = _generate(tool_client, node_links=f"{b}\n{a}").json()
    assert second["dedup"] is True
    assert second["sub_id"] == first["sub_id"]
    assert second["preview"] == first["preview"]
    assert second["counts"] == first["counts"]

    stored = tool_client.get(f"/api/subs/{first['sub_id']}").json()
    assert second["preview"] == stored["preview"]


def test_public_sub_raw_returns_base64_body(tool_client):
    sub_id = _generate(tool_client).json()["sub_id"]
    resp = tool_client.get(f"/sub/{sub_id}", params={"target": "raw"})
    assert resp.status_code == 200
    node = urlsplit(base64.b64decode(resp.text).decode().strip())
    assert (node.scheme, node.username, node.hostname, node.port) == (
        "trojan",
        "s3cret-pass",
        "1.2.3.4",
        443,
    )


def test_public_sub_valid_token_serves_subscription(tool_client, monkeypatch):
    sub_id = _generate(tool_client).json()["sub_id"]
    monkeypatch.setenv("SUB_ACCESS_TOKEN", "hunter2")
    assert tool_client.get(f"/sub/{sub_id}").status_code == 403
    assert (
        tool_client.get(f"/sub/{sub_id}", params={"token": "wrong"}).status_code == 403
    )
    resp = tool_client.get(f"/sub/{sub_id}", params={"token": "hunter2"})
    assert resp.status_code == 200
