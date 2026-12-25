"""FastAPI application factory."""

from __future__ import annotations

import re
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .jobs import JobCapacityError, JobRegistryClosedError
from .routers import (
    depsync,
    docmd,
    docpdf,
    fs,
    gather,
    jobs,
    magnet,
    meta,
    photofilter,
    purge,
    remux,
    subs,
    torrent,
    webpdf,
    whatsapp,
)
from .state import AppState, build_state


def create_app(state: AppState | None = None) -> FastAPI:
    """Build the app; pass ``state`` to inject fakes (tests)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.state = state or build_state()
        yield
        # Jobs first, so their child processes are cleaned up before teardown.
        app.state.state.jobs.shutdown()
        if app.state.state.torrents is not None:
            app.state.state.torrents.close()
        if app.state.state.browser is not None:
            app.state.state.browser.shutdown()
        app.state.state.artifacts.cleanup()

    app = FastAPI(title="Toolkit API", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(JobCapacityError)
    @app.exception_handler(JobRegistryClosedError)
    async def job_unavailable(_request: Request, exc: RuntimeError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc)},
            headers={"Retry-After": "1"},
        )

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        local_peer = request.client and request.client.host in {"127.0.0.1", "::1"}
        # A browser on this Mac can also send requests on behalf of another site.
        origin = request.headers.get("origin")
        local_origin = origin is None or re.fullmatch(
            r"http://(?:127\.0\.0\.1|localhost)(?::[0-9]+)?", origin
        )
        if not local_peer or not local_origin:
            return JSONResponse(
                status_code=403, content={"detail": "Local access only."}
            )
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    def mount_routes(router: APIRouter, prefix: str = "/api") -> None:
        # Publish the docstring's first line in the operation index and the
        # remaining paragraphs as its detailed description.
        for route in router.routes:
            if isinstance(route, APIRoute) and route.description and not route.summary:
                summary, _, notes = route.description.partition("\n")
                route.summary = summary
                route.description = notes.strip()
        app.include_router(router, prefix=prefix)

    for api_router in (
        meta.router,
        fs.router,
        jobs.router,
        magnet.router,
        remux.router,
        gather.router,
        purge.router,
        photofilter.router,
        webpdf.router,
        docpdf.router,
        docmd.router,
        subs.router,
        depsync.router,
        torrent.router,
        whatsapp.router,
    ):
        mount_routes(api_router)
    mount_routes(subs.client_router, prefix="")

    return app


app = create_app()
