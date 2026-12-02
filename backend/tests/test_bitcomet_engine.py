"""BitComet engine: the login envelope, the transport, and the API's quirks."""

from __future__ import annotations

import base64
import json
import threading
import time
import uuid

import pytest
import requests
from fake_bitcomet import (
    HEADER_LEN,
    MAC_LEN,
    authentication_matches,
    make_torrent,
)

from toolkit_engine.bitcomet import (
    PROBE_TIMEOUT,
    BitCometClient,
    BitCometError,
    Credentials,
    encrypt,
    login_payload,
    read_credentials,
)

SAMPLE_FILES = [
    ("Movie.2024.1080p.mkv", 4_000_000),
    ("Sample/sample.mkv", 100_000),
    ("Movie.2024.chi.srt", 45_000),
    ("RARBG.txt", 1_000),
]


# --- LOGIN ENVELOPE ---
def test_login_envelope_has_the_documented_byte_layout():
    client_id = str(uuid.uuid4())
    plaintext = json.dumps({"username": "a", "password": "b"})
    raw = base64.b64decode(encrypt(plaintext, client_id))

    assert raw[0:2] == b"\x03\x01"
    pad = 16 - len(plaintext.encode()) % 16
    assert len(raw) == HEADER_LEN + len(plaintext) + pad + MAC_LEN
    # The AES salt and the HMAC salt must be independently random.
    assert raw[2:10] != raw[10:18]
    assert len(raw[18:HEADER_LEN]) == 16


def test_login_envelope_pads_by_utf8_length_not_utf16():
    client_id = str(uuid.uuid4())
    plaintext = json.dumps(
        {"username": "你好", "password": "pässwörd"}, ensure_ascii=False
    )
    assert authentication_matches(encrypt(plaintext, client_id), client_id, plaintext)


def test_login_payload_sends_the_key_in_the_clear_beside_the_ciphertext():
    first, second = login_payload("u", "p"), login_payload("u", "p")

    assert first["client_id"] != second["client_id"]
    expected = json.dumps({"username": "u", "password": "p"})
    assert authentication_matches(first["authentication"], first["client_id"], expected)


# --- CREDENTIALS ---
def write_config(tmp_path, username="webui", password="s3cret", port="19377"):
    path = tmp_path / "BitComet.xml"
    path.write_text(
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        "<BitComet><Settings>"
        "<EnableWebInterface>true</EnableWebInterface>"
        f"<WebInterfaceUsername>{username}</WebInterfaceUsername>"
        f"<WebInterfacePassword>{password}</WebInterfacePassword>"
        f"<WebInterfacePort>{port}</WebInterfacePort>"
        "</Settings></BitComet>"
    )
    return path


def test_read_credentials_reads_bitcomets_own_config(tmp_path):
    creds = read_credentials(write_config(tmp_path))
    assert creds == Credentials(username="webui", password="s3cret", port=19377)
    assert creds.base_url == "http://127.0.0.1:19377"


def test_read_credentials_falls_back_to_the_default_port(tmp_path):
    creds = read_credentials(write_config(tmp_path, port="not-a-port"))
    assert creds.port == 19377


@pytest.mark.parametrize(
    ("config", "detail"),
    [
        ("missing", "not readable"),
        ("unset", "Remote Access"),
        ("invalid", "not valid XML"),
    ],
    ids=["missing", "unset", "invalid"],
)
def test_read_credentials_reports_an_unusable_config(tmp_path, config, detail):
    path = tmp_path / "BitComet.xml"
    if config == "unset":
        write_config(tmp_path, password="")
    elif config == "invalid":
        path.write_text("<BitComet><Settings>")
    with pytest.raises(BitCometError, match=detail):
        read_credentials(path)


# --- TRANSPORT ---
@pytest.fixture
def client(fake):
    api = BitCometClient(
        base_url=fake.url, username=fake.username, password=fake.password
    )
    try:
        yield api
    finally:
        api.close()


def test_client_never_routes_loopback_through_a_proxy():
    api = BitCometClient(base_url="http://127.0.0.1:19377", username="u", password="p")
    try:
        assert api._session.trust_env is False
    finally:
        api.close()


@pytest.mark.parametrize(
    ("status", "detail"),
    [(200, "non-JSON"), (503, "HTTP 503"), (None, "not reachable")],
    ids=["non-json", "http-error", "unreachable"],
)
def test_transport_failure_becomes_an_error_or_unavailable_probe(
    monkeypatch, refusing_loopback_url, status, detail
):
    class FailedResponse:
        status_code = status

        def raise_for_status(self):
            if self.status_code == 503:
                raise requests.HTTPError("503 Server Error")

        def json(self):
            assert self.status_code == 200, "json() must not run on a 5xx"
            raise ValueError("invalid JSON")

    api = BitCometClient(
        base_url=refusing_loopback_url, username="u", password="p", timeout=0.5
    )
    try:
        if status is not None:
            monkeypatch.setattr(
                api._session, "request", lambda *a, **k: FailedResponse()
            )
        with pytest.raises(BitCometError, match=detail):
            api.task_list()
        assert api.probe_folders() == (None, [])
    finally:
        api.close()


