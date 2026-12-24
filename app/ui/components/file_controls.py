from nicegui import ui

from app.core.i18n import _


class FileControls(ui.element, component="file_controls.js"):
    """Client cursor and menu shared by mouse, touch and keyboard."""

    def __init__(self, table, on_command):
        super().__init__()
        self._props.update(
            tableId=table.id,
            revision=0,
            batch=False,
            folders=[],
            loadingFolder=None,
            current=".",
            measuring=False,
            labels={
                "files": _("My files"),
                "search": _("Search all files"),
                "shares": _("Share links"),
                "uploads": _("Upload links"),
                "collect": _("Create upload link"),
                "expand": _("Expand folder"),
                "collapse": _("Collapse folder"),
                "more": _("Load more folders"),
                "storage": _("Storage"),
                "quota": _("Quota"),
                "used": _("Used"),
                "calculate": _("Calculate usage"),
                "measuring": _("Calculating..."),
                "list": _("List view"),
                "grid": _("Grid view"),
                "close": _("Close"),
                "open": _("Open"),
                "preview": _("Preview file"),
                "download": _("Download"),
                "share": _("Create share link"),
                "rename": _("Rename"),
                "move": _("Move"),
                "copy": _("Copy path"),
                "info": _("Details"),
                "delete": _("Delete"),
            },
        )
        self.on("command", on_command)
