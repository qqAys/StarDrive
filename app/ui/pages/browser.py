import asyncio

from fastapi.responses import RedirectResponse
from nicegui import APIRouter, app, background_tasks, ui

from app.core.i18n import _
from app.security.guards import require_user
from app.services.file_service import create_user_storage_manager, get_user_last_path
from app.ui.components.base import BaseLayout
from app.ui.components.table import FileBrowserTable

this_page_routes = "/home"


@app.get("/")
def index():
    """Redirect root path to the home page."""
    return RedirectResponse(f"{this_page_routes}/")


@app.get(this_page_routes)
def browser_index():
    """Redirect base home route to its index page."""
    return RedirectResponse(f"{this_page_routes}/")


router = APIRouter(prefix=this_page_routes)


@router.page(
    "/",
    viewport="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content",
)
@require_user
async def index():
    """
    Render the user's home file browser page.

    This page displays a file browser initialized at the user's last visited directory (if available),
    along with an upload dialog for adding new files.
    """
    async with BaseLayout().render(
        header=True,
        footer=True,
        args={"title": _("Home")},
    ) as (header, footer):
        current_user = header.get_user()
        file_manager = create_user_storage_manager(current_user.id)

        # Determine initial path: use last visited path or root
        user_last_path = get_user_last_path()
        initial_path = "" if user_last_path is None else f"./{user_last_path}"

        footer_container = footer.inject().classes("sd-file-shortcuts")

        # Initialize and render the file browser
        file_browser_component = FileBrowserTable(
            file_manager=file_manager,
            current_user=current_user,
            target_path=initial_path,
            footer_container=footer_container,
        )
        # Include fast listings in the first response without waiting for a
        # WebSocket round trip. Slow I/O continues in the original page slot.
        slot = ui.context.slot

        async def first_page():
            with slot:
                await file_browser_component.refresh()

        listing = background_tasks.create(first_page(), name="initial file listing")
        done, _pending = await asyncio.wait({listing}, timeout=0.05)
        if done:
            listing.result()
