"""BitTorrent identity comes from the original info bytes."""

from __future__ import annotations

import hashlib

from toolkit_engine.torrent import parse_torrent


def test_parse_torrent_computes_infohash_over_raw_info_bytes():
    # "name" precedes "length" on the wire; sorting decoded keys changes the hash.
    raw_info = b"d4:name5:A.mkv6:lengthi10ee"
    data = b"d4:info" + raw_info + b"e"
    expected = hashlib.sha1(raw_info, usedforsecurity=False).hexdigest()

    assert parse_torrent(data).infohash == expected
