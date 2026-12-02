"""Magnet Scraper: dedupe endpoint, auto/manual jobs, pagination slicing."""

from __future__ import annotations

import threading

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


# --- settings ---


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


def test_config_falls_back_to_shell_when_file_keys_are_absent(
    client, config_env, monkeypatch
):
    monkeypatch.setenv("WEBSITE_URL", "https://site.test")
    monkeypatch.setenv("CUTOFF_VIDEO", "https://site.test/v3")

    assert client.get("/api/magnet/config").json() == {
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


def test_config_save_creates_missing_env_file(client, config_env):
    config_env.unlink()
    resp = client.put(
        "/api/magnet/config",
        json={"website_url": "http://site.test", "cutoff_video": ""},
    )

    assert resp.status_code == 200
    assert dotenv_values(config_env) == {
        "WEBSITE_URL": "http://site.test",
        "CUTOFF_VIDEO": "",
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("website_url", "ftp://site.test"),
        ("website_url", "site.test/video"),
        ("website_url", "https://"),
        ("website_url", "https://bad host"),
        ("website_url", "https:///site.test"),
        ("website_url", "https://site.test:invalid"),
        ("cutoff_video", "https:///site.test"),
    ],
)
def test_config_rejects_invalid_urls_without_writing(client, config_env, field, value):
    original = "# Preserve this file\nPRIVATE_TOKEN=secret\n"
    config_env.write_text(original)
    settings = {"website_url": "https://site.test", "cutoff_video": ""}
    settings[field] = value

    resp = client.put("/api/magnet/config", json=settings)

    assert resp.status_code == 422
    label = "Source website" if field == "website_url" else "Last watched video URL"
    assert resp.json()["detail"] == (
        f"{label} must be a valid http:// or https:// URL."
    )
    assert config_env.read_text() == original


@pytest.mark.parametrize(
    ("website", "cutoff", "error"),
    [
        ("  ", "\n", magnet_router.ERR_NO_WEBSITE),
        ("https://site.test", "\n", magnet_router.ERR_NO_CUTOFF),
    ],
)
def test_config_clear_overrides_process_env_and_blocks_auto(
    client, config_env, monkeypatch, website, cutoff, error
):
    monkeypatch.setenv("WEBSITE_URL", "https://old.test")
    monkeypatch.setenv("CUTOFF_VIDEO", "https://old.test/old")

    resp = client.put(
        "/api/magnet/config", json={"website_url": website, "cutoff_video": cutoff}
    )

    expected = {
        "website_url": website.strip(),
        "cutoff_video": cutoff.strip(),
        "website_url_set": bool(website.strip()),
        "cutoff_set": bool(cutoff.strip()),
    }
    assert resp.status_code == 200
    assert resp.json() == expected
    assert client.get("/api/magnet/config").json() == expected
    resp = client.post("/api/magnet/auto", json={"start_page": 1})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "failed"
    assert snap["error"] == error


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
    assert "Could not save magnet settings" in resp.json()["detail"]
    assert config_env.read_text() == original
    assert list(config_env.parent.glob(".env.*")) == []


@pytest.mark.parametrize(
    ("website", "cutoff"),
    [
        ("https://site.test", "https://site.test/manual"),
        ("https://other.test", "https://site.test/v3"),
        ("https://site.test", "https://site.test/v3"),
    ],
)
def test_auto_does_not_advance_cutoff_over_settings_saved_during_run(
    client, config_env, monkeypatch, website, cutoff
):
    config_env.write_text(
        "WEBSITE_URL='https://site.test'\nCUTOFF_VIDEO='https://site.test/v3'\n"
    )
    started = threading.Event()
    resume = threading.Event()

    def find_urls(*args, **kwargs):
        started.set()
        assert resume.wait(timeout=3)
        return ["https://site.test/v4"], True, None

    monkeypatch.setattr(magnet_engine, "find_unwatched_urls", find_urls)
    monkeypatch.setattr(
        magnet_engine,
        "get_magnet_link",
        lambda url: {"success": True, "result": "magnet:?xt=v4"},
    )
    resp = client.post("/api/magnet/auto", json={"start_page": 1})
    try:
        assert started.wait(timeout=3)
        saved = client.put(
            "/api/magnet/config",
            json={"website_url": website, "cutoff_video": cutoff},
        )
        assert saved.status_code == 200
    finally:
        resume.set()
    snap = wait_for_job(client, resp.json()["job_id"])

    assert snap["state"] == "done"
    assert client.get("/api/magnet/config").json()["cutoff_video"] == cutoff


