"""Short IDs and deduplication for saved subscriptions."""

from __future__ import annotations

import hashlib
import json
import secrets

ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"


def create_short_id(length: int = 10) -> str:
    """Return a random, confusable-free short id of the given length."""
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(length))


def _normalize_lines(value: str) -> str:
    lines = [
        ln.strip()
        for ln in (value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]
    lines = sorted(ln for ln in lines if ln)
    return "\n".join(lines)


def build_source_hash(
    node_links: str, preferred_ips: str, name_prefix: str, keep_original_host: bool
) -> str:
    """Return a stable SHA-256 of the inputs, order- and whitespace-insensitive."""
    normalized = json.dumps(
        {
            "nodeLinks": _normalize_lines(node_links),
            "preferredIps": _normalize_lines(preferred_ips),
            "namePrefix": (name_prefix or "").strip(),
            "keepOriginalHost": keep_original_host is not False,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
