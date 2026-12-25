"""Optimized-IP Subscription API (/api/subs) + the public /sub/{id} route."""

from __future__ import annotations

import base64
from urllib.parse import urlsplit

import pytest

TROJAN_LINK = "trojan://s3cret-pass@origin.example.com:443#US"


@pytest.fixture
def tool_client(client, monkeypatch):
    # Pinning the host skips mDNS/LAN discovery; tests opt in to the token.
    monkeypatch.setenv("SUB_PUBLIC_HOST", "mac.local")
    monkeypatch.delenv("SUB_ACCESS_TOKEN", raising=False)
    return client


def _generate(client, node_links=TROJAN_LINK):
    return client.post(
        "/api/subs/generate",
        json={"node_links": node_links, "preferred_ips": "1.2.3.4"},
    ).json()


def test_dedup_preview_describes_the_stored_subscription(tool_client):
    a = "trojan://pw@a.example.com:443#A"
    b = "trojan://pw@b.example.com:443#B"
    # The source hash sorts lines, so a reordered paste dedups to the same id.
    first = _generate(tool_client, f"{a}\n{b}")
    second = _generate(tool_client, f"{b}\n{a}")
    assert second["dedup"] is True
    assert second["sub_id"] == first["sub_id"]
    assert second["preview"] == first["preview"]
    assert second["counts"] == first["counts"]

    stored = tool_client.get(f"/api/subs/{first['sub_id']}").json()
    assert second["preview"] == stored["preview"]


def test_public_subscription_requires_the_configured_token_for_the_same_raw_body(
    tool_client, monkeypatch
):
    path = f"/sub/{_generate(tool_client)['sub_id']}"
    resp = tool_client.get(path, params={"target": "raw"})
    assert resp.status_code == 200
    node = urlsplit(base64.b64decode(resp.text).decode().strip())
    assert (node.scheme, node.username, node.hostname, node.port) == (
        "trojan",
        "s3cret-pass",
        "1.2.3.4",
        443,
    )
    monkeypatch.setenv("SUB_ACCESS_TOKEN", "hunter2")
    assert tool_client.get(path).status_code == 403
    assert tool_client.get(path, params={"token": "wrong"}).status_code == 403
    authorized = tool_client.get(path, params={"token": "hunter2"})
    assert authorized.status_code == 200
    assert authorized.content == resp.content
