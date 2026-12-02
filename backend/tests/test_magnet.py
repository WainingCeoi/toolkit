"""Magnet Scraper: dedupe endpoint, auto/manual jobs, pagination slicing."""

from __future__ import annotations

import threading
from contextlib import contextmanager

import pytest
from dotenv import dotenv_values
from helpers import wait_for_job

from toolkit_api.routers import magnet as magnet_router
from toolkit_engine import magnet as magnet_engine


@pytest.fixture
def config_env(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("")
    monkeypatch.setattr(magnet_engine, "ENV_PATH", env_file)
    monkeypatch.delenv("WEBSITE_URL", raising=False)
    monkeypatch.delenv("CUTOFF_VIDEO", raising=False)
    return env_file


def test_config_reads_only_magnet_settings_and_prefers_file_values(
    client, config_env, monkeypatch
):
    config_env.write_text(
        "WEBSITE_URL='https://site.test'\n"
        "CUTOFF_VIDEO='https://site.test/v3'\n"
        "PRIVATE_TOKEN='keep-me-private'\n"
    )
    monkeypatch.setenv("WEBSITE_URL", "https://old.test")
    monkeypatch.setenv("CUTOFF_VIDEO", "https://old.test/old")

    resp = client.get("/api/magnet/config")

    assert resp.status_code == 200
    assert resp.json() == {
        "website_url": "https://site.test",
        "cutoff_video": "https://site.test/v3",
        "website_url_set": True,
        "cutoff_set": True,
    }


def test_config_save_trims_and_preserves_unrelated_env_contents(client, config_env):
    unrelated = "# Backend settings\nPRIVATE_TOKEN='do not change # this'\n\n"
    config_env.write_text(unrelated + "WEBSITE_URL='https://old.test'\n")

    resp = client.put(
        "/api/magnet/config",
        json={
            "website_url": "  https://site.test/  ",
            "cutoff_video": "\nhttps://site.test/v3?sort=new&view=full\t",
        },
    )

    assert resp.status_code == 200
    expected = {
        "website_url": "https://site.test",
        "cutoff_video": "https://site.test/v3?sort=new&view=full",
        "website_url_set": True,
        "cutoff_set": True,
    }
    assert resp.json() == expected
    assert client.get("/api/magnet/config").json() == expected
    assert "# Backend settings\n" in config_env.read_text()
    assert "PRIVATE_TOKEN='do not change # this'\n" in config_env.read_text()
    assert dotenv_values(config_env) == {
        "PRIVATE_TOKEN": "do not change # this",
        "WEBSITE_URL": expected["website_url"],
        "CUTOFF_VIDEO": expected["cutoff_video"],
    }


def test_config_save_failure_keeps_original_file_and_removes_temp_file(
    client, config_env, monkeypatch
):
    original = "WEBSITE_URL='https://old.test'\nPRIVATE_TOKEN=secret\n"
    config_env.write_text(original)
    real_set_key = magnet_router.set_key

    def fail_second_write(path, key, value):
        if key == "CUTOFF_VIDEO":
            raise PermissionError("read-only file")
        return real_set_key(path, key, value)

    monkeypatch.setattr(magnet_router, "set_key", fail_second_write)
    resp = client.put(
        "/api/magnet/config",
        json={"website_url": "https://new.test", "cutoff_video": ""},
    )

    assert resp.status_code == 500
    assert config_env.read_text() == original
    assert list(config_env.parent.glob(".env.*")) == []


SITE = "https://site.test"


def _url(video):
    return f"{SITE}/{video}"


@pytest.fixture
def configured(config_env):
    config_env.write_text(f"WEBSITE_URL='{SITE}'\nCUTOFF_VIDEO='{_url('v3')}'\n")
    return config_env


def _page(*videos):
    return "".join(f'<a rel="bookmark" href="{_url(v)}">video</a>' for v in videos)


def _link(video):
    return f'<a href="magnet:?xt={video}">Magnet</a>'


@pytest.fixture
def pages(monkeypatch):
    from requests import Response

    html = {}

    def get(url, timeout):
        content = html[url]
        response = Response()
        response.status_code = 200
        response._content = (content() if callable(content) else content).encode()
        return response

    monkeypatch.setattr(magnet_engine.requests, "get", get)
    return html


def _start(client, page=1):
    response = client.post("/api/magnet/auto", json={"start_page": page})
    response.raise_for_status()
    return response.json()["job_id"]


@contextmanager
def _hold(pages, video):
    started, release = threading.Event(), threading.Event()

    def get():
        started.set()
        assert release.wait(5)
        return _link(video)

    pages[_url(video)] = get
    try:
        yield started, release
    finally:
        release.set()


def test_auto_does_not_advance_cutoff_over_settings_saved_during_run(
    client, configured, pages
):
    pages[_url("page/1/")] = _page("v4", "v3")
    with _hold(pages, "v4") as (started, _):
        job = _start(client)
        assert started.wait(5)
        client.put(
            "/api/magnet/config",
            json={
                "website_url": SITE,
                "cutoff_video": _url("manual"),
            },
        ).raise_for_status()
    assert wait_for_job(client, job)["state"] == "done"
    assert dotenv_values(configured)["CUTOFF_VIDEO"] == _url("manual")


@pytest.fixture
def new_videos(pages):
    pages[_url("page/1/")] = _page("v6", "v5", "v4", "v3")
    for video in ("v6", "v5", "v4"):
        pages[_url(video)] = _link(video)
    return pages


def test_auto_holds_the_cutoff_behind_a_failed_fetch(client, configured, new_videos):
    new_videos[_url("v5")] = "<html>No magnet yet</html>"
    result = wait_for_job(client, _start(client))["result"]
    assert [item["url"] for item in result["failed"]] == [_url("v5")]
    assert dotenv_values(configured)["CUTOFF_VIDEO"] == _url("v4")


def test_auto_leaves_the_cutoff_alone_when_the_oldest_fetch_failed(
    client, configured, new_videos
):
    new_videos[_url("v4")] = "<html>No magnet yet</html>"
    result = wait_for_job(client, _start(client))["result"]
    assert [item["url"] for item in result["failed"]] == [_url("v4")]
    assert dotenv_values(configured)["CUTOFF_VIDEO"] == _url("v3")


def test_auto_cancel_during_scrape_does_not_advance_cutoff(client, configured, pages):
    pages[_url("page/1/")] = _page("v5", "v4", "v3")
    with _hold(pages, "v5"), _hold(pages, "v4") as (started, release):
        job = _start(client)
        assert started.wait(5)
        client.post(f"/api/jobs/{job}/cancel").raise_for_status()
        release.set()
        snap = wait_for_job(client, job)
    assert snap["state"] == "cancelled"
    assert [item["result"] for item in snap["result"]["successful"]] == [
        "magnet:?xt=v4"
    ]
    assert dotenv_values(configured)["CUTOFF_VIDEO"] == _url("v3")


def test_auto_cutoff_not_found_warns_and_leaves_env_alone(client, configured, pages):
    pages[_url("page/1/")] = _page("v5")
    pages[_url("page/2/")] = _page()
    before = configured.read_bytes()
    result = wait_for_job(client, _start(client))["result"]
    assert result["cutoff_found"] is False
    assert configured.read_bytes() == before


def test_auto_rereads_advanced_cutoff_from_env_file_within_process(
    client, config_env, monkeypatch, pages
):
    monkeypatch.setenv("WEBSITE_URL", "https://old.test")
    monkeypatch.setenv("CUTOFF_VIDEO", "https://old.test/old")
    client.put(
        "/api/magnet/config",
        json={
            "website_url": SITE,
            "cutoff_video": _url("v3"),
        },
    ).raise_for_status()
    pages.update(
        {
            _url("page/3/"): _page("v5", "mirror"),
            _url("page/4/"): _page("v4", "v3"),
            _url("v5"): _link("v5"),
            _url("mirror"): _link("v5"),
            _url("v4"): _link("v4"),
            _url("v6"): _link("v6"),
        }
    )
    result = wait_for_job(client, _start(client, page=3))["result"]
    assert result["urls"] == [_url("v5"), _url("mirror"), _url("v4")]
    assert [item["result"] for item in result["successful"]] == [
        "magnet:?xt=v5",
        "magnet:?xt=v4",
    ]
    assert result["duplicate_count"] == 1
    assert result["failed"] == []
    assert dotenv_values(config_env)["CUTOFF_VIDEO"] == _url("v5")

    pages[_url("page/3/")] = _page("v6", "v5")
    snap = wait_for_job(client, _start(client, page=3))
    assert snap["result"]["urls"] == [_url("v6")]
