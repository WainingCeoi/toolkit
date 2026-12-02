"""MCP parameter forwarding and side-effect metadata over a captured transport."""

from __future__ import annotations

import asyncio
import json

import httpx2 as httpx
import pytest
from mcp import Client
from mcp.server import MCPServer

from toolkit_mcp.client import Settings, ToolkitClient
from toolkit_mcp.tools import register_tools


def run_with_transport(handler, action):
    async def run():
        api = ToolkitClient(
            Settings(api_base_url="http://backend:9876"),
            transport=httpx.MockTransport(handler),
        )
        server = MCPServer("mapping-test", log_level="ERROR")
        register_tools(server, api)
        try:
            async with Client(server) as client:
                return await action(client)
        finally:
            await api.close()

    return asyncio.run(run())


@pytest.mark.parametrize(
    "name,args,path,payload",
    [
        (
            "torrent_send",
            {"infohash": "abc", "selected": [0, 4]},
            "/torrent",
            {"infohash": "abc", "selected": [0, 4]},
        ),
        (
            "photos_dry_run",
            {"source": "/photos", "dest": "/copy"},
            "/photofilter/dry-run",
            {"source": "/photos", "dest": "/copy", "rules": None},
        ),
        ("dependencies_scan", {"folder": "/repo"}, "/deps/scan", {"folder": "/repo"}),
        (
            "dependencies_apply_start",
            {"folder": "/repo"},
            "/deps/apply/start",
            {"folder": "/repo", "commit": False, "message": None},
        ),
    ],
    ids=[
        "torrent_send",
        "photos_dry_run",
        "dependencies_scan",
        "dependencies_apply_start",
    ],
)
def test_every_json_http_mapping(name, args, path, payload):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"job_id": "job"})

    async def call(client):
        result = await client.call_tool(name, args)
        assert not result.is_error, result.content

    run_with_transport(handler, call)
    (request,) = requests
    assert (request.method, request.url.path, json.loads(request.content)) == (
        "POST",
        "/api" + path,
        payload,
    )


def test_tool_side_effect_annotations():
    async def inspect(client):
        listing = await client.list_tools()
        tools = {tool.name: tool for tool in listing.tools}
        for name in (
            "torrent_status",
            "torrent_device_test",
            "torrent_resolve_status",
            "purge_scan",
            "dependencies_scan",
            "photos_dry_run",
        ):
            assert tools[name].annotations.read_only_hint is False
        for name in (
            "purge_delete",
            "gather_start",
            "photos_run",
            "dependencies_apply_start",
            "remux_start",
            "subscription_delete",
        ):
            assert tools[name].annotations.destructive_hint is True
        assert tools["magnet_dedupe"].annotations.read_only_hint is True

    run_with_transport(lambda _: httpx.Response(200, json={}), inspect)


def test_device_path_traversal_is_rejected_before_http():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={})

    async def call(client):
        result = await client.call_tool(
            "torrent_device_delete", {"device_id": "../other"}
        )
        assert result.is_error

    run_with_transport(handler, call)
    assert requests == []
