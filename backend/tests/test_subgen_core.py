"""subgen.core node parsing, render targets, and the store."""

from __future__ import annotations

import base64
import json

import pytest
import yaml

from subgen import core
from subgen.db import Store


def _vmess_link(**over):
    data = {
        "v": "2",
        "ps": "node-a",
        "add": "host.example.com",
        "port": "443",
        "id": "uuid-aaaa",
        "net": "ws",
        "path": "/ws",
        "host": "host.example.com",
        "tls": "tls",
    }
    data.update(over)
    return "vmess://" + base64.b64encode(json.dumps(data).encode()).decode()


def _decode_vmess(raw_sub):
    line = base64.b64decode(raw_sub).decode().strip()
    return json.loads(base64.b64decode(line[len("vmess://") :]).decode())


# --- round-trips (parse -> render -> parse) ---


def test_vmess_roundtrip_carries_allow_insecure():
    node = core.parse_node_links(_vmess_link(allowInsecure="1"))["nodes"][0]
    assert node["allow_insecure"] is True
    reparsed = _decode_vmess(core.render_raw_subscription([node]))
    assert reparsed.get("allowInsecure") == "1"


def test_vless_reality_renders_reality_opts_in_clash():
    link = (
        "vless://uuid-1@example.com:443?security=reality&pbk=PUBKEY&sid=ab12"
        "&sni=www.apple.com&type=tcp#reality-node"
    )
    nodes = core.parse_node_links(link)["nodes"]
    proxy = yaml.safe_load(core.render_clash_subscription(nodes))["proxies"][0]
    assert proxy["reality-opts"] == {"public-key": "PUBKEY", "short-id": "ab12"}
    # reality nodes authenticate by key, so no skip-cert-verify.
    assert "skip-cert-verify" not in proxy


def test_trojan_renders_to_all_three_targets():
    nodes = core.parse_node_links("trojan://pw@h.example.com:443?sni=h.example.com#T")[
        "nodes"
    ]
    raw = base64.b64decode(core.render_raw_subscription(nodes)).decode()
    assert raw.startswith("trojan://")
    clash = yaml.safe_load(core.render_clash_subscription(nodes))
    proxy = clash["proxies"][0]
    assert (proxy["type"], proxy["server"], proxy["password"]) == (
        "trojan",
        "h.example.com",
        "pw",
    )
    surge, _, _ = core.render_subscription("surge", nodes, "")
    assert "trojan, h.example.com, 443, password=pw" in surge


def test_expand_nodes_crosses_every_node_with_every_endpoint():
    nodes = core.parse_node_links(
        "\n".join([_vmess_link(), _vmess_link(ps="b", id="uuid-bbbb")])
    )["nodes"]
    eps = core.parse_preferred_endpoints("1.1.1.1#EP1, 2.2.2.2#EP2")["endpoints"]
    expanded = core.expand_nodes(nodes, eps, {"name_prefix": ""})
    assert len(expanded["nodes"]) == 4  # 2 nodes x 2 endpoints
    assert {(n["uuid"], n["server"]) for n in expanded["nodes"]} == {
        ("uuid-aaaa", "1.1.1.1"),
        ("uuid-bbbb", "1.1.1.1"),
        ("uuid-aaaa", "2.2.2.2"),
        ("uuid-bbbb", "2.2.2.2"),
    }


# --- store ---


@pytest.fixture
def memory_store():
    store = Store(":memory:")
    yield store
    store.close()


def test_save_subscription_returns_existing_id_on_hash_conflict(memory_store):
    common = dict(
        source_hash="dup",
        payload="{}",
        name_prefix="",
        keep_original_host=True,
        node_count=0,
        created_at="2026-01-01",
    )
    first = memory_store.save_subscription(id="first", **common)
    second = memory_store.save_subscription(id="second", **common)
    assert first == "first"
    assert second == "first"
