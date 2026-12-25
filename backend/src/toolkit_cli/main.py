"""Command-line entry point for Toolkit."""

import argparse
import json
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import TypedDict

from .client import Client, CliError, check_output, read_response
from .openapi import lookup, operations

GUIDE = """\
  toolkit api                       List mounted operations.
  toolkit api METHOD PATH           Inspect an operation's notes and input schema.
  toolkit call METHOD PATH [flags]  Call it, filling in any path parameters.
  toolkit job wait JOB_ID           Follow a job through completion.

Discover a route with api, inspect it, then call it. For jobs, use the returned
job_id with job wait. Download result.artifact_id with
toolkit call GET /artifacts/ID -o FILE, or add --wait -o FILE to the start call.
Use --json VALUE for a JSON body and --query k=v for query parameters.
Inspect the effect of a guarded operation with api before passing --yes.

Convert a Word document and download the ZIP containing its Markdown
  toolkit call POST /doc-to-markdown --file files=notes.docx --wait -o notes.zip

Use --port 9000 if you started Toolkit with make dev PORT=9000.
All paths refer to files on this Mac. A failed or cancelled job does not undo
completed writes."""


def key_value(raw):
    key, sep, value = raw.partition("=")
    if not sep or not key:
        raise argparse.ArgumentTypeError("expected a nonempty name followed by =value")
    return key, value


class _ParserOptions(TypedDict):
    parents: list[argparse.ArgumentParser]
    color: bool
    allow_abbrev: bool


def local_port(raw: str) -> int:
    if not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= 65535:
        raise argparse.ArgumentTypeError("expected a port from 1 to 65535")
    return int(raw)


def parser():
    address = argparse.ArgumentParser(add_help=False, color=False)
    address.add_argument(
        "--port",
        type=local_port,
        default=argparse.SUPPRESS,
        help="local API port (default: 8000)",
    )
    common = _ParserOptions(parents=[address], color=False, allow_abbrev=False)
    root = argparse.ArgumentParser(
        prog="toolkit",
        description="Drive a running Toolkit backend from the shell.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=GUIDE,
        **common,
    )
    commands = root.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api", help="list or inspect operations", **common)
    api.add_argument("method", metavar="METHOD", nargs="?")
    api.add_argument("path", metavar="PATH", nargs="?")
    call = commands.add_parser("call", help="call an operation", **common)
    call.add_argument("method", metavar="METHOD")
    call.add_argument("path", metavar="PATH")
    call.add_argument(
        "--json", metavar="VALUE", help="inline JSON, @file, or - for stdin"
    )
    for flag, metavar, help_text in (
        ("--query", "K=V", "query parameter"),
        ("--form", "K=V", "multipart text field"),
        ("--file", "FIELD=PATH", "file to upload"),
    ):
        call.add_argument(
            flag,
            metavar=metavar,
            type=key_value,
            action="append",
            default=[],
            help=f"{help_text} (repeatable)",
        )
    call.add_argument(
        "-o", dest="output", metavar="FILE", type=Path, help="download to FILE"
    )
    call.add_argument(
        "--force", action="store_true", help="replace an existing download"
    )
    call.add_argument("--wait", action="store_true", help="wait for a returned job_id")
    call.add_argument(
        "--yes", action="store_true", help="confirm the listed side effect"
    )
    job = commands.add_parser("job", help="follow a job", **common)
    wait = job.add_subparsers(required=True).add_parser(
        "wait", help="poll a job", **common
    )
    wait.add_argument("job_id", metavar="JOB_ID")
    wait.add_argument(
        "--timeout", metavar="SECONDS", type=float, help="waiting time limit"
    )
    return root


def json_body(raw):
    try:
        if raw == "-":
            raw = sys.stdin.read()
        elif raw.startswith("@"):
            raw = Path(raw[1:]).read_text(encoding="utf-8")
        # Encoding explicitly also sends a JSON null body for --json null.
        return json.dumps(json.loads(raw), allow_nan=False).encode("utf-8")
    except (OSError, ValueError) as exc:
        raise CliError(f"Cannot read --json input: {exc}", 2) from exc


def call_operation(client, op, mounted_path, args):
    effect = op.spec.get("x-toolkit-confirm")
    if effect and not args.yes:
        raise CliError(f"{op.method} {args.path} requires --yes. {effect}", 2)
    if args.output is not None:
        check_output(args.output, args.force)
    with ExitStack() as stack:
        inputs = {"params": args.query}
        if args.json is not None:
            if args.form or args.file:
                raise CliError("Choose --json or multipart --form/--file input.", 2)
            inputs["data"] = json_body(args.json)
            inputs["headers"] = {"Content-Type": "application/json"}
        elif args.file or args.form:
            fields = [(key, (None, value)) for key, value in args.form]
            for key, path in args.file:
                try:
                    stream = stack.enter_context(Path(path).open("rb"))
                except OSError as exc:
                    raise CliError(f"Cannot open upload {path}: {exc}", 2) from exc
                fields.append((key, (Path(path).name, stream)))
            inputs["files"] = fields
        with client.request(op.method, mounted_path, **inputs) as response:
            result, is_json = read_response(response, args.output, args.force)
    if args.wait and isinstance(result, dict) and result.get("job_id"):
        return print_job(
            client.wait(result["job_id"], output=args.output, force=args.force)
        )
    if is_json and args.output is not None:
        raise CliError(
            "The response is JSON. -o applies to file responses or to --wait "
            "on a job with an artifact.",
            2,
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0


def print_job(snapshot):
    print(json.dumps(snapshot, ensure_ascii=False))
    return 0 if snapshot["state"] == "done" else 1


def main():
    args = parser().parse_args()
    client = Client(getattr(args, "port", 8000))
    try:
        if args.command == "job":
            return print_job(client.wait(args.job_id, timeout=args.timeout))
        if args.command == "api" and args.method and args.path is None:
            raise CliError("Use toolkit api METHOD PATH to inspect an operation.", 2)
        document = client.get_json("/openapi.json")
        catalog = operations(document)
        if args.command == "api" and args.method is None:
            for op in catalog:
                print(f"{op.method} {op.path}  {op.spec.get('summary', '')}")
            return 0
        op, mounted_path = lookup(
            catalog, args.method, args.path, allow_template=args.command == "api"
        )
        if args.command == "api":
            print(json.dumps(op.describe(document), ensure_ascii=False, indent=2))
            return 0
        return call_operation(client, op, mounted_path, args)
    except CliError as exc:
        print(exc, file=sys.stderr)
        return exc.code
    finally:
        client.session.close()
