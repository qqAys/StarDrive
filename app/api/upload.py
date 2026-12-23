"""Same-origin browser transfer for private and invited uploads. Paths stay out of request URLs."""

import asyncio
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from app import globals
from app.services.upload_service import (
    UploadRejected,
    destination_for,
    direct_upload,
    linked_destination,
    save_upload,
)
from app.storage.base import StorageError, StoragePermissionError

router = APIRouter(prefix="/api")


@router.post("/upload/direct/{action}")
@router.post("/upload/check")
@router.put("/upload")
async def upload(request: Request):
    check = request.method == "POST"
    headers = request.headers
    try:
        key = headers.get("x-upload-destination", "")
        action = request.path_params.get("action")
        destination = linked_destination(key)
        if destination:
            if action or request.session.get("id") != destination.admission.session_id:
                raise UploadRejected("denied")
            user = await destination.check_admission()
        else:
            user = await globals.get_user_manager().current_user()
            if not user or not user.is_active:
                return JSONResponse({"error": "session"}, 401)
            destination = destination_for(key, user)
        if action and action != "start":
            return await _control(
                destination,
                user,
                action,
                headers.get("x-upload-token", ""),
                site_host=request.url.hostname or "",
            )
        size = headers.get("x-upload-size", "")
        if not size.isascii() or not size.isdigit() or len(size) > 19:
            raise UploadRejected("length")
        try:
            relative = unquote(headers.get("x-upload-path", ""), errors="strict")
        except UnicodeError:
            raise UploadRejected("invalid") from None
        include_hidden = headers.get("x-upload-include-hidden") == "1"
        if action == "start":
            if headers.get("x-upload-directory") == "1":
                raise UploadRejected("invalid")
            return await _control(
                destination,
                user,
                action,
                "",
                site_host=request.url.hostname or "",
                relative=relative,
                include_hidden=include_hidden,
                size=int(size),
                overwrite=headers.get("x-upload-overwrite") == "1",
            )
        await save_upload(
            destination,
            user,
            relative,
            None if check else request.stream(),
            int(size),
            directory=headers.get("x-upload-directory") == "1",
            include_hidden=include_hidden,
            overwrite=headers.get("x-upload-overwrite") == "1",
        )
    except (UploadRejected, StorageError, OSError, ClientDisconnect) as error:
        # LocalStorage wraps producer exceptions after cleaning its staging file.
        cause = error.__cause__ if isinstance(error, StorageError) else error
        if isinstance(cause, UploadRejected):
            reason, *details = cause.args
            status = {
                "denied": 403,
                "session": 401,
                "exists": 409,
                "typeConflict": 409,
                "quota": 413,
                "stale": 403,
                "interrupted": 503,
            }
            data = {"error": reason}
            if details and destination and not destination.admission:
                data["remaining"] = details[0]
            return JSONResponse(data, status.get(reason, 400))
        if isinstance(error, (StoragePermissionError, PermissionError)):
            return JSONResponse({"error": "denied"}, 403)
        if isinstance(cause, ClientDisconnect):
            return JSONResponse({"error": "interrupted"}, 499)
        return JSONResponse({"error": "storage"}, 503)
    return {"ready": True} if check else {"saved": True}


async def _control(*args, **kwargs):
    # SDK calls run in threads. Keep the lock until they settle on disconnect.
    task = asyncio.create_task(direct_upload(*args, **kwargs))
    try:
        data = await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise
    return JSONResponse(data, headers={"Cache-Control": "no-store"})
