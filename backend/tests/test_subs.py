"""Saved subscriptions and local client links."""

from __future__ import annotations

import base64
from urllib.parse import urlsplit

TROJAN_LINK = "trojan://s3cret-pass@origin.example.com:443#US"


def _generate(client, node_links=TROJAN_LINK):
    return client.post(
        "/api/subs/generate",
        json={"node_links": node_links, "preferred_ips": "1.2.3.4"},
    ).json()


def test_dedup_preview_describes_the_stored_subscription(client):
    a = "trojan://pw@a.example.com:443#A"
    b = "trojan://pw@b.example.com:443#B"
    # The source hash sorts lines, so a reordered paste dedups to the same id.
    first = _generate(client, f"{a}\n{b}")
    second = _generate(client, f"{b}\n{a}")
    assert second["dedup"] is True
    assert second["sub_id"] == first["sub_id"]
    assert second["preview"] == first["preview"]
    assert second["counts"] == first["counts"]

    stored = client.get(f"/api/subs/{first['sub_id']}").json()
    assert second["preview"] == stored["preview"]


def test_subscription_links_and_surge_updates_use_the_local_api_port(client):
    saved = _generate(client)
    sub_id = saved["sub_id"]
    base = f"{str(client.base_url).rstrip('/')}/sub/{sub_id}"
    assert saved["urls"] == {
        "auto": base,
        "raw (Shadowrocket / V2rayN)": f"{base}?target=raw",
        "clash": f"{base}?target=clash",
        "surge": f"{base}?target=surge",
    }
    resp = client.get(saved["urls"]["auto"])
    assert resp.status_code == 200
    node = urlsplit(base64.b64decode(resp.text).decode().strip())
    assert (node.scheme, node.username, node.hostname, node.port) == (
        "trojan",
        "s3cret-pass",
        "1.2.3.4",
        443,
    )

    surge = saved["urls"]["surge"]
    download = client.get(f"/api/subs/{sub_id}/render?target=surge")
    assert download.text.startswith(f"#!MANAGED-CONFIG {surge} ")
    assert client.get(surge).content == download.content
