"""Exercise the toolkit entry point against the API over loopback HTTP."""

import json
import socket
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from random import Random

import pytest
import requests
import uvicorn
from test_doc_tools import write_mineru_output

from toolkit_api.main import create_app
from toolkit_cli.main import main
from toolkit_engine import docmd


@pytest.fixture
def cli_server(app_state):
    app = create_app(state=app_state)
    job_starts = []

    async def observe_job_starts(scope, receive, send):
        # These POST routes report accepted jobs with a successful response.
        async def observe_response(message):
            if (
                message["type"] == "http.response.start"
                and 200 <= message["status"] < 300
            ):
                job_starts.append(scope["path"])
            await send(message)

        await app(
            scope, receive, observe_response if scope.get("method") == "POST" else send
        )

    server = uvicorn.Server(
        uvicorn.Config(
            observe_job_starts,
            http="h11",
            ws="none",
            loop="asyncio",
            lifespan="on",
            log_config=None,
            timeout_graceful_shutdown=2,
        )
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started:
                assert thread.is_alive(), "Uvicorn stopped before startup"
                assert time.monotonic() < deadline, "Uvicorn did not start"
                time.sleep(0.01)
            yield f"http://127.0.0.1:{port}", job_starts
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive(), "Uvicorn did not shut down"


def call_toolkit(monkeypatch, api_url, *args):
    monkeypatch.setattr(sys, "argv", ["toolkit", "--api-url", api_url, "call", *args])
    return main()


def test_gather_requires_confirmation(cli_server, tmp_path, monkeypatch, capsys):
    api_url, job_starts = cli_server
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    original = source / "movie.mkv"
    original.write_bytes(b"original video")
    payload = json.dumps(
        {"source": str(source), "target": str(target), "categories": ["Video"]}
    )
    args = ("POST", "/gather/start", "--json", payload)

    exit_code = call_toolkit(monkeypatch, api_url, *args)
    assert job_starts == []
    assert exit_code == 2
    assert original.read_bytes() == b"original video"
    assert not target.exists()
    capsys.readouterr()

    assert call_toolkit(monkeypatch, api_url, *args, "--yes", "--wait") == 0
    snapshot = json.loads(capsys.readouterr().out)
    assert job_starts == ["/api/gather/start"]
    assert snapshot["state"] == "done"
    assert snapshot["result"]["moved"] == [original.name]
    assert not original.exists()
    assert list(target.iterdir()) == [target / original.name]
    assert (target / original.name).read_bytes() == b"original video"


def test_upload_wait_download_saves_job_artifact(
    cli_server, tmp_path, monkeypatch, capsys
):
    api_url, job_starts = cli_server
    source = tmp_path / "notes.pdf"
    source.write_bytes(b"%PDF-1.4\nQuarterly notes\n")
    output = tmp_path / "notes.zip"
    # Use data that stays large after compression to exercise multiple download chunks.
    image = Random(0).randbytes(160 * 1024)

    def fake_run(cmd, *_args):
        uploaded = Path(cmd[cmd.index("parse") + 1])
        markdown = b"# " + uploaded.read_bytes().splitlines()[1] + b"\n"
        write_mineru_output(cmd, {"full.md": markdown, "images/figure.png": image})
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(docmd, "find_mineru", lambda: ["mineru"])
    monkeypatch.setattr(docmd, "run_mineru", fake_run)

    exit_code = call_toolkit(
        monkeypatch,
        api_url,
        "POST",
        "/doc-to-markdown",
        "--file",
        f"files={source}",
        "--wait",
        "-o",
        str(output),
    )
    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    snapshot = json.loads(captured.out)
    assert job_starts == ["/api/doc-to-markdown"]
    assert snapshot["state"] == "done"
    assert snapshot["result"]["done"] == [source.name]
    download = snapshot.pop("download")
    assert download["bytes"] == output.stat().st_size

    with requests.get(f"{api_url}/api/jobs/{snapshot['id']}", timeout=5) as response:
        response.raise_for_status()
        assert snapshot == response.json()
    artifact_id = snapshot["result"]["artifact_id"]
    with requests.get(f"{api_url}/api/artifacts/{artifact_id}", timeout=5) as response:
        response.raise_for_status()
        assert output.read_bytes() == response.content
    with zipfile.ZipFile(output) as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == {
            "notes.pdf/full.md": b"# Quarterly notes\n",
            "notes.pdf/images/figure.png": image,
        }