# --- dedupe ---


def test_dedupe_removes_duplicates_and_preserves_first_seen_order(client):
    links = ["magnet:?b", "magnet:?a", "magnet:?b", "magnet:?c", "magnet:?a"]
    resp = client.post("/api/magnet/dedupe", json={"links": links})
    assert resp.status_code == 200
    body = resp.json()
    assert body["unique"] == ["magnet:?b", "magnet:?a", "magnet:?c"]
    assert body["count"] == 3


# --- auto ---


class FakeResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def _page_html(hrefs):
    anchors = "".join(f'<a rel="bookmark" href="{h}">video</a>' for h in hrefs)
    return f"<html><body>{anchors}</body></html>"


@pytest.fixture
def fake_pages(monkeypatch):
    pages = {}
    monkeypatch.setattr(
        magnet_engine.requests, "get", lambda url, timeout=10: FakeResponse(pages[url])
    )
    return pages


def _set_cutoff(env_file, monkeypatch, video):
    cutoff = f"https://site.test/{video}"
    env_file.write_text(f'CUTOFF_VIDEO="{cutoff}"\n')
    monkeypatch.setenv("WEBSITE_URL", "https://site.test")
    monkeypatch.setenv("CUTOFF_VIDEO", cutoff)


def test_auto_holds_the_cutoff_behind_a_failed_fetch(
    client, config_env, monkeypatch, fake_pages
):
    _set_cutoff(config_env, monkeypatch, "v3")

    fake_pages.update(
        {
            "https://site.test/page/1/": _page_html(
                ["https://site.test/v6", "https://site.test/v5", "https://site.test/v4"]
            ),
            "https://site.test/page/2/": _page_html(["https://site.test/v3"]),
        }
    )

    def fake_get_magnet_link(url):
        if url == "https://site.test/v5":
            return {"success": False, "url": url, "reason": "timed out"}
        return {"success": True, "result": f"magnet:?xt={url}"}

    monkeypatch.setattr(magnet_engine, "get_magnet_link", fake_get_magnet_link)

    resp = client.post("/api/magnet/auto", json={"start_page": 1})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert [r["url"] for r in snap["result"]["failed"]] == ["https://site.test/v5"]
    # v4 is the newest video older than the failure, so a rerun still sees v5.
    assert "CUTOFF_VIDEO='https://site.test/v4'" in config_env.read_text()


def test_auto_leaves_the_cutoff_alone_when_the_oldest_fetch_failed(
    client, config_env, monkeypatch, fake_pages
):
    _set_cutoff(config_env, monkeypatch, "v3")

    fake_pages.update(
        {
            "https://site.test/page/1/": _page_html(
                ["https://site.test/v5", "https://site.test/v4"]
            ),
            "https://site.test/page/2/": _page_html(["https://site.test/v3"]),
        }
    )

    def fake_get_magnet_link(url):
        if url == "https://site.test/v4":
            return {"success": False, "url": url, "reason": "timed out"}
        return {"success": True, "result": f"magnet:?xt={url}"}

    monkeypatch.setattr(magnet_engine, "get_magnet_link", fake_get_magnet_link)

    resp = client.post("/api/magnet/auto", json={"start_page": 1})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert 'CUTOFF_VIDEO="https://site.test/v3"' in config_env.read_text()


