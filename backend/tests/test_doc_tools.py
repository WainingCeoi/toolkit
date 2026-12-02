"""Doc to PDF + Doc to Markdown: engine units and router validation/job flow."""

from __future__ import annotations

import io
import subprocess
import threading
import zipfile
from pathlib import Path

import pytest
from helpers import wait_for_job
from lxml import etree

from toolkit_engine import docmd, docpdf


def download_zip(client, snap):
    response = client.get(f"/api/artifacts/{snap['result']['artifact_id']}")
    assert response.status_code == 200
    return zipfile.ZipFile(io.BytesIO(response.content))


def write_mineru_output(cmd, files=None):
    """Simulate MinerU 4's ZIP export without downloading models."""
    out_dir = Path(cmd[cmd.index("-o") + 1])
    with zipfile.ZipFile(out_dir / "document.zip", "w") as document:
        for name, content in (files or {"full.md": "# hi"}).items():
            document.writestr(name, content)


DOCUMENT_XML = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p>
      <w:ins w:id="1" w:author="a">
        <w:r><w:t>inserted text</w:t></w:r>
      </w:ins>
      <w:del w:id="2" w:author="a">
        <w:r><w:delText>deleted text</w:delText></w:r>
      </w:del>
      <w:r><w:t>plain text</w:t></w:r>
    </w:p>
  </w:body>
</w:document>
"""

SETTINGS_XML = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:trackChanges/>
</w:settings>
"""


