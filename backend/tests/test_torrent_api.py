"""Torrent Downloader: the resolve -> review -> send handover, and its edges."""

from __future__ import annotations

from fake_bitcomet import bencode

from toolkit_engine.torrent import parse_torrent

HASH = "c9e15763f722f23e98a29decdfae341b98d53056"
MAGNET = f"magnet:?xt=urn:btih:{HASH}&dn=Example.Release"


def sample_torrent():
    return bencode(
        {
            b"info": {
                b"name": b"Example.Release",
                b"piece length": 262144,
                b"pieces": b"\x00" * 20,
                b"files": [
                    {b"length": 2_000_000_000, b"path": [b"Movie.mkv"]},
                    {b"length": 45_000, b"path": [b"Movie.chi.srt"]},
                    {b"length": 30, b"path": [b"RARBG.txt"]},
                ],
            }
        }
    )


def upload(client, save_dir=None):
    response = client.post(
        "/api/torrent/resolve",
        files={
            "file": ("Example.torrent", sample_torrent(), "application/x-bittorrent")
        },
        data={"save_dir": str(save_dir)} if save_dir else None,
    )
    assert response.status_code == 200, response.text
    assert response.json()["ready"] is True
    return response.json()["infohash"]


def send(client, infohash, selected=(1,)):
    return client.post(
        "/api/torrent",
        json={"infohash": infohash, "selected": list(selected)},
    )


def test_resolving_twice_stages_one_stopped_task_in_the_chosen_folder(
    torrent_client, fake, tmp_path
):
    folder = tmp_path / "Films"
    first = upload(torrent_client, folder)
    (task,) = fake.tasks.values()
    assert task["status"] == "stopped"
    assert upload(torrent_client, folder) == first
    assert len(fake.tasks) == 1
    assert str(folder) in fake.save_folders
    [add] = [body for _, path, body in fake.calls if path == "/api/task/bt/add"]
    assert add["save_folder"] == str(folder)


def test_review_and_discard_leave_an_existing_magnet_untouched(torrent_client, fake):
    fake.add_task("Someone Else's", [("Movie.mkv", 10), ("Extra.nfo", 5)], HASH)
    resolved = torrent_client.post(
        "/api/torrent/resolve", data={"magnet": MAGNET}
    ).json()
    assert resolved["state"] == "awaiting_selection"

    assert torrent_client.get(f"/api/torrent/resolve/{HASH}").status_code == 200
    (task,) = fake.tasks.values()
    assert {f["priority"] for f in task["files"]} == {"normal"}
    # Discard a fresh resolve before any metadata poll can clear the watch.
    torrent_client.post(
        "/api/torrent/resolve", data={"magnet": MAGNET}
    ).raise_for_status()
    assert torrent_client.delete(f"/api/torrent/{HASH}").status_code == 200
    assert list(fake.tasks.values()) == [task]
    assert fake.deleted == []


def test_send_applies_both_directions_of_the_tick_list(torrent_client, fake, app_state):
    infohash = upload(torrent_client)
    engine = app_state.torrents.client
    assert engine.task_list()[0]["selected_size"] == 2_000_045_030

    started = send(torrent_client, infohash, selected=(1,))
    assert started.status_code == 200
    (task,) = fake.tasks.values()
    assert started.json()["task_id"] == task["task_id"]
    assert task["status"] == "running"
    assert [f["priority"] for f in task["files"]] == ["normal", "disabled", "disabled"]
    assert engine.task_list()[0]["selected_size"] == 2_000_000_000

    assert send(torrent_client, infohash, selected=(1, 3)).status_code == 200
    assert [f["priority"] for f in task["files"]] == ["normal", "disabled", "normal"]
    assert engine.task_list()[0]["selected_size"] == 2_000_000_030


def test_a_magnet_resolves_reviews_and_sends_end_to_end(torrent_client, fake):
    fake.publish_metadata(HASH, [("Movie.mkv", 2_000_000_000), ("RARBG.txt", 30)])
    assert (
        torrent_client.post("/api/torrent/resolve", data={"magnet": MAGNET}).json()[
            "state"
        ]
        == "awaiting_metadata"
    )
    (task,) = fake.tasks.values()
    assert task["status"] == "running"

    polled = torrent_client.get(f"/api/torrent/resolve/{HASH}").json()
    assert polled["state"] == "awaiting_selection"
    assert [(f["index"], f["path"]) for f in polled["files"]] == [
        (1, "Movie.mkv"),
        (2, "RARBG.txt"),
    ]
    # BitComet has no metadata-only mode; disabling every file is the pause.
    assert [f["priority"] for f in task["files"]] == ["disabled", "disabled"]

    assert send(torrent_client, HASH, selected=(1,)).status_code == 200
    assert [f["priority"] for f in task["files"]] == ["normal", "disabled"]
    assert task["status"] == "running"


def test_discard_removes_the_staged_task_from_bitcomet(torrent_client, fake):
    infohash = upload(torrent_client)
    (task_id,) = fake.tasks
    assert torrent_client.delete(f"/api/torrent/{infohash}").status_code == 200
    assert fake.tasks == {}
    assert fake.deleted == [(task_id, False)]


def test_discard_leaves_a_torrent_bitcomet_already_had_alone(torrent_client, fake):
    infohash = parse_torrent(sample_torrent()).infohash
    fake.add_task("Seeding Already", [("Movie.mkv", 10)], infohash)
    assert upload(torrent_client) == infohash
    assert torrent_client.delete(f"/api/torrent/{infohash}").status_code == 200
    assert len(fake.tasks) == 1
    assert fake.deleted == []
