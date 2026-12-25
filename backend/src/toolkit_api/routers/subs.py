"""Optimized-IP Subscription: /api/subs management + local /sub links."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel

from subgen import core, netutil

from ..deps import StoreDep

router = APIRouter(prefix="/subs", tags=["subscription"])
client_router = APIRouter(tags=["subscription"])


# --- schemas ---
class GenerateIn(BaseModel):
    node_links: str
    preferred_ips: str
    name_prefix: str = ""
    keep_original_host: bool = True


class CountsOut(BaseModel):
    # None when a legacy payload predates stored counts.
    input_nodes: int | None = None
    endpoints: int | None = None
    output_nodes: int


class SubscriptionOut(BaseModel):
    sub_id: str
    dedup: bool
    loaded: bool = False
    counts: CountsOut
    warnings: list[str]
    preview: list[dict]
    urls: dict[str, str]


class HistoryItemOut(BaseModel):
    id: str
    node_count: int
    name_prefix: str
    created_at: str


def _build_urls(sub_id: str, request: Request) -> dict[str, str]:
    # Use the actual API listener, even when the browser connects through Bun.
    _, port = request.scope["server"]
    base = f"http://127.0.0.1:{port}/sub/{sub_id}"
    return {
        "auto": base,
        "raw (Shadowrocket / V2rayN)": f"{base}?target=raw",
        "clash": f"{base}?target=clash",
        "surge": f"{base}?target=surge",
    }


def _render(sub_id: str, request: Request, nodes: list[dict], target: str):
    # Surge uses this link for updates in both downloads and live subscriptions.
    url = _build_urls(sub_id, request)["surge"] if target == "surge" else ""
    return core.render_subscription(target, nodes, url)


def _counts_from_payload(payload: dict) -> CountsOut:
    nodes = payload.get("nodes", [])
    stored = payload.get("counts")
    return CountsOut(
        input_nodes=stored.get("inputNodes") if stored else None,
        endpoints=stored.get("preferredEndpoints") if stored else None,
        output_nodes=stored.get("outputNodes", len(nodes)) if stored else len(nodes),
    )


# --- /api/subs/... ---
@router.post("/generate", response_model=SubscriptionOut)
def generate(req: GenerateIn, request: Request, store: StoreDep) -> SubscriptionOut:
    """Generate and save a subscription using preferred endpoints.

    Supply one vmess, vless, or trojan link per line, or a base64 subscription.
    Separate host[:port][#remark] entries in preferred_ips with newlines,
    commas, or semicolons. keep_original_host preserves the original Host and
    SNI when replacing servers. Returns sub_id, a preview, and local client
    URLs. Equivalent inputs reuse the saved ID.
    """
    try:
        parsed_nodes = core.parse_node_links(req.node_links)
        parsed_eps = core.parse_preferred_endpoints(req.preferred_ips)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    options = {
        "name_prefix": req.name_prefix,
        "keep_original_host": req.keep_original_host,
    }
    expanded = core.expand_nodes(
        parsed_nodes["nodes"], parsed_eps["endpoints"], options
    )
    counts = {
        "inputNodes": len(parsed_nodes["nodes"]),
        "preferredEndpoints": len(parsed_eps["endpoints"]),
        "outputNodes": len(expanded["nodes"]),
    }
    source_hash = netutil.build_source_hash(
        req.node_links,
        req.preferred_ips,
        req.name_prefix,
        req.keep_original_host,
    )
    existing = store.find_subscription_by_hash(source_hash)
    if existing:
        sub_id, dedup = existing["id"], True
    else:
        sub_id, dedup = netutil.create_short_id(), False
        created_at = datetime.now(UTC).isoformat()
        payload = {
            "version": 1,
            "created_at": created_at,
            "options": options,
            "counts": counts,
            "nodes": expanded["nodes"],
        }
        stored_id = store.save_subscription(
            id=sub_id,
            source_hash=source_hash,
            payload=json.dumps(payload, ensure_ascii=False),
            name_prefix=options["name_prefix"],
            keep_original_host=options["keep_original_host"],
            node_count=len(expanded["nodes"]),
            created_at=created_at,
        )
        # A concurrent identical request may have stored first; use the persisted id.
        if stored_id != sub_id:
            sub_id, dedup = stored_id, True
    counts_out = CountsOut(
        input_nodes=counts["inputNodes"],
        endpoints=counts["preferredEndpoints"],
        output_nodes=counts["outputNodes"],
    )
    preview_nodes = expanded["nodes"]
    if dedup:
        # The hash ignores line order, so only the stored payload matches /sub/{id}.
        record = store.get_subscription(sub_id)
        if record:
            preview_nodes = record["payload"].get("nodes", [])
            counts_out = _counts_from_payload(record["payload"])
    return SubscriptionOut(
        sub_id=sub_id,
        dedup=dedup,
        counts=counts_out,
        warnings=parsed_nodes["warnings"]
        + parsed_eps["warnings"]
        + expanded["warnings"],
        preview=core.summarize_nodes(preview_nodes),
        urls=_build_urls(sub_id, request),
    )


@router.get("/history", response_model=list[HistoryItemOut])
def history(store: StoreDep) -> list[dict]:
    """List the 50 most recently saved subscriptions.

    Returns IDs, node counts, name prefixes, and creation times, newest first.
    """
    return store.list_subscriptions(50)


@router.get("/{sub_id}", response_model=SubscriptionOut)
def load_subscription(
    sub_id: str, request: Request, store: StoreDep
) -> SubscriptionOut:
    """Read a saved subscription's node preview and client URLs.

    Use the returned URLs to subscribe in a client on this Mac.
    """
    record = store.get_subscription(sub_id)
    if not record:
        raise HTTPException(
            status_code=404, detail="That subscription no longer exists."
        )
    nodes = record["payload"].get("nodes", [])
    return SubscriptionOut(
        sub_id=sub_id,
        dedup=False,
        loaded=True,
        counts=_counts_from_payload(record["payload"]),
        warnings=[],
        preview=core.summarize_nodes(nodes),
        urls=_build_urls(sub_id, request),
    )


@router.delete("/{sub_id}")
def delete_subscription(sub_id: str, store: StoreDep) -> dict:
    """Delete a saved subscription.

    Its client URLs stop serving the configuration.
    """
    store.delete_subscription(sub_id)
    return {"ok": True}


@router.get("/{sub_id}/render")
def render_subscription(
    sub_id: str, request: Request, store: StoreDep, target: str = "raw"
) -> Response:
    """Download the rendered configuration for a saved subscription.

    Set target to raw (base64), clash, surge, or json. The configuration
    contains node credentials.
    """
    record = store.get_subscription(sub_id)
    if not record:
        raise HTTPException(
            status_code=404, detail="That subscription no longer exists."
        )
    nodes = record["payload"].get("nodes", [])
    try:
        body, content_type, filename = _render(sub_id, request, nodes, target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=body,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@client_router.get("/sub/{sub_id}")
def serve_subscription(sub_id: str, request: Request, store: StoreDep) -> Response:
    """Serve a saved subscription to a proxy client.

    The client user agent selects the format unless target specifies one.
    Set download=1 for an attachment.
    """
    record = store.get_subscription(sub_id)
    if not record:
        return PlainTextResponse("not found", status_code=404)
    nodes = record["payload"].get("nodes", [])
    target = core.detect_target(
        request.headers.get("User-Agent", ""),
        request.query_params.get("target", ""),
    )
    try:
        body, content_type, filename = _render(sub_id, request, nodes, target)
    except ValueError as exc:
        return PlainTextResponse(str(exc), status_code=400)
    headers = {}
    if request.query_params.get("download", "") == "1":
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(content=body, media_type=content_type, headers=headers)