def make_docx(path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", DOCUMENT_XML)
        z.writestr("word/settings.xml", SETTINGS_XML)
    return path


def test_clean_docx_accepts_insertions_drops_deletions_and_trackchanges(tmp_path):
    src = make_docx(tmp_path / "src.docx")
    dst = tmp_path / "clean.docx"
    docpdf.clean_docx(src, dst)

    with zipfile.ZipFile(dst) as z:
        doc = etree.fromstring(z.read("word/document.xml"))
        settings = etree.fromstring(z.read("word/settings.xml"))

    tags = {el.tag for el in doc.iter()}
    assert docpdf._w("ins") not in tags
    assert docpdf._w("del") not in tags
    texts = [el.text for el in doc.iter(docpdf._w("t"))]
    assert "inserted text" in texts
    assert "plain text" in texts
    assert b"deleted text" not in etree.tostring(doc)
    assert docpdf._w("trackChanges") not in {el.tag for el in settings.iter()}


STRUCTURAL_DELETIONS_XML = f"""<w:document xmlns:w="{docpdf.W}"><w:body>
  <w:p>
    <w:pPr><w:rPr><w:del w:id="1"/></w:rPr></w:pPr>
    <w:r><w:t>first</w:t></w:r>
  </w:p>
  <w:p><w:r><w:t>second</w:t></w:r></w:p>
  <w:tbl>
    <w:tr>
      <w:trPr><w:del w:id="2"/></w:trPr>
      <w:tc><w:p><w:r><w:t>gone</w:t></w:r></w:p></w:tc>
    </w:tr>
    <w:tr><w:tc><w:p><w:r><w:t>kept</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
</w:body></w:document>""".encode()


def test_flatten_revisions_merges_deleted_marks_and_drops_deleted_rows():
    root = etree.fromstring(STRUCTURAL_DELETIONS_XML)
    docpdf._flatten_revisions(root)

    paragraphs = [
        "".join(t.text or "" for t in p.iter(docpdf._w("t")))
        for p in root.iter(docpdf._w("p"))
    ]
    assert paragraphs == ["firstsecond", "kept"]
    assert len(list(root.iter(docpdf._w("tr")))) == 1


def test_docpdf_job_bundles_pdfs_into_zip_artifact(client, monkeypatch, tmp_path):
    monkeypatch.setattr(docpdf, "find_soffice", lambda: "/stub/soffice")

    def fake_batch_to_pdf(soffice, docx_paths, out_dir, *_args):
        for p in docx_paths:
            (Path(out_dir) / f"{Path(p).stem}.pdf").write_bytes(b"%PDF-1.4 stub")
        return subprocess.CompletedProcess([], 0, stdout="", stderr="")

    monkeypatch.setattr(docpdf, "batch_to_pdf", fake_batch_to_pdf)

    src = make_docx(tmp_path / "report.docx")
    resp = client.post(
        "/api/doc-to-pdf",
        files={"files": ("report.docx", src.read_bytes(), "application/octet-stream")},
    )
    assert resp.status_code == 200

    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["done"] == ["report.pdf"]
    assert snap["result"]["failed"] == []
    assert snap["result"]["filename"] == "converted_pdfs.zip"
    assert snap["items"][0]["state"] == "done"

    with download_zip(client, snap) as z:
        assert z.namelist() == ["report.pdf"]
        assert z.read("report.pdf") == b"%PDF-1.4 stub"


def test_docmd_rejects_unsafe_generated_archive(tmp_path):
    with zipfile.ZipFile(tmp_path / "document.zip", "w") as document:
        document.writestr("full.md", "# hi")
        document.writestr("../escaped.png", b"image")
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        with pytest.raises(ValueError, match="unsafe path"):
            docmd.append_document_zip(tmp_path, archive, "notes.pdf")
        assert not archive.namelist()


def test_docmd_corrupt_later_asset_leaves_batch_archive_untouched(tmp_path):
    output = tmp_path / "document.zip"
    with zipfile.ZipFile(output, "w") as document:
        document.writestr("full.md", "![figure](images/figure.png)")
        document.writestr("images/figure.png", b"image content")
    # Damage a later stored member without changing the ZIP's directory or size.
    contents = bytearray(output.read_bytes())
    contents[contents.index(b"image content")] ^= 0xFF
    output.write_bytes(contents)

    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        archive.writestr("successful.pdf/full.md", "# converted")
        with pytest.raises(zipfile.BadZipFile, match="images/figure.png"):
            docmd.append_document_zip(tmp_path, archive, "failed.pdf")
        assert archive.namelist() == ["successful.pdf/full.md"]


def test_docmd_job_zips_markdown_artifact(client, monkeypatch):
    monkeypatch.setattr(docmd, "find_mineru", lambda: ["mineru"])

    def fake_run(cmd, *_args, **_kwargs):
        assert cmd[cmd.index("--tier") + 1] == "basic"
        assert cmd[cmd.index("--ocr-mode") + 1] == "txt"
        assert "--disable-image-analysis" in cmd
        write_mineru_output(
            cmd,
            {
                "full.md": "![figure](images/figure.png)",
                "images/figure.png": b"image content",
                "middle.json": "{}",
            },
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(docmd, "run_mineru", fake_run)

    resp = client.post(
        "/api/doc-to-markdown",
        files={"files": ("notes.pdf", b"%PDF-1.4 stub", "application/pdf")},
        data={"tier": "basic", "ocr_mode": "txt", "image_analysis": "false"},
    )
    assert resp.status_code == 200

    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["done"] == ["notes.pdf"]
    assert snap["result"]["failed"] == []
    assert snap["result"]["filename"] == "markdown.zip"
    assert snap["items"][0]["state"] == "done"

    with download_zip(client, snap) as z:
        assert sorted(z.namelist()) == [
            "notes.pdf/full.md",
            "notes.pdf/images/figure.png",
            "notes.pdf/middle.json",
        ]
        assert z.read("notes.pdf/full.md") == b"![figure](images/figure.png)"
        assert z.read("notes.pdf/images/figure.png") == b"image content"


def test_docmd_convert_batch_sanitizes_traversal_filename(monkeypatch):
    captured = {}

    def fake_run(cmd, *_args, **_kwargs):
        in_path = Path(cmd[cmd.index("parse") + 1])
        captured["in_path"] = in_path
        write_mineru_output(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(docmd, "run_mineru", fake_run)

    options = {
        "tier": "standard",
        "ocr_mode": "auto",
        "image_analysis": True,
    }
    docmd.convert_batch(
        [("../../pwned.pdf", b"stub")],
        options,
        lambda pct, text: None,
        ["mineru"],
    )

    in_path = captured["in_path"]
    assert in_path.name == "pwned.pdf"
    assert ".." not in in_path.parts


def test_docmd_same_stem_different_extension_keep_separate_trees(client, monkeypatch):
    monkeypatch.setattr(docmd, "find_mineru", lambda: ["mineru"])

    def fake_run(cmd, *_args, **_kwargs):
        write_mineru_output(cmd, {"full.md": Path(cmd[cmd.index("parse") + 1]).suffix})
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(docmd, "run_mineru", fake_run)

    resp = client.post(
        "/api/doc-to-markdown",
        files=[
            ("files", ("report.pdf", b"%PDF-1.4 one", "application/pdf")),
            ("files", ("report.docx", b"two", "application/octet-stream")),
        ],
        data={"tier": "basic"},
    )
    assert resp.status_code == 200

    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    with download_zip(client, snap) as z:
        assert sorted(z.namelist()) == [
            "report.docx/full.md",
            "report.pdf/full.md",
        ]
        assert z.read("report.docx/full.md") == b".docx"
        assert z.read("report.pdf/full.md") == b".pdf"


def test_docmd_cancel_publishes_the_files_already_converted(client, monkeypatch):
    monkeypatch.setattr(docmd, "find_mineru", lambda: ["mineru"])
    reached_second = threading.Event()
    cancel_landed = threading.Event()
    calls = []

    def fake_run(cmd, *_args, **_kwargs):
        in_path = Path(cmd[cmd.index("parse") + 1])
        calls.append(in_path.name)
        if in_path.parent.name == "in_1":
            reached_second.set()
            cancel_landed.wait(5)
            return None  # the child was killed mid-file
        write_mineru_output(cmd, {"full.md": "# one"})
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(docmd, "run_mineru", fake_run)

    resp = client.post(
        "/api/doc-to-markdown",
        files=[
            ("files", ("a.pdf", b"%PDF-1.4 one", "application/pdf")),
            ("files", ("b.pdf", b"%PDF-1.4 two", "application/pdf")),
            ("files", ("c.pdf", b"%PDF-1.4 three", "application/pdf")),
        ],
        data={"tier": "basic"},
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    assert reached_second.wait(5)
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    cancel_landed.set()

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert calls == ["a.pdf", "b.pdf"]
    assert snap["result"]["done"] == ["a.pdf"]
    assert snap["result"]["failed"] == []
    assert [item["state"] for item in snap["items"]] == ["done", "pending", "pending"]

    with download_zip(client, snap) as z:
        assert z.namelist() == ["a.pdf/full.md"]
        assert z.read("a.pdf/full.md") == b"# one"


def test_docpdf_cancel_publishes_the_pdfs_already_rendered(
    client, monkeypatch, tmp_path
):
    monkeypatch.setattr(docpdf, "find_soffice", lambda: "/stub/soffice")
    rendering = threading.Event()
    cancel_landed = threading.Event()

    def fake_batch_to_pdf(soffice, docx_paths, out_dir, *_args):
        # soffice is killed mid-batch, with the first file's PDF already on disk.
        (Path(out_dir) / f"{Path(docx_paths[0]).stem}.pdf").write_bytes(b"%PDF stub")
        rendering.set()
        cancel_landed.wait(5)
        return None

    monkeypatch.setattr(docpdf, "batch_to_pdf", fake_batch_to_pdf)

    src = make_docx(tmp_path / "x.docx").read_bytes()
    resp = client.post(
        "/api/doc-to-pdf",
        files=[
            ("files", ("a.docx", src, "application/octet-stream")),
            ("files", ("b.docx", src, "application/octet-stream")),
        ],
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    assert rendering.wait(5)
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    cancel_landed.set()

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert snap["result"]["done"] == ["a.pdf"]
    assert snap["result"]["failed"] == [["b.docx", "cancelled"]]
    assert [item["state"] for item in snap["items"]] == ["done", "failed"]

    with download_zip(client, snap) as z:
        assert z.namelist() == ["a.pdf"]
        assert z.read("a.pdf") == b"%PDF stub"
