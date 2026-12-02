"""Adapter transport and shared tools: controlled HTTP responses, no business fakes."""

from __future__ import annotations

import httpx2 as httpx
import pytest
from mcp.client import Client
from mcp.server.mcpserver.exceptions import ToolError

from toolkit_mcp.client import Settings, ToolkitClient
from toolkit_mcp.server import create_server


@pytest.fixture
def anyio_backend():
    return "asyncio"


def adapter(handler):
    return ToolkitClient(
        Settings(api_base_url="http://toolkit.test:9123"),
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.anyio
async def test_wrong_media_type_cannot_be_saved_as_qr_png(tmp_path):
    dest = tmp_path / "qr.png"
    endpoint = "/subs/example/qr.png"
    api = adapter(lambda _: httpx.Response(200, text="Wrong service"))
    try:
        with pytest.raises(ToolError, match="Expected image/png"):
            await api.download(endpoint, str(dest))
        assert not dest.exists()

        dest.write_bytes(b"original")
        with pytest.raises(ToolError, match="Expected image/png"):
            await api.download(endpoint, str(dest), overwrite=True)
        assert dest.read_bytes() == b"original"
    finally:
        await api.close()


@pytest.mark.anyio
async def test_redirect_not_followed():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(307, headers={"location": "http://elsewhere.test/upload"})

    api = adapter(respond)
    try:
        with pytest.raises(ToolError, match="HTTP 307"):
            await api.request("POST", "/gather/start", json={"source": "/private"})
        assert len(calls) == 1
    finally:
        await api.close()


@pytest.mark.anyio
async def test_artifact_download_preserves_existing_files_and_saves_requested_bytes(
    tmp_path,
):
    output = tmp_path / "archive.zip"
    output.write_bytes(b"existing download")
    data = b"requested artifact"
    responses = {
        "/api/jobs/j1": httpx.Response(
            200, json={"state": "done", "result": {"artifact_id": "a1"}}
        ),
        "/api/artifacts/a1": httpx.Response(200, content=data),
    }
    api = adapter(lambda request: responses[request.url.path])
    async with Client(create_server(api=api)) as client:
        with pytest.raises(ToolError, match="Output exists"):
            await api.download("/artifacts/a1", str(output))
        assert output.read_bytes() == b"existing download"
        args = {"artifact_id": "a1", "output_path": str(output)}
        refused = await client.call_tool("artifact_download", args)
        assert refused.is_error
        assert output.read_bytes() == b"existing download"
        job_result = await client.call_tool(
            "job_result", {"job_id": "j1", "output_path": str(output)}
        )
        assert job_result.is_error
        assert "Output exists" in job_result.content[0].text
        assert output.read_bytes() == b"existing download"
        downloaded = await client.call_tool(
            "artifact_download", {**args, "overwrite": True}
        )
        assert not downloaded.is_error, downloaded.content
        assert downloaded.structured_content["artifact_id"] == "a1"
        assert output.read_bytes() == data


@pytest.mark.anyio
async def test_mid_download_timeout_cleans_partial_file(tmp_path):
    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"partial bytes"
            assert destination.read_bytes() == b"original"
            raise httpx.ReadTimeout("connection stalled")

    destination = tmp_path / "output.zip"
    destination.write_bytes(b"original")
    api = adapter(lambda r: httpx.Response(200, stream=BrokenStream()))
    try:
        with pytest.raises(ToolError, match="timed out"):
            await api.download("/artifacts/a", str(destination), overwrite=True)
        assert destination.read_bytes() == b"original"
        assert not list(tmp_path.glob(".toolkit-*"))
    finally:
        await api.close()
