"""The /torrent/devices routes: choosing which BitComet takes the task."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest
import requests
from test_torrent_api import HASH, MAGNET, send, upload

from toolkit_api.devices import LOCAL_ID

SECRET = "correct-horse-battery-staple"
NAS = "192.168.1.50:19377"


@pytest.fixture
def offline_nas(monkeypatch):
    request = requests.Session.request

    def refuse_nas(session, method, url, **kwargs):
        if urlsplit(url).hostname != "127.0.0.1":
            raise requests.ConnectionError("Simulated NAS connection failure")
        return request(session, method, url, **kwargs)

    monkeypatch.setattr(requests.Session, "request", refuse_nas)


@pytest.fixture
def device_id(torrent_client, offline_nas):
    response = torrent_client.post(
        "/api/torrent/devices",
        json={"label": "NAS", "url": NAS, "username": "admin", "password": SECRET},
    )
    assert response.status_code == 200 and SECRET not in response.text
    assert response.json()["active"] != LOCAL_ID
    return response.json()["active"]


def test_a_saved_password_never_comes_back_over_the_wire(torrent_client, device_id):
    resp = torrent_client.get("/api/torrent/devices")
    assert SECRET not in resp.text
    remote = next(d for d in resp.json()["devices"] if d["id"] == device_id)
    assert not remote["is_local"] and remote["has_password"] is True
    assert "password" not in remote


def test_selection_tracks_the_active_device_until_removal(
    torrent_client, device_id, fake
):
    for selected, url in ((LOCAL_ID, fake.url), (device_id, f"http://{NAS}")):
        selected_device = torrent_client.post(f"/api/torrent/devices/{selected}/select")
        assert selected_device.json()["active"] == selected
        assert torrent_client.get("/api/torrent/status").json()["url"] == url

    body = torrent_client.delete(f"/api/torrent/devices/{device_id}").json()
    assert body["active"] == LOCAL_ID
    assert [d["id"] for d in body["devices"]] == [LOCAL_ID]
    assert torrent_client.get("/api/torrent/status").json()["url"] == fake.url


@pytest.fixture
def remote_torrent_client(torrent_client, app_state, fake):
    # The fake listens on loopback but owns its own download folder.
    app_state.torrents.client.is_local = False
    fake.save_folders = ["/volume1/downloads"]
    return torrent_client


def test_a_torrent_can_be_resolved_and_sent_to_a_remote_bitcomet(
    remote_torrent_client, fake, tmp_path
):
    wanted = tmp_path / "only-on-the-peer"
    infohash = upload(remote_torrent_client, wanted)
    assert send(remote_torrent_client, infohash).status_code == 200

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
    upload(remote_torrent_client)
    added = next(body for _, path, body in fake.calls if path == "/api/task/bt/add")
    assert added["save_folder"] == "/volume1/downloads"


def test_forgetting_another_device_keeps_a_fetching_magnet_watched(
    torrent_client, fake, tmp_path, device_id
):
    """A rebuilt manager forgets the magnets it staged, and stops disabling them."""
    torrent_client.post(f"/api/torrent/devices/{LOCAL_ID}/select")
    torrent_client.post(
        "/api/torrent/resolve",
        data={"magnet": MAGNET, "save_dir": str(tmp_path / "dl")},
    )

    assert torrent_client.delete(f"/api/torrent/devices/{device_id}").status_code == 200

    fake.publish_metadata(HASH, [("Movie.mkv", 2_000_000_000), ("RARBG.txt", 30)])
    polled = torrent_client.get(f"/api/torrent/resolve/{HASH}").json()
    assert polled["state"] == "awaiting_selection"
    (task,) = fake.tasks.values()
    assert {f["priority"] for f in task["files"]} == {"disabled"}


def test_changing_the_active_devices_address_does_reconnect_it(
    torrent_client, device_id
):
    torrent_client.patch(
        f"/api/torrent/devices/{device_id}", json={"url": "192.168.1.51"}
    ).raise_for_status()
    status = torrent_client.get("/api/torrent/status").json()
    assert status["url"] == "http://192.168.1.51:19377"
