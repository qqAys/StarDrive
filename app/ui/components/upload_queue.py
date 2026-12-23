from pathlib import Path

from nicegui import ui

from app.config import settings
from app.core.i18n import _
from app.services.file_service import StorageManager
from app.services.storage_config_service import storage_config
from app.services.upload_service import UploadDestination


class UploadQueue(ui.element, component="upload_queue.js"):
    def __init__(
        self, manager: StorageManager, *, invitation: UploadDestination | None = None
    ):
        super().__init__()
        self.manager = manager
        self.invitation = invitation
        self.profile = storage_config.current_profile
        self.destination = None
        self.key = None
        self.on("closed", self.release)
        self._props.update(
            invited=invitation is not None,
            concurrency=settings.UPLOAD_CONCURRENCY,
            checkBytes=settings.UPLOAD_CHECK_MIB * 1024**2,
            directMin=settings.UPLOAD_DIRECT_MIN_KIB * 1024,
            partTimeout=settings.UPLOAD_PART_TIMEOUT_SECONDS * 1000,
        )
        self._props["labels"] = {
            "minimize": _("Minimize"),
            "transfers": _("Transfers"),
            "stay": _("Keep this page open. Reloading or leaving stops the queue."),
            "verifying": _("Verifying parts and quota…"),
            "merging": _("Merging parts…"),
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
            "ignoreHidden": _("Ignore hidden files and folders"),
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
            "all": _("All items"),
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

        if invitation:
            self._props["labels"].update(
                home=invitation.directory.name,
                policy=_(
                    "Existing files are skipped. Hidden files and folders are ignored."
                ),
                quota=_("Not enough space in the destination folder."),
                stale=_("This upload link is no longer available"),
            )

    def release(self, event):
        if event.args == self.key:
            self.destination = None
            self.key = None

    def merging(self, token):
        if not self.is_deleted and self.client.has_socket_connection:
            self.run_method("merging", token)

    def open(self, directory: Path):
        if self.destination is not None:
            self.run_method("restore")
            return
        self.destination = UploadDestination(
            self.manager,
            directory,
            self.profile,
            on_merge=self.merging,
            admission=self.invitation.admission if self.invitation else None,
        )
        self.key = self.destination.register()
        self.run_method(
            "open",
            self.key,
            "." if self.invitation else directory.as_posix(),
            not self.invitation and bool(self.manager.capabilities.direct_upload),
        )
