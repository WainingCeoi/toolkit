"""Doc to PDF + Doc to Markdown: engine units and router validation/job flow."""

from __future__ import annotations

import io
import subprocess
import zipfile
from pathlib import Path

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
