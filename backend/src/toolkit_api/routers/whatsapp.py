"""List local WhatsApp chats and export one conversation at a time."""

from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from pathlib import Path
from tempfile import TemporaryFile
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from toolkit_engine import whatsapp

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


class ChatOut(BaseModel):
    id: int
    name: str
    type: Literal["direct", "group"]


class ChatsOut(BaseModel):
    chats: list[ChatOut]


ChatId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class ChatExportIn(BaseModel):
    chat_ids: list[ChatId] = Field(min_length=1, max_length=1)


def get_whatsapp_database_path() -> Path:
    return whatsapp.DATABASE


DatabasePath = Annotated[Path, Depends(get_whatsapp_database_path)]


@router.get("/chats")
def list_chats(response: Response, db_path: DatabasePath) -> ChatsOut:
    """List direct and group WhatsApp chats synced to the backend Mac.

    Use a returned chat ID with POST /whatsapp/chats/export.
    """
    try:
        chats = whatsapp.list_chats(db_path=db_path)
    except whatsapp.WhatsAppDatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    response.headers["Cache-Control"] = "no-store"
    return ChatsOut(chats=[ChatOut(**chat) for chat in chats])


@router.post("/chats/export", response_class=Response)
def export_chats(selection: ChatExportIn, db_path: DatabasePath) -> Response:
    """Download one WhatsApp chat as a ZIP archive.

    Pass one ID from GET /whatsapp/chats in chat_ids. The ZIP contains JSONL
    messages with available reactions and locally accessible media files.
    """
    with ExitStack() as cleanup:
        try:
            archive = cleanup.enter_context(TemporaryFile())
            filename = whatsapp.write_chat_archive(
                selection.chat_ids[0], archive, db_path
            )
            length = archive.tell()
            archive.seek(0)
        except whatsapp.WhatsAppChatNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except whatsapp.WhatsAppDatabaseError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=507,
                detail=(
                    "Unable to create the ZIP. Check disk space and media file "
                    "access on the Toolkit Mac."
                ),
            ) from exc

        response = StreamingResponse(
            iter(partial(archive.read, 1024 * 1024), b""),
            media_type="application/zip",
            headers={
                "Content-Disposition": (
                    f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
                ),
                "Content-Length": str(length),
                "Cache-Control": "no-store",
            },
            background=BackgroundTask(archive.close),
        )
        cleanup.pop_all()
        return response