def test_auto_cancel_during_scrape_does_not_advance_cutoff(
    client, config_env, monkeypatch
):
    _set_cutoff(config_env, monkeypatch, "v0")

    new_urls = ["https://site.test/v3", "https://site.test/v2", "https://site.test/v1"]
    monkeypatch.setattr(
        magnet_engine,
        "find_unwatched_urls",
        lambda *a, **k: (new_urls, True, None),
    )

    def fake_scrape(job, urls, should_stop=None):
        job._cancel.set()
        return {
            "urls": urls,
            "successful": [{"success": True, "result": "magnet:?xt=v3"}],
            "failed": [],
            "total": len(urls),
            "successful_count": 1,
            "failed_count": 0,
        }

    monkeypatch.setattr(magnet_router, "_scrape", fake_scrape)

    resp = client.post("/api/magnet/auto", json={"start_page": 1})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "cancelled"
    assert "https://site.test/v0" in config_env.read_text()
    assert "https://site.test/v3" not in config_env.read_text()
    assert snap["result"] is not None
    assert snap["result"]["successful_count"] == 1


def test_auto_cutoff_not_found_warns_and_leaves_env_alone(
    client, config_env, monkeypatch, fake_pages
):
    _set_cutoff(config_env, monkeypatch, "gone")

    fake_pages.update(
        {
            "https://site.test/page/1/": _page_html(["https://site.test/v5"]),
            "https://site.test/page/2/": _page_html([]),  # empty page ends the walk
        }
    )

    resp = client.post("/api/magnet/auto", json={"start_page": 1})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"] == {
        "cutoff_found": False,
        "warning": (
            "Last watched video not found. Check its URL in Settings and the "
            "start page. "
            "Nothing was scraped and the stopping point was left unchanged."
        ),
        "error": None,
    }
    assert config_env.read_text() == 'CUTOFF_VIDEO="https://site.test/gone"\n'


# --- manual ---


def test_manual_scrape_auto_dedupes_successful_magnets(client, fake_pages):
    magnets = {
        "https://site.test/a": "magnet:?xt=shared",
        "https://site.test/mirror-of-a": "magnet:?xt=shared",
        "https://site.test/b": "magnet:?xt=b",
    }

    fake_pages.update(
        {url: f'<a href="{link}">Magnet</a>' for url, link in magnets.items()}
    )
    fake_pages["https://site.test/bad"] = "<html>no magnet</html>"

    urls = [
        "https://site.test/a",
        "https://site.test/mirror-of-a",
        "https://site.test/bad",
        "https://site.test/b",
    ]
    resp = client.post("/api/magnet/manual", json={"urls": urls})
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    result = snap["result"]
    assert result["urls"] == urls
    assert result["total"] == 4
    assert [r["result"] for r in result["successful"]] == [
        "magnet:?xt=shared",
        "magnet:?xt=b",
    ]
    assert result["successful_count"] == 2
    assert result["duplicate_count"] == 1
    assert result["failed_count"] == 1
    assert result["failed"] == [
        {
            "success": False,
            "url": "https://site.test/bad",
            "reason": "no magnet link on page",
        }
    ]


# --- find_unwatched_urls ---


def test_find_unwatched_urls_slices_at_cutoff(fake_pages):
    fake_pages.update(
        {
            "https://site.test/page/1/": _page_html(
                ["https://site.test/v5", "https://site.test/v4"]
            ),
            "https://site.test/page/2/": _page_html(
                ["https://site.test/v3", "https://site.test/v2"]
            ),
        }
    )

    seen_pages = []
    urls, found, error = magnet_engine.find_unwatched_urls(
        "https://site.test",
        "https://site.test/v3",
        1,
        on_page=seen_pages.append,
    )
    assert found is True
    assert error is None
    assert urls == ["https://site.test/v5", "https://site.test/v4"]
    assert seen_pages == [1, 2]


def test_find_unwatched_urls_cutoff_on_first_link_yields_empty(fake_pages):
    fake_pages.update(
        {
            "https://site.test/page/1/": _page_html(
                ["https://site.test/v3", "https://site.test/v2"]
            ),
        }
    )

    urls, found, error = magnet_engine.find_unwatched_urls(
        "https://site.test", "https://site.test/v3", 1
    )
    assert found is True
    assert error is None
    assert urls == []


