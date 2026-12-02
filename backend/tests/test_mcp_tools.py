"""MCP parameter forwarding and side-effect metadata over a captured transport."""

from __future__ import annotations

import asyncio
import json
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs

import httpx2 as httpx
import pytest
from mcp import Client
from mcp.server import MCPServer

from toolkit_mcp.client import Settings, ToolkitClient
from toolkit_mcp.tools import register_tools

# Cover translations and defaults, plus routes that could otherwise run a
# different operation or send the wrong files.
CASES = [
    (
        "magnet_manual_start",
        {"urls": ["https://example.test/2"]},
        "POST",
        "/magnet/manual",
        {"urls": ["https://example.test/2"]},
    ),
    (
        "remux_start",
        {
            "selected": ["/videos/a.mkv"],
            "out_folder": "/output",
            "include_video": False,
            "video_index": 2,
            "multi_audio": True,
            "audio_value": "0,2",
            "include_subtitle": False,
            "subtitle_index": 3,
            "sub_lang": "eng",
            "use_external_sub": True,
            "external_sub_map": {"/videos/a.mkv": "/subs/a.srt"},
            "max_workers": 2,
        },
        "POST",
        "/remux/start",
        {
            "selected": ["/videos/a.mkv"],
            "out_folder": "/output",
            "include_video": False,
            "video_index": 2,
            "multi_audio": True,
            "audio_value": "0,2",
            "include_subtitle": False,
            "subtitle_index": 3,
            "sub_lang": "eng",
            "use_external_sub": True,
            "external_sub_map": {"/videos/a.mkv": "/subs/a.srt"},
            "max_workers": 2,
        },
    ),
    (
        "torrent_device_update",
        {"device_id": "device_1", "password": "new"},
        "PATCH",
        "/torrent/devices/device_1",
        {"label": "", "url": "", "username": "", "password": "new"},
    ),
    (
        "torrent_device_test",
        {"url": "http://device:8080", "device_id": "device_1"},
        "POST",
        "/torrent/devices/test",
        {"url": "http://device:8080", "username": "", "password": "", "id": "device_1"},
    ),
    (
        "torrent_send",
        {"infohash": "abc123", "selected": [0, 4]},
        "POST",
        "/torrent",
        {"infohash": "abc123", "selected": [0, 4]},
    ),
    (
        "photos_dry_run",
        {"source": "/source.photoslibrary", "dest": "/dest.photoslibrary"},
        "POST",
        "/photofilter/dry-run",
        {
            "source": "/source.photoslibrary",
            "dest": "/dest.photoslibrary",
            "rules": None,
        },
    ),
    (
        "photos_run",
        {"source": "/source.photoslibrary", "dest": "/dest.photoslibrary", "rules": ""},
        "POST",
        "/photofilter/run",
        {"source": "/source.photoslibrary", "dest": "/dest.photoslibrary", "rules": ""},
    ),
    (
        "dependencies_scan",
        {"folder": "/repo"},
        "POST",
        "/deps/scan",
        {"folder": "/repo"},
    ),
    (
        "dependencies_apply_start",
        {"folder": "/repo"},
        "POST",
        "/deps/apply/start",
        {"folder": "/repo", "commit": False, "message": None},
    ),
    (
        "dependencies_apply_start",
        {"folder": "/isolated", "commit": True, "message": "test commit"},
        "POST",
        "/deps/apply/start",
        {"folder": "/isolated", "commit": True, "message": "test commit"},
    ),
    ("subscription_history", {}, "GET", "/subs/history", None),
    (
        "subscription_render",
        {"sub_id": "sub_1", "target": "clash"},
        "GET",
        "/subs/sub_1/render?target=clash",
        None,
    ),
]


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
    "name,args,method,path,payload",
    CASES,
    ids=[
        name + ("_with_commit" if args.get("commit") else "")
        for name, args, *_ in CASES
    ],
)
def test_every_json_http_mapping(name, args, method, path, payload):
    requests = []
    reply = (
        [{"id": "sub_1"}]
        if name == "subscription_history"
        else {
            "from_backend": True,
            "job_id": "j123",
            "scan_id": "s123",
            "artifact_id": "a123",
        }
    )

    def handler(request):
        requests.append(request)
        if name == "subscription_render":
            return httpx.Response(
                200, text="proxies: []\n", headers={"content-type": "text/yaml"}
            )
        return httpx.Response(200, json=reply)

    async def call(client):
        result = await client.call_tool(name, args)
        assert not result.is_error, result.content
        if name == "subscription_history":
            assert result.structured_content == {"subscriptions": reply}
        elif name == "subscription_render":
            assert result.structured_content["text"] == "proxies: []\n"
        else:
            assert result.structured_content == reply

    run_with_transport(handler, call)
    assert len(requests) == 1
    request = requests[0]
    assert request.method == method
    assert str(request.url) == "http://backend:9876/api" + path
    assert (json.loads(request.content) if request.content else None) == payload


@pytest.mark.parametrize(
    "name,route,field",
    [
        ("torrent_resolve", "/torrent/resolve", "file"),
        ("doc_to_markdown_start", "/doc-to-markdown", "files"),
    ],
)
def test_every_file_http_mapping(name, route, field, tmp_path):
    source = tmp_path / "测试 input.png"
    source.write_bytes(b"uploaded-content")
    requests = []
    if name == "torrent_resolve":
        args = {"torrent_file": str(source), "save_dir": "/remote/downloads"}
        expected = {"save_dir": "/remote/downloads"}
    else:
        args = {
            "files": [source.as_uri()],
            "tier": "basic",
            "ocr_mode": "ocr",
            "image_analysis": False,
        }
        expected = {"tier": "basic", "ocr_mode": "ocr", "image_analysis": "false"}

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"job_id": "j1", "infohash": "abc"})

    async def call(client):
        result = await client.call_tool(name, args)
        assert not result.is_error, result.content
        assert result.structured_content == {"job_id": "j1", "infohash": "abc"}

    run_with_transport(handler, call)
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "http://backend:9876/api" + route
    assert request.method == "POST"
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: "
        + request.headers["content-type"].encode()
        + b"\r\n\r\n"
        + request.content
    )
    parts = list(message.iter_parts())
    files = [part for part in parts if part.get_filename()]
    assert len(files) == 1
    assert files[0].get_param("name", header="content-disposition") == field
    assert files[0].get_payload(decode=True) == b"uploaded-content"
    fields = {
        part.get_param("name", header="content-disposition"): part.get_payload(
            decode=True
        ).decode()
        for part in parts
        if not part.get_filename()
    }
    assert fields == expected


def test_torrent_magnet_form_without_upload():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"infohash": "abc"})

    async def call(client):
        result = await client.call_tool(
            "torrent_resolve",
            {"magnet": "magnet:?xt=urn:btih:abc", "save_dir": "/remote"},
        )
        assert not result.is_error
        assert result.structured_content == {"infohash": "abc"}

    run_with_transport(handler, call)
    assert len(requests) == 1
    assert parse_qs(requests[0].content.decode()) == {
        "magnet": ["magnet:?xt=urn:btih:abc"],
        "save_dir": ["/remote"],
    }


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


@pytest.mark.parametrize(
    "name,args",
    [
        ("torrent_resolve", {}),
        ("torrent_resolve", {"magnet": "magnet:x", "torrent_file": "/tmp/x"}),
        ("torrent_device_delete", {"device_id": "../other"}),
    ],
)
def test_parameter_validation_before_http(name, args):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={})

    async def call(client):
        result = await client.call_tool(name, args)
        assert result.is_error

    run_with_transport(handler, call)
    assert requests == []