# --- AUTH LIFECYCLE ---
def test_login_is_lazy_and_the_token_is_reused(fake, client):
    assert fake.logins == 0  # construction alone must not touch the network

    client.task_list()
    client.task_list()
    assert fake.logins == 1


def test_a_401_triggers_exactly_one_silent_reauth(fake, client):
    client.task_list()
    fake.revoke_tokens()  # BitComet restarted; the cached token is dead

    assert client.task_list() == []
    assert fake.logins == 2


def test_reauth_is_attempted_only_once_before_giving_up(fake, client):
    client.task_list()
    fake.reject_every_token = True

    with pytest.raises(BitCometError):
        client.task_list()
    assert fake.logins == 2


def test_threads_starting_together_share_one_handshake(fake, client):
    """A send window puts ten calls on one tokenless client at the same moment."""
    ready = threading.Barrier(10)
    failures: list[BaseException] = []

    def call():
        try:
            ready.wait(10.0)
            client.task_list()
        except BaseException as exc:  # noqa: BLE001 - reported by the assertion below
            failures.append(exc)

    threads = [threading.Thread(target=call) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15.0)

    assert not failures
    assert fake.logins == 1


# --- TASK IDS ---
def test_task_ids_go_out_as_strings(fake, client):
    task_id = int(fake.add_task("A", SAMPLE_FILES))

    client.action(task_id, "start")
    client.set_priority(task_id, [1], "high")
    client.delete([task_id], delete_files=False)

    assert fake.deleted == [(str(task_id), False)]


def test_task_list_hands_back_string_ids(fake, client):
    seeded = fake.add_task("A", SAMPLE_FILES)
    (task,) = client.task_list()

    assert task["task_id"] == seeded
    client.action([task["task_id"]], "stop")
    assert fake.tasks[seeded]["status"] == "stopped"


def test_add_returns_a_string_task_id_despite_the_lowercase_ok(
    fake, client, save_folder
):
    result = client.add_torrent(make_torrent(SAMPLE_FILES), save_folder)

    assert isinstance(result["task_id"], str)
    assert fake.tasks[result["task_id"]]["status"] == "stopped"


def test_add_magnets_sends_a_newline_delimited_batch(fake, client, save_folder):
    links = [f"magnet:?xt=urn:btih:{'a' * 40}", f"magnet:?xt=urn:btih:{'b' * 40}"]
    client.add_magnets(links, save_folder, start_later=False)

    assert {t["task_guid"] for t in fake.tasks.values()} == {
        f"bt_{'a' * 40}",
        f"bt_{'b' * 40}",
    }
    (sent,) = [p for _m, path, p in fake.calls if path.endswith("links/add")]
    assert sent["torrent_links"] == "\n".join(links)


# --- FILE INDEXES ---
def test_files_are_reported_with_this_repos_1_based_indexes(fake, client):
    task_id = fake.add_task("A", SAMPLE_FILES)
    files = client.files(task_id)

    assert [f["index"] for f in files] == [1, 2, 3, 4]
    assert files[0]["name"] == "Movie.2024.1080p.mkv"


def test_set_priority_translates_down_to_0_based_indexes(fake, client):
    task_id = fake.add_task("A", SAMPLE_FILES)
    client.set_priority(task_id, [1, 4], "high")

    (payload,) = [p for _m, path, p in fake.calls if path.endswith("set_priority")]
    assert payload["file_indexes"] == [0, 3]
    assert [f["priority"] for f in fake.tasks[task_id]["files"]] == [
        "high",
        "normal",
        "normal",
        "high",
    ]


# --- SAVE FOLDER ---
def test_ensure_save_folder_registers_an_unknown_folder(fake, client, tmp_path):
    folder = tmp_path / "Torrents"
    assert client.ensure_save_folder(folder) == str(folder)

    assert str(folder) in fake.save_folders
    assert folder.is_dir()  # BitComet will not register a missing directory
    client.add_torrent(make_torrent(SAMPLE_FILES), folder)


def test_a_relative_local_save_folder_is_refused(fake, client, tmp_path, monkeypatch):
    # "Save to" is a free-text box; a bare name would land in the backend's cwd.
    monkeypatch.chdir(tmp_path)
    with pytest.raises(BitCometError, match="full path"):
        client.ensure_save_folder("Torrents")

    assert not (tmp_path / "Torrents").exists()
    assert not any(path.endswith("directories/add") for _m, path, _p in fake.calls)


