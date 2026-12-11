"""Discover and describe operations in the backend's live OpenAPI document."""

import re
from dataclasses import dataclass
from urllib.parse import unquote

from .client import CliError

METHODS = {"get", "put", "post", "delete", "patch", "head", "options", "trace"}
PARAMETER = re.compile(r"(\{[^{}]+\})")


def resolve(value, document, seen=frozenset()):
    """Inline local JSON pointers, leaving a reference at recursive edges."""
    if isinstance(value, list):
        return [resolve(item, document, seen) for item in value]
    if not isinstance(value, dict):
        return value
    ref = value.get("$ref", "")
    if ref.startswith("#/") and ref not in seen:
        target = document
        for key in unquote(ref[2:]).split("/"):
            target = target[key.replace("~1", "/").replace("~0", "~")]
        expanded = resolve(target, document, seen | {ref})
        siblings = {k: v for k, v in value.items() if k != "$ref"}
        return {**expanded, **resolve(siblings, document, seen)}
    return {k: resolve(v, document, seen) for k, v in value.items()}


@dataclass
class Operation:
    method: str
    mounted_path: str
    spec: dict
    path_parameters: list

    @property
    def path(self):
        if self.mounted_path.startswith("/api/"):
            return self.mounted_path[4:]
        return self.mounted_path

    def describe(self, document):
        parameters = resolve(
            [*self.path_parameters, *self.spec.get("parameters", [])], document
        )
        # OpenAPI lets an operation override parameters declared on its path.
        unique = {(p["in"], p["name"]): p for p in parameters}
        return {
            "method": self.method,
            "path": self.path,
            "summary": self.spec.get("summary", ""),
            "description": self.spec.get("description", ""),
            "parameters": list(unique.values()),
            "requestBody": resolve(self.spec.get("requestBody"), document),
            "requires_yes": bool(self.spec.get("x-toolkit-confirm")),
            "x-toolkit-confirm": self.spec.get("x-toolkit-confirm"),
        }


def operations(document):
    return sorted(
        (
            Operation(method.upper(), path, spec, item.get("parameters", []))
            for path, item in document["paths"].items()
            for method, spec in item.items()
            if method in METHODS
        ),
        key=lambda op: (op.path, op.method),
    )


def lookup(catalog, method, path, *, allow_template=False):
    # Match the decoded path the server will route. A slash encoded inside a
    # parameter, or a dot segment normalized by HTTP clients, is ambiguous.
    parts = [unquote(part) for part in path.split("/")]
    if (
        not path.startswith("/")
        or path.startswith("//")
        or any(c in path for c in "?#")
        or any(p in {".", ".."} or "/" in p for p in parts)
    ):
        raise CliError("Use a listed path and pass query values with --query.", 2)
    decoded = "/".join(parts)
    candidates = [op for op in catalog if op.method == method.upper()]
    # Exact matches (including a template requested for inspection) come first.
    candidates.sort(key=lambda op: op.path != decoded)
    for op in candidates:
        pattern = "".join(
            "[^/]+" if PARAMETER.fullmatch(p) else re.escape(p)
            for p in PARAMETER.split(op.path)
        )
        if re.fullmatch(pattern, decoded):
            if not allow_template and op.path == decoded and PARAMETER.search(op.path):
                raise CliError("Fill in the path parameters before calling.", 2)
            prefix = op.mounted_path.removesuffix(op.path)
            return op, prefix + path
    raise CliError(f"Unknown operation {method.upper()} {path}. Run toolkit api.", 2)
