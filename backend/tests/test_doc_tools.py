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


def test_clean_docx_accepts_text_and_structural_revisions(tmp_path):
    src, dst = tmp_path / "src.docx", tmp_path / "clean.docx"
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(src, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f"""
<w:document xmlns:w="{namespace}"><w:body>
  <w:p>
    <w:ins w:id="1"><w:r><w:t>inserted</w:t></w:r></w:ins>
    <w:del w:id="2"><w:r><w:delText>deleted</w:delText></w:r></w:del>
    <w:r><w:t>plain</w:t></w:r>
  </w:p>
  <w:p>
    <w:pPr><w:rPr><w:del w:id="3"/></w:rPr></w:pPr>
    <w:r><w:t>first</w:t></w:r>
  </w:p>
  <w:p><w:r><w:t>second</w:t></w:r></w:p>
  <w:tbl>
    <w:tr>
      <w:trPr><w:del w:id="4"/></w:trPr>
      <w:tc><w:p><w:r><w:t>gone</w:t></w:r></w:p></w:tc>
    </w:tr>
    <w:tr><w:tc><w:p><w:r><w:t>kept</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
</w:body></w:document>""",
        )
        archive.writestr(
            "word/settings.xml",
            f'<w:settings xmlns:w="{namespace}"><w:trackChanges/></w:settings>',
        )

    docpdf.clean_docx(src, dst)
    with zipfile.ZipFile(dst) as archive:
        doc = etree.fromstring(archive.read("word/document.xml"))
        settings = etree.fromstring(archive.read("word/settings.xml"))

    assert not doc.findall(".//{*}ins") and not doc.findall(".//{*}del")
    assert not settings.findall(".//{*}trackChanges")
    assert len(doc.findall(".//{*}tr")) == 1
    assert b"deleted" not in etree.tostring(doc)
    paragraphs = [
        "".join(t.text or "" for t in p.findall(".//{*}t"))
        for p in doc.findall(".//{*}p")
    ]
    assert paragraphs == ["insertedplain", "firstsecond", "kept"]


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
