"""Page a complete, user-scoped listing. No backend cursor is implied."""

from app.services.file_service import get_file_icon
from app.utils.size import bytes_to_human_readable
from app.utils.time import timestamp_to_human_readable

ICON_COLORS = {
    "folder": "amber-8",
    "picture_as_pdf": "red-6",
    "image": "teal-6",
    "table_chart": "green-7",
    "folder_zip": "orange-7",
    "audiotrack": "purple-5",
    "movie": "pink-5",
}
PAGE_SIZES = (15, 30, 60, 100)


def list_directory(manager, path):
    return [
        dict(
            raw_name=p.name,
            type=p.type,
            path=p.path,
            extension=p.extension or "-",
            metadata_updated_at=p.custom_updated_at,
            metadata_size=p.size,
        )
        for p in manager.list_files(str(path))
    ]


def directory_page(rows, requested, timezone, *, locate=None):
    """Use raw values, a stable name tie-break and bounded pages, even for malformed requests."""
    field = requested.get("sortBy")
    if field not in ("name", "extension", "updated_at", "size"):
        field = "name"
    descending = requested.get("descending") is True
    size = requested.get("rowsPerPage")
    if type(size) is not int or size not in PAGE_SIZES:
        size = 15
    page = requested.get("page")
    page = max(1, min(page if type(page) is int else 1, (len(rows) + size - 1) // size))

    def key(row):
        name = row["raw_name"]
        primary = {
            "name": name.casefold(),
            "extension": row.get("extension", "-").casefold(),
            "updated_at": row.get("metadata_updated_at") or 0,
            "size": row.get("metadata_size", 0),
        }[field]
        return primary, name.casefold(), name

    ordered = sorted(rows, key=key, reverse=descending)
    ordered.sort(key=lambda row: row["type"] != "dir")
    if locate:
        for index, row in enumerate(ordered):
            if row["path"] == locate:
                page = index // size + 1
                break
    offset = (page - 1) * size
    visible = []
    for row in ordered[offset : offset + size]:
        icon = get_file_icon(row["type"], row.get("extension", "-"))
        row.update(
            name=row["raw_name"],
            icon=icon,
            icon_color=ICON_COLORS.get(icon, "primary"),
            size=(
                bytes_to_human_readable(row.get("metadata_size", 0))
                if row["type"] == "file"
                else "—"
            ),
            updated_at=(
                timestamp_to_human_readable(row.get("metadata_updated_at"), timezone)
                if row.get("metadata_updated_at")
                else "—"
            ),
        )
        visible.append(row)
    return visible, dict(
        page=page,
        rowsPerPage=size,
        rowsNumber=len(rows),
        sortBy=field,
        descending=descending,
    )
