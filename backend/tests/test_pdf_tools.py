"""Web Images to PDF capture and session ownership."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from io import BytesIO
from types import SimpleNamespace

import requests
from PIL import Image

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
