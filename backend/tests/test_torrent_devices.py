"""The /torrent/devices routes: choosing which BitComet takes the task."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest
import requests
from fastapi.testclient import TestClient

from toolkit_api.devices import LOCAL_ID
from toolkit_api.main import create_app
from toolkit_api.torrents import TorrentManager
from toolkit_engine.bitcomet import BitCometClient

SECRET = "correct-horse-battery-staple"


@pytest.fixture
def bitcomet_save_folders():
    return ["/volume1/downloads"]


@pytest.fixture
def local_is_the_fake(fake, tmp_path, monkeypatch):
    from toolkit_api import state as state_module
    from toolkit_engine import bitcomet

    monkeypatch.setattr(state_module, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        bitcomet.BitCometClient,
        "from_config",
        classmethod(
            lambda cls, path=None, timeout=10.0, *, device_id_file: cls(
                base_url=fake.url,
                username=fake.username,
                password=fake.password,
                timeout=timeout,
                device_id_file=device_id_file,
            )
        ),
    )


@pytest.fixture
def client(app_state, local_is_the_fake, tmp_path):
    """An app whose local BitComet is the fake, so switching AWAY is visible."""
    from toolkit_api.state import build_torrent_manager

    app_state.torrents = build_torrent_manager(app_state.devices.active())
    with TestClient(create_app(state=app_state)) as test_client:
        yield test_client


@pytest.fixture
def offline_nas(monkeypatch):
    request = requests.Session.request

    def refuse_nas(session, method, url, **kwargs):
        if urlsplit(url).hostname == "192.168.1.50":
            raise requests.ConnectionError("Simulated NAS connection failure")
        return request(session, method, url, **kwargs)

    monkeypatch.setattr(requests.Session, "request", refuse_nas)


def add(client, url, label="NAS", username="admin", password=SECRET):
    return client.post(
        "/api/torrent/devices",
        json={"label": label, "url": url, "username": username, "password": password},
    )


def test_a_saved_password_never_comes_back_over_the_wire(client):
    add(client, "192.168.1.50:19377")
    resp = client.get("/api/torrent/devices")
    assert SECRET not in resp.text
    remote = [d for d in resp.json()["devices"] if not d["is_local"]][0]
    assert remote["has_password"] is True
    assert "password" not in remote


def test_removing_the_active_device_returns_the_tool_to_this_mac(client, fake):
    device_id = add(client, "192.168.1.50:19377").json()["active"]
    body = client.delete(f"/api/torrent/devices/{device_id}").json()
    assert body["active"] == LOCAL_ID
    assert [d["id"] for d in body["devices"]] == [LOCAL_ID]
    assert client.get("/api/torrent/status").json()["url"] == fake.url


def test_selecting_switches_the_tool_and_back_again(client, fake, offline_nas):
    device_id = add(client, "192.168.1.50:19377").json()["active"]

    back = client.post(f"/api/torrent/devices/{LOCAL_ID}/select").json()
    assert back["active"] == LOCAL_ID
    assert client.get("/api/torrent/status").json()["url"] == fake.url

    again = client.post(f"/api/torrent/devices/{device_id}/select").json()
    assert again["active"] == device_id
    assert (
        client.get("/api/torrent/status").json()["url"] == "http://192.168.1.50:19377"
    )


@pytest.fixture
def remote_torrent_client(app_state, fake, tmp_path, device_id_file):
    remote_client = BitCometClient(
        base_url=fake.url,
        username=fake.username,
        password=fake.password,
        device_id_file=device_id_file,
    )
    # The fake binds loopback only, so mark it remote by hand.
    remote_client.is_local = False
    app_state.torrents = TorrentManager(remote_client, download_dir=tmp_path)

    with TestClient(create_app(state=app_state)) as test_client:
        yield test_client


def resolve_remote_torrent(client, save_dir=None):
    from test_torrent_api import sample_torrent

    return client.post(
        "/api/torrent/resolve",
        files={
            "file": ("Example.torrent", sample_torrent(), "application/x-bittorrent")
        },
        data={"save_dir": save_dir} if save_dir else None,
    )


def test_a_torrent_can_be_resolved_and_sent_to_a_remote_bitcomet(
    remote_torrent_client, fake, tmp_path
):
    wanted = tmp_path / "only-on-the-peer"
    resolved = resolve_remote_torrent(remote_torrent_client, str(wanted)).json()
    assert resolved["ready"] is True
    sent = remote_torrent_client.post(
        "/api/torrent",
        json={"infohash": resolved["infohash"], "selected": [1]},
    )
    assert sent.status_code == 200

    task = next(iter(fake.tasks.values()))
    assert task["status"] == "running"
    assert [f["priority"] for f in task["files"]] == ["normal", "disabled", "disabled"]
    added = next(body for _, path, body in fake.calls if path == "/api/task/bt/add")
    assert added["save_folder"] == str(wanted)
    assert str(wanted) in fake.save_folders
    assert not wanted.exists()


def test_a_remote_add_with_no_folder_falls_back_to_the_peers_own(
    remote_torrent_client, fake
):
    resp = resolve_remote_torrent(remote_torrent_client)
    assert resp.status_code == 200
    added = next(body for _, path, body in fake.calls if path == "/api/task/bt/add")
    assert added["save_folder"] == "/volume1/downloads"


def test_forgetting_another_device_keeps_a_fetching_magnet_watched(
    client, fake, tmp_path
):
    """A rebuilt manager forgets the magnets it staged, and stops disabling them."""
    from test_torrent_api import HASH, MAGNET

    spare = add(client, "192.168.1.50:19377", label="Spare").json()["active"]
    client.post(f"/api/torrent/devices/{LOCAL_ID}/select")
    client.post(
        "/api/torrent/resolve",
        data={"magnet": MAGNET, "save_dir": str(tmp_path / "dl")},
    )

    assert client.delete(f"/api/torrent/devices/{spare}").status_code == 200

    fake.publish_metadata(HASH, [("Movie.mkv", 2_000_000_000), ("RARBG.txt", 30)])
    polled = client.get(f"/api/torrent/resolve/{HASH}").json()
    assert polled["state"] == "awaiting_selection"
    (task,) = fake.tasks.values()
    assert {f["priority"] for f in task["files"]} == {"disabled"}


def test_changing_the_active_devices_address_does_reconnect_it(client, app_state):
    device_id = add(client, "192.168.1.50:19377").json()["active"]

    client.patch(f"/api/torrent/devices/{device_id}", json={"url": "192.168.1.51"})
    assert app_state.torrents.client.base_url == "http://192.168.1.51:19377"
