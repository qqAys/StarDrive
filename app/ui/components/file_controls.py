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
            labels={
                "open": _("Open"),
                "preview": _("Preview file"),
                "download": _("Download"),
                "share": _("Share"),
                "rename": _("Rename"),
                "move": _("Move"),
                "copy": _("Copy path"),
                "info": _("Details"),
                "delete": _("Delete"),
            },
        )
        self.on("command", on_command)