def test_ensure_save_folder_does_not_re_register_a_known_one(fake, client, save_folder):
    wanted = f"{save_folder}/"
    assert client.ensure_save_folder(wanted) == str(save_folder)

    # For a LAN peer, the trailing slash survives local path handling.
    client.is_local = False
    assert client.ensure_save_folder(wanted) == wanted

    assert fake.save_folders == [str(save_folder)]
    assert not any(path.endswith("directories/add") for _m, path, _p in fake.calls)


# --- CONTROL ---
def test_starting_an_already_running_task_is_not_an_error(fake, client):
    task_id = fake.add_task("A", SAMPLE_FILES)
    client.action([task_id], "start")

    client.action([task_id], "start")
    assert fake.tasks[task_id]["status"] == "running"


def test_delete_files_selects_delete_all(fake, client):
    keep, wipe = fake.add_task("A", SAMPLE_FILES), fake.add_task("B", SAMPLE_FILES)

    client.delete([keep], delete_files=False)
    client.delete([wipe], delete_files=True)

    assert fake.deleted == [(keep, False), (wipe, True)]
    assert fake.tasks == {}


def test_the_size_cap_is_read_from_bitcomet_not_hardcoded(fake, client, save_folder):
    fake.torrent_max_size = 4096

    with pytest.raises(BitCometError, match="at most 4096"):
        client.add_torrent(b"x" * 5000, save_folder)
    assert not any(path.endswith("bt/add") for _m, path, _p in fake.calls)


# --- TIMEOUTS ---
def test_a_probe_racing_a_slow_login_keeps_its_own_budget(client):
    """Waiting for another thread's handshake must not outlast the probe's budget."""
    logging_in, release = threading.Event(), threading.Event()
    request = client._session.request

    def wrapped(*args, **kwargs):
        if threading.current_thread() is not threading.main_thread():
            logging_in.set()
            release.wait(5.0)
        return request(*args, **kwargs)

    client._session.request = wrapped
    thread = threading.Thread(target=client.task_list)
    thread.start()
    try:
        assert logging_in.wait(5.0)
        started = time.monotonic()
        answer = client.probe_folders()
        elapsed = time.monotonic() - started
    finally:
        release.set()
        thread.join(10.0)

    assert elapsed < PROBE_TIMEOUT + 1.0, (
        f"probe spent {elapsed:.1f}s on another thread's login"
    )
    assert answer == (None, [])  # it gave up on the lock before it could connect


def test_a_401_retry_racing_a_slow_login_keeps_its_own_budget(fake, client):
    """Dropping a stale token takes the handshake lock too, so it needs that bound."""
    client.task_list()  # cache the token the probe below will present
    fake.revoke_tokens()  # BitComet restarted; that token now 401s
    holding, release = threading.Event(), threading.Event()

    def hold_the_handshake():
        client._login_lock.acquire()
        holding.set()
        release.wait(5.0)
        client._login_lock.release()

    thread = threading.Thread(target=hold_the_handshake)
    thread.start()
    try:
        assert holding.wait(5.0)
        started = time.monotonic()
        answer = client.probe_folders()
        elapsed = time.monotonic() - started
    finally:
        release.set()
        thread.join(10.0)

    assert elapsed < PROBE_TIMEOUT + 1.0, (
        f"the 401 retry spent {elapsed:.1f}s on another thread's login"
    )
    assert answer == (None, [])


def test_a_probe_cannot_shorten_a_call_running_beside_it(client):
    """One client serves every request thread, so no call may set the timeout."""
    client.task_list()  # log in first, so each call below is a single request
    probing, release, seen = threading.Event(), threading.Event(), []
    answer = []
    request = client._session.request

    def wrapped(*args, **kwargs):
        seen.append(kwargs["timeout"])
        if threading.current_thread() is not threading.main_thread():
            probing.set()
            release.wait(5.0)
            raise requests.ReadTimeout("BitComet did not answer")
        return request(*args, **kwargs)

    client._session.request = wrapped
    thread = threading.Thread(target=lambda: answer.append(client.probe_folders()))
    thread.start()
    try:
        assert probing.wait(5.0)
        client.task_list()
    finally:
        release.set()
        thread.join(5.0)

    assert seen == [PROBE_TIMEOUT, 10.0]
    assert answer == [(None, [])]
    assert client.timeout == 10.0


# --- DEVICE IDENTITY ---
def test_the_device_id_survives_a_restart(tmp_path):
    from toolkit_engine.bitcomet import read_or_create_device_id

    path = tmp_path / "bitcomet-device-id"
    first = read_or_create_device_id(path)

    assert read_or_create_device_id(path) == first
    assert path.read_text().strip() == first


def test_an_unwritable_device_id_path_does_not_break_the_client(tmp_path):
    from toolkit_engine.bitcomet import read_or_create_device_id

    blocked = tmp_path / "nope"
    blocked.write_text("")
    assert read_or_create_device_id(blocked / "sub" / "id")
