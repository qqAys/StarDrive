"""One recursive search, owned by a single dialog and advanced one page at a time."""

from dataclasses import dataclass
from datetime import date, tzinfo
from pathlib import PurePosixPath
import re
from threading import Event

from app.schemas.file_schema import FileType
from app.storage.base import StorageError
from app.storage.common.io import finish_io
from app.ui.components.browser_filters import matches_entry, matches_updated_date


def parse_extensions(value: str) -> frozenset[str]:
    """Accept the last suffix with or without a dot, separated by commas."""
    values = set()
    for part in re.split("[,，]", value):
        if not part.strip():
            continue
        suffix = part.strip().removeprefix(".")
        if not suffix or any(c in suffix for c in "./\\*?") or suffix != suffix.strip():
            raise ValueError("invalid_extension")
        values.add(suffix.casefold())
    if value.strip() and not values:
        raise ValueError("invalid_extension")
    return frozenset(values)


@dataclass(frozen=True)
class SearchFilters:
    kind: str = "all"
    extensions: frozenset[str] = frozenset()
    sizes: tuple[float | None, float | None] = (None, None)
    dates: tuple[date | None, date | None] = (None, None)

    @property
    def count(self):
        return sum(
            (
                self.kind != "all",
                bool(self.extensions),
                self.sizes != (None, None),
                self.dates != (None, None),
            )
        )

    def matches(self, item, timezone: tzinfo):
        if self.extensions and (
            item.type != FileType.FILE
            or PurePosixPath(item.name).suffix[1:].casefold() not in self.extensions
        ):
            return False
        return matches_entry(
            item.name, item.type, "", self.kind, item.size, *self.sizes
        ) and matches_updated_date(item.custom_updated_at, self.dates, timezone)


class SearchCursor:
    MAX_RESULTS = 2000

    def __init__(self, manager, path, query, filters, timezone, shown):
        self.manager = manager
        self.path = path
        self.term = query.lower()
        self.filters = filters
        self.timezone = timezone
        # A retry may encounter a different listing order. Skip only published rows.
        self.seen = set(shown)
        self.stop = Event()
        self.stream = None
        self.reading = False
        self.failed = False

    def close(self):
        self.stop.set()
        if not self.reading and self.stream is not None:
            if hasattr(self.stream, "close"):
                self.stream.close()
            self.stream = None

    def _read(self, limit):
        page = []
        try:
            if self.stream is None:
                self.stream = self.manager.iter_search_entries(
                    self.path, self.stop.is_set
                )
            while not self.stop.is_set() and len(page) < limit:
                item = next(self.stream, None)
                if item is None:
                    break
                if (
                    self.term in item.name.lower()
                    and self.filters.matches(item, self.timezone)
                    and item.path not in self.seen
                ):
                    self.seen.add(item.path)
                    page.append(item)
        except (OSError, StorageError):
            # Preserve matches read before an interrupted listing. Never report EOF.
            self.failed = True
        return page

    async def page(self, limit):
        self.reading = True
        try:
            return await finish_io(self._read, limit)
        finally:
            # finish_io waits for any in-flight SDK call before releasing the iterator.
            self.reading = False
            if self.stop.is_set() or self.failed:
                self.close()
