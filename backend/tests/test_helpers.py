"""fsutil and picker helpers."""

from toolkit_engine import fsutil, picker


def test_dedupe_filenames_avoids_collisions_with_numbered_inputs():
    names = ["a (2).pdf", "/first/a.pdf", "/second/a.pdf"]
    assert fsutil.dedupe_filenames(names) == ["a (2).pdf", "a.pdf", "a (3).pdf"]


def test_applescript_str_escapes_quotes_and_backslashes():
    assert picker._applescript_str("/a/b") == '"/a/b"'
    assert picker._applescript_str('a"b') == '"a\\"b"'
    assert picker._applescript_str("a\\b") == '"a\\\\b"'
