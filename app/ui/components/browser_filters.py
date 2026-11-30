"""Pure predicates for already loaded current-directory metadata."""

from datetime import date, datetime
from math import isfinite
import re

from app.schemas.file_schema import FileType


def matches_entry(
    name: str,
    entry_type: FileType | str,
    query: str = "",
    entry_filter: FileType | str = "all",
    size: int | None = None,
    minimum: float | None = None,
    maximum: float | None = None,
) -> bool:
    if minimum is not None or maximum is not None:
        if entry_type != FileType.FILE or size is None:
            return False
        if minimum is not None and size < minimum:
            return False
        if maximum is not None and size > maximum:
            return False
    return query.casefold() in name.casefold() and (
        entry_filter == "all" or entry_type == entry_filter
    )


def parse_size_range(minimum, maximum) -> tuple[float | None, float | None]:
    """Validate optional MiB bounds and convert them to bytes."""
    bounds = []
    for value in (minimum, maximum):
        if value is None or str(value).strip() == "":
            bounds.append(None)
            continue
        try:
            size = float(value) * 1024**2
        except (ValueError, TypeError, OverflowError):
            raise ValueError("invalid_size") from None
        if not isfinite(size) or size < 0:
            raise ValueError("invalid_size")
        bounds.append(size)
    lower, upper = bounds
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("reversed_range")
    return lower, upper


def parse_date_range(start, end) -> tuple[date | None, date | None]:
    """Accept exact calendar dates; empty bounds disable that side."""
    bounds = []
    for value in (start, end):
        if value is None or value == "":
            bounds.append(None)
            continue
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            raise ValueError("invalid_date")
        try:
            bounds.append(date.fromisoformat(value))
        except ValueError:
            raise ValueError("invalid_date") from None
    lower, upper = bounds
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("reversed_range")
    return lower, upper


def matches_updated_date(timestamp, bounds, timezone) -> bool:
    """Compare local calendar days, including DST days and the entire end day."""
    lower, upper = bounds
    if lower is None and upper is None:
        return True
    if timestamp is None:
        return False
    try:
        day = datetime.fromtimestamp(timestamp, tz=timezone).date()
    except (ValueError, TypeError, OverflowError, OSError):
        return False
    return (lower is None or day >= lower) and (upper is None or day <= upper)
