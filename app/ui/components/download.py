import json

from nicegui import ui

from app import globals
from app.schemas.file_schema import FileSource, FileType
from app.services.file_service import StorageManager, generate_download_url


async def download_file(manager: StorageManager, path: str, name: str):
    user = await globals.get_user_manager().current_user()
    if not user or not user.is_active or user.id != manager.user_id:
        return
    url = await generate_download_url(
        current_user=user,
        target_path=path,
        name=name,
        type_=FileType.FILE,
        source=FileSource.DOWNLOAD,
    )
    if not url:
        return
    if not manager.capabilities.direct_download:
        ui.navigate.to(url)
        return
    ui.run_javascript(f"({_DOWNLOAD})({json.dumps(url)})")


# Probe from the browser, not the VPS. Never buffer the download in a Blob.
_DOWNLOAD = """
async path => {
    const relay = (window.path_prefix || "") + path;
    const link = document.createElement("a");
    link.rel = "noreferrer";
    link.href = relay;
    try {
        const response = await fetch(relay, {method: "POST", cache: "no-store"});
        const plan = await response.json();
        if (response.ok && plan.mode === "direct") {
            const probe = await fetch(plan.url, {
                credentials: "omit", referrerPolicy: "no-referrer", redirect: "error",
                headers: {Range: "bytes=0-0"}, signal: AbortSignal.timeout(5000)
            });
            await probe.body?.cancel();
            if (probe.status === 206 &&
                probe.headers.get("Content-Disposition")?.startsWith("attachment")) {
                link.href = plan.url;
            }
        }
    } catch {
        // CORS, private endpoints and older browsers use the same-origin GET.
    }
    link.click();
}
"""