def test_find_unwatched_urls_reports_page_error(monkeypatch):
    def fake_requests_get(url, timeout=10):
        raise OSError("connection refused")

    monkeypatch.setattr(magnet_engine.requests, "get", fake_requests_get)

    urls, found, error = magnet_engine.find_unwatched_urls(
        "https://site.test", "https://site.test/v3", 7
    )
    assert found is False
    assert urls == []
    assert error == "❌ Error on page 7: connection refused"


# --- stale cutoff ---


def test_auto_rereads_advanced_cutoff_from_env_file_within_process(
    client, config_env, monkeypatch, fake_pages
):
    monkeypatch.setenv("WEBSITE_URL", "https://old.test")
    monkeypatch.setenv("CUTOFF_VIDEO", "https://old.test/old")
    client.put(
        "/api/magnet/config",
        json={
            "website_url": "https://site.test",
            "cutoff_video": "https://site.test/v3",
        },
    ).raise_for_status()
    for video in ("v4", "v5", "v6"):
        url = f"https://site.test/{video}"
        fake_pages[url] = f'<a href="magnet:?xt={url}">Magnet</a>'

    fake_pages["https://site.test/page/3/"] = _page_html(
        ["https://site.test/v5", "https://site.test/v4"]
    )
    fake_pages["https://site.test/page/4/"] = _page_html(
        ["https://site.test/v3", "https://site.test/v2"]
    )
    resp = client.post("/api/magnet/auto", json={"start_page": 3})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    result = snap["result"]
    assert result["cutoff_found"] is True
    assert result["urls"] == [
        "https://site.test/v5",
        "https://site.test/v4",
    ]
    assert [item["result"] for item in result["successful"]] == [
        "magnet:?xt=https://site.test/v5",
        "magnet:?xt=https://site.test/v4",
    ]
    assert result["failed"] == []
    assert dotenv_values(config_env)["CUTOFF_VIDEO"] == "https://site.test/v5"

    fake_pages["https://site.test/page/3/"] = _page_html(
        ["https://site.test/v6", "https://site.test/v5"]
    )
    fake_pages["https://site.test/page/4/"] = _page_html(
        ["https://site.test/v4", "https://site.test/v3"]
    )
    resp = client.post("/api/magnet/auto", json={"start_page": 3})
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["urls"] == ["https://site.test/v6"]


# --- cancel ---


def test_find_unwatched_urls_should_stop_aborts_before_walking_all_pages(
    monkeypatch,
):
    pages = {
        "https://site.test/page/1/": _page_html(["https://site.test/v5"]),
        "https://site.test/page/2/": _page_html(["https://site.test/v4"]),
    }
    visited: list[str] = []

    def fake_requests_get(url, timeout=10):
        visited.append(url)
        return FakeResponse(pages[url])

    monkeypatch.setattr(magnet_engine.requests, "get", fake_requests_get)

    polls = {"n": 0}

    def should_stop() -> bool:
        stop = polls["n"] >= 1
        polls["n"] += 1
        return stop

    urls, found, error = magnet_engine.find_unwatched_urls(
        "https://site.test",
        "https://site.test/nope",
        1,
        should_stop=should_stop,
    )
    assert found is False
    assert error is None
    assert visited == ["https://site.test/page/1/"]
    assert urls == ["https://site.test/v5"]


def test_scrape_magnets_should_stop_returns_partial_results(monkeypatch):
    def fake_get_magnet_link(url):
        return {"success": True, "result": f"magnet:?xt={url}"}

    monkeypatch.setattr(magnet_engine, "get_magnet_link", fake_get_magnet_link)

    urls = [f"https://site.test/v{i}" for i in range(20)]

    completed = {"n": 0}

    def should_stop() -> bool:
        completed["n"] += 1
        return completed["n"] >= 3

    successful, failed = magnet_engine.scrape_magnets(urls, should_stop=should_stop)
    total = len(successful) + len(failed)
    assert total <= 3
    assert total < len(urls)
