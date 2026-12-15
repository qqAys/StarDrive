"""Private, same-origin browser transfer. Paths stay out of request URLs."""

from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from app import globals
from app.services.upload_service import UploadRejected, destination_for, save_upload
from app.storage.base import StorageError, StoragePermissionError

router = APIRouter(prefix="/api")


@router.post("/upload/check")
@router.put("/upload")
async def upload(request: Request):
    user = await globals.get_user_manager().current_user()
    if not user or not user.is_active:
        return JSONResponse({"error": "session"}, 401)

    check = request.method == "POST"
    headers = request.headers
    try:
        destination = destination_for(headers.get("x-upload-destination", ""), user)
        size = headers.get("x-upload-size", "")
        if not size.isascii() or not size.isdigit() or len(size) > 19:
            raise UploadRejected("length")
        try:
            relative = unquote(headers.get("x-upload-path", ""), errors="strict")
        except UnicodeError:
            raise UploadRejected("invalid") from None
        await save_upload(
            destination,
            user,
            relative,
            None if check else request.stream(),
            int(size),
            directory=headers.get("x-upload-directory") == "1",
            overwrite=headers.get("x-upload-overwrite") == "1",
        )
    except (UploadRejected, StorageError, OSError, ClientDisconnect) as error:
        # LocalStorage wraps producer exceptions after cleaning its staging file.
        cause = error.__cause__ if isinstance(error, StorageError) else error
        if isinstance(cause, UploadRejected):
            reason, *details = cause.args
            status = {"exists": 409, "typeConflict": 409, "quota": 413, "stale": 403}
            data = {"error": reason}
            if details:
                data["remaining"] = details[0]
            return JSONResponse(data, status.get(reason, 400))
        if isinstance(error, (StoragePermissionError, PermissionError)):
            return JSONResponse({"error": "denied"}, 403)
        if isinstance(cause, ClientDisconnect):
            return JSONResponse({"error": "interrupted"}, 499)
        return JSONResponse({"error": "storage"}, 503)
    return {"ready": True} if check else {"saved": True}
