from pathlib import Path

from nicegui import ui

from app.core.i18n import _
from app.services.file_service import StorageManager
from app.services.storage_config_service import storage_config
from app.services.upload_service import UploadDestination


class UploadQueue(ui.element, component="upload_queue.js"):
    def __init__(self, manager: StorageManager):
        super().__init__()
        self.manager = manager
        self.profile = storage_config.current_profile
        self.destination = None
        self._props["labels"] = {
            "title": _("Upload files and folders"),
            "to": _("Upload to"),
            "home": _("My files"),
            "files": _("Choose files"),
            "folder": _("Choose folder"),
            "drop": _("Drop files or folders here"),
            "hint": _(
                "Folder selection keeps the folder name and skips empty folders."
            ),
            "unsupported": _("Folder selection is unavailable in this browser."),
            "reading": _("Reading folder…"),
            "unreadable": _("Some items could not be read. Check the selection."),
            "ignored": _("Hidden or duplicate items skipped"),
            "empty": _("No files found in this folder."),
            "count": _("Items"),
            "close": _("Close"),
            "remove": _("Remove"),
            "clear": _("Clear list"),
            "start": _("Start upload"),
            "confirm": _("Confirm"),
            "cancel": _("Cancel"),
            "checking": _("Checking destination…"),
            "stop": _("Stop upload"),
            "confirmStop": _("Stop uploading? Saved items will be kept."),
            "retry": _("Retry unfinished"),
            "queued": _("Waiting"),
            "sending": _("Uploading"),
            "saving": _("Saving…"),
            "saved": _("Saved"),
            "failed": _("Failed"),
            "cancelled": _("Cancelled"),
            "exists": _("Skipped existing file"),
            "policy": _(
                "Existing files are skipped. You can replace them after upload."
            ),
            "replace": _("Replace skipped files"),
            "confirmReplace": _(
                "Overwrite all skipped files? Their current contents will be lost."
            ),
            "session": _("Sign in again, then reopen this page."),
            "stale": _("Account or storage changed. Reload this page."),
            "invalid": _("Invalid file or folder name."),
            "length": _("File size changed. Choose the file again."),
            "quota": _("Not enough space. Remaining"),
            "denied": _("Write permission denied."),
            "typeConflict": _("A file and a folder cannot share this path."),
            "storage": _("Could not save. Check storage and retry."),
            "interrupted": _(
                "Upload interrupted. Check the destination before retrying."
            ),
            "tooLarge": _("Request too large. Check the proxy limit."),
            "done": _("Done"),
        }

    def open(self, directory: Path):
        self.destination = UploadDestination(self.manager, directory, self.profile)
        self.run_method(
            "open",
            self.destination.register(),
            directory.as_posix(),
            bool(self.manager.capabilities.direct_upload),
        )
