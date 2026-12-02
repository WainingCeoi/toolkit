"""Web Images to PDF capture and session ownership."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from io import BytesIO
from types import SimpleNamespace

import requests
from PIL import Image

from toolkit_api.routers import webpdf
from toolkit_engine.webpdf import (
    BrowserSession,
    parse_page,
    scrape_images_from_source,
)


def _png_bytes(color):
    buf = BytesIO()
    Image.new("RGB", (4, 4), color).save(buf, format="PNG")
    return buf.getvalue()


def _data_uri(image):
    return "data:image/png;base64," + base64.b64encode(image).decode()


class FakeBrowserSession:
    def __init__(self, html=""):
        self._html = html
        self.url = "not-a-url"
        self.current_url = self.url
        self.quit_called = False

    @property
    def is_open(self):
        return not self.quit_called

    def page_source(self):
        return self._html

    def quit(self):
        self.quit_called = True

    shutdown = quit


# --- Web Images to PDF — engine ---


def test_page_title_cannot_escape_the_output_directory():
    page = parse_page("<title>next/chapter</title>")
    name, _, _ = scrape_images_from_source(page, "https://reader.test")
    assert name == "next_chapter.pdf"


# --- Web Images to PDF — router ---


def pdf_page_colors(client, artifact_id):
    response = client.get(f"/api/artifacts/{artifact_id}")
    assert response.status_code == 200
    # Keep the native renderer's teardown outside the pytest process.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """import json, sys, pymupdf
with pymupdf.open(stream=sys.stdin.buffer.read(), filetype="pdf") as document:
    pixels = [page.get_pixmap().pixel(1, 1) for page in document]
    print(json.dumps([max(range(3), key=pixel.__getitem__) for pixel in pixels]))
""",
        ],
        input=response.content,
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_webpdf_capture_resolves_images_against_the_current_page(
    client, app_state, monkeypatch
):
    first, next_chapter = "https://reader.test/first/", "https://reader.test/next/"

    def get_image(_session, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = _png_bytes(
            {first + "page.png": "red", next_chapter + "page.png": "blue"}[url]
        )
        return response

    monkeypatch.setattr(requests.Session, "get", get_image)
    browser = BrowserSession()
    browser.url = first
    browser._driver = SimpleNamespace(
        current_url=next_chapter,
        page_source='<img class="bi" src="page.png">',
        quit=lambda: None,
    )
    app_state.browser = browser
    response = client.post("/api/webpdf/capture")
    assert response.status_code == 200
    assert pdf_page_colors(client, response.json()["artifact_id"]) == [2]


def test_webpdf_capture_builds_pdf_and_closes_browser(client, app_state):
    html = (
        "<html><head><title>Book: One</title></head><body>"
        f'<img src="{_data_uri(_png_bytes("green"))}">'
        f'<img class="bi" src="{_data_uri(_png_bytes("red"))}">'
        f'<img class="bi" src="{_data_uri(_png_bytes("blue"))}">'
        "</body></html>"
    )
    fake = FakeBrowserSession(html)
    app_state.browser = fake

    resp = client.post("/api/webpdf/capture")
    assert resp.status_code == 200
    body = resp.json()
    assert pdf_page_colors(client, body["artifact_id"]) == [0, 2]  # red, then blue
    assert fake.quit_called
    assert app_state.browser is None


def test_webpdf_open_is_race_safe(client, app_state, monkeypatch):
    launches: list[str] = []
    launches_lock = threading.Lock()
    in_open = threading.Event()
    may_finish = threading.Event()

    class SlowSession(FakeBrowserSession):
        def open(self, url):
            with launches_lock:
                launches.append(url)
            in_open.set()
            may_finish.wait(timeout=5)

    monkeypatch.setattr(webpdf, "BrowserSession", SlowSession)

    results = {}
    url = "http://example.com"

    def call(key):
        results[key] = client.post("/api/webpdf/open", json={"url": url})

    first = threading.Thread(target=call, args=("first",))
    first.start()
    assert in_open.wait(timeout=5)
    second = threading.Thread(target=call, args=("second",))
    second.start()
    time.sleep(0.2)  # let the second call reach the lock
    may_finish.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert launches == [url]
    assert sorted(response.status_code for response in results.values()) == [200, 409]
    assert results["first"].json() == {"open": True}
    assert isinstance(app_state.browser, SlowSession)


def test_webpdf_capture_preserves_newer_session(client, app_state, monkeypatch):
    html = (
        "<html><head><title>Book</title></head><body>"
        f'<img class="bi" src="{_data_uri(_png_bytes("red"))}">'
        "</body></html>"
    )
    captured = FakeBrowserSession(html)
    newer = FakeBrowserSession(html)
    app_state.browser = captured

    def reassign(soup, pdf_path):
        # A newer /open lands mid-capture.
        app_state.browser = newer
        return None

    monkeypatch.setattr(webpdf, "add_bookmark", reassign)
    resp = client.post("/api/webpdf/capture")
    assert resp.status_code == 200

    assert captured.quit_called is True
    assert app_state.browser is newer
    assert newer.quit_called is False
