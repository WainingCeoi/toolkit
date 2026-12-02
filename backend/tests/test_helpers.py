"""fsutil and picker helpers."""

import subprocess

from toolkit_engine import fsutil, picker


def test_natural_sort_key_survives_non_decimal_digits():
    # Superscript/circled digits are isdigit() but int() rejects them.
    assert fsutil.natural_sort_key("page²") == ["page²"]
    assert fsutil.natural_sort_key("①") == ["①"]
    sorted(["a²", "a1", "a"], key=fsutil.natural_sort_key)  # no crash


def test_dedupe_filenames_disambiguates_collisions():
    assert fsutil.dedupe_filenames(["a.pdf", "a.pdf", "b.pdf", "a.pdf"]) == [
        "a.pdf",
        "a (2).pdf",
        "b.pdf",
        "a (3).pdf",
    ]
    assert fsutil.dedupe_filenames(["/x/a.docx", "/y/a.docx"]) == [
        "a.docx",
        "a (2).docx",
    ]


def test_dedupe_filenames_avoids_collisions_with_numbered_inputs():
    for names in (
        ["a.pdf", "a.pdf", "a (2).pdf"],
        ["a (2).pdf", "a.pdf", "a.pdf"],
        ["a.pdf", "a.pdf", "a (2).pdf", "a (2).pdf", "a.pdf"],
    ):
        unique = fsutil.dedupe_filenames(names)
        assert len(unique) == len(names)
        assert len(set(unique)) == len(names)
        assert unique[0] == names[0]


def test_applescript_str_escapes_quotes_and_backslashes():
    assert picker._applescript_str("/a/b") == '"/a/b"'
    assert picker._applescript_str('a"b') == '"a\\"b"'
    assert picker._applescript_str("a\\b") == '"a\\\\b"'


def test_pick_folder_shows_packages_only_when_asked(monkeypatch, tmp_path):
    scripts = []

    def fake_run(cmd, **kwargs):
        scripts.append(cmd[cmd.index("-e") + 1])
        return subprocess.CompletedProcess(cmd, 0, stdout="/x/A.photoslibrary/\n")

    monkeypatch.setattr(picker.subprocess, "run", fake_run)
    assert picker.pick_folder(str(tmp_path)) == "/x/A.photoslibrary"
    assert picker.pick_folder(str(tmp_path), packages=True) == "/x/A.photoslibrary"
    assert "showing package contents true" not in scripts[0]
    assert scripts[1].endswith(" showing package contents true)")
    assert all(str(tmp_path) in script for script in scripts)


def test_pick_folder_gives_up_on_a_dialog_nobody_dismisses(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        raise subprocess.TimeoutExpired(cmd, seen["timeout"])

    monkeypatch.setattr(picker.subprocess, "run", fake_run)
    assert picker.pick_folder(None) == ""
    assert seen["timeout"] == picker.DIALOG_TIMEOUT
