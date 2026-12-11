"""fsutil helpers."""

from toolkit_engine import fsutil


def test_dedupe_filenames_avoids_collisions_with_numbered_inputs():
    names = ["a (2).pdf", "/first/a.pdf", "/second/a.pdf"]
    assert fsutil.dedupe_filenames(names) == ["a (2).pdf", "a.pdf", "a (3).pdf"]
