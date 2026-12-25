"""Locate and update literal GitHub Actions versions without reformatting YAML."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterator
from concurrent.futures import Executor
from dataclasses import dataclass
from pathlib import Path

import yaml
from packaging.version import Version

from .runtime_releases import RuntimeReleases

# Each setup action defines its own input. An arbitrary "version" may be anything.
_SETUP = {
    "astral-sh/setup-uv": ("uv", "version"),
    "oven-sh/setup-bun": ("Bun", "bun-version"),
    "pnpm/action-setup": ("pnpm", "version"),
    "actions/setup-node": ("Node.js", "node-version"),
}
_FILES = {
    "oven-sh/setup-bun": ("bun-version-file", ".bun-version"),
    "actions/setup-python": ("python-version-file", ".python-version"),
    "actions/setup-node": ("node-version-file", None),
    "astral-sh/setup-uv": ("version-file", None),
}
_ACTION = re.compile(r"([\w-]+/[\w.-]+(?:/[\w.-]+)*)@(.+)", re.ASCII)
_VERSION = re.compile(r"v?[0-9]{1,8}(?:\.[0-9]{1,8}){0,2}")
_SHA = re.compile(r"[a-fA-F0-9]{40}")
_COMMENT = re.compile(r"[ \t]+#[ \t]*(v?[0-9]+(?:\.[0-9]+){0,2})(?=\s|$)")


@dataclass(frozen=True)
class _Pin:
    name: str
    table: str
    value: str
    start: int
    comment: re.Match | None = None


def _fields(node: yaml.Node | None) -> dict[str, yaml.Node]:
    if node is None:
        return {}
    if not isinstance(node, yaml.MappingNode):
        raise ValueError
    fields = {}
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode) or key.value in fields:
            raise ValueError
        fields[key.value] = value
    return fields


def _literal(text: str, node: yaml.Node) -> tuple[str, int, int]:
    """Return the literal, where its value starts and where a comment can follow."""
    if (
        isinstance(node, yaml.ScalarNode)
        and node.style in (None, "'", '"')
        and node.start_mark is not None
        and node.end_mark is not None
    ):
        quote = node.style or ""
        start, end = node.start_mark.index, node.end_mark.index
        if text[start:end] == quote + node.value + quote:
            return node.value, start + len(quote), end
    return "", 0, 0


def _pins(
    text: str, root: Path, pin_files: set[Path], warnings: list[str]
) -> Iterator[_Pin]:
    # An alias may share its source with unrelated jobs or settings.
    if "*" in text and any(isinstance(t, yaml.AliasToken) for t in yaml.scan(text)):
        warnings.append("workflow: YAML aliases are not supported")
        return
    workflow = _fields(yaml.compose(text, Loader=yaml.BaseLoader))
    for job, config in _fields(workflow["jobs"]).items():
        fields = _fields(config)
        if "uses" in fields:
            target, _, _ = _literal(text, fields["uses"])
            if not target.startswith("./"):
                warnings.append(f"jobs.{job}.uses: unsupported action reference")
        steps = fields.get("steps")
        if steps is None:
            continue
        if not isinstance(steps, yaml.SequenceNode):
            raise ValueError
        for index, item in enumerate(steps.value):
            step = _fields(item)
            at = f"jobs.{job}.steps[{index}]"
            if "parallel" in step:
                warnings.append(f"{at}.parallel: unsupported action reference")
            uses = step.get("uses")
            if uses is None:
                continue
            literal, start, end = _literal(text, uses)
            if literal.startswith(("./", "docker://")):
                continue
            action = _ACTION.fullmatch(literal)
            if not action:
                warnings.append(f"{at}.uses: unsupported action reference")
                continue
            name, ref = action.groups()
            if _VERSION.fullmatch(ref) or _SHA.fullmatch(ref):
                comment = _COMMENT.match(text, end)
                yield _Pin(name, f"{at}.uses", ref, start + action.start(2), comment)
            else:
                warnings.append(f"{at}.uses: unsupported action reference")

            inputs = _fields(step.get("with"))
            setup = _SETUP.get(name.lower())
            if setup and setup[1] in inputs:
                tool, key = setup
                value, start, _ = _literal(text, inputs[key])
                table = f"{at}.with.{key}"
                if _VERSION.fullmatch(value):
                    yield _Pin(tool, table, value, start)
                else:
                    warnings.append(f"{table}: dynamic or unsupported version")
            elif source := _FILES.get(name.lower()):
                key, expected = source
                if key in inputs:
                    filename, _, _ = _literal(text, inputs[key])
                    file = root / filename
                    if file.name != expected or file not in pin_files:
                        warnings.append(f"{at}.with.{key}: unsupported version file")


def _precision(latest: str, old: str) -> str:
    """Keep a floating major/minor floating, and an exact version exact."""
    return ".".join(latest.split(".")[: old.count(".") + 1])


def _check(pin: _Pin, releases: RuntimeReleases) -> dict | None:
    old = pin.value
    hashes = {}
    if "/" not in pin.name:
        tool = "node" if pin.name == "Node.js" else pin.name.lower()
        latest = releases.tool(tool)
        new = ("v" if old.startswith("v") else "") + _precision(latest, old)
    else:
        repo = "/".join(pin.name.split("/")[:2])
        latest = releases.action(repo)
        if _SHA.fullmatch(old):
            tags = releases.action_tags(repo, latest)
            sha = old.lower()
            if sha == tags[latest]:
                return None
            # Moving major tags cannot identify the release of an older commit.
            versions = [
                t for t, commit in tags.items() if commit == sha and t.count(".") == 2
            ]
            if not versions:
                raise ValueError("cannot verify pinned version")
            old = max(versions, key=Version)
            new = latest
            hashes = {"old_sha": pin.value, "new_sha": tags[latest]}
        else:
            if latest.count(".") < old.count("."):
                raise ValueError("cannot verify pinned version")
            new = _precision(latest, old)
            if Version(new) <= Version(old):
                return None
            # Avoid inventing a major or minor alias the publisher never made.
            if new != latest:
                tags = releases.action_tags(repo, latest)
                if tags.get(new) != tags[latest]:
                    new = latest
    if Version(new) <= Version(old):
        return None
    return {
        "name": pin.name,
        "table": pin.table,
        "old": old,
        "new": new,
        "major": Version(old).major != Version(new).major,
        **hashes,
    }


def scan(
    path: Path,
    releases: RuntimeReleases,
    pin_files: set[Path],
    lookups: Executor | None,
    is_cancelled: Callable[[], bool] | None,
) -> dict:
    warnings: list[str] = []
    try:
        text = path.read_text(encoding="utf-8", newline="")
        pins = list(_pins(text, path.parents[2], pin_files, warnings))
    except OSError, KeyError, ValueError, RecursionError, yaml.YAMLError:
        # Parser messages can contain lines with credentials from the workflow.
        return {"error": "Invalid GitHub Actions workflow."}

    def check(pin: _Pin) -> dict | str | None:
        if is_cancelled and is_cancelled():
            return None
        try:
            return _check(pin, releases)
        except ValueError as exc:
            return f"{pin.table} ({pin.name}): {exc}"

    results = lookups.map(check, pins) if lookups else map(check, pins)
    bumps = []
    edits = []
    for pin, result in zip(pins, results, strict=True):
        if isinstance(result, str):
            warnings.append(result)
        elif result:
            bumps.append(result)
            value = result.get("new_sha", result["new"])
            edits.append((pin.start, pin.start + len(pin.value), value))
            if "new_sha" in result and pin.comment:
                # A leading number in an unrelated comment is not a tag.
                tag = pin.comment[1]
                current = _precision(result["old"], tag)
                if current.removeprefix("v") == tag.removeprefix("v"):
                    edits.append((*pin.comment.span(1), result["new"]))
    return {
        "bumps": bumps,
        "warnings": warnings,
        "workflow_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "workflow_edits": edits,
    }


def apply(text: str, preview: dict) -> str | None:
    """Use only offsets and versions from the server's completed scan."""
    if hashlib.sha256(text.encode()).hexdigest() != preview["workflow_sha256"]:
        return None
    for start, end, value in sorted(preview["workflow_edits"], reverse=True):
        text = text[:start] + value + text[end:]
    return text
