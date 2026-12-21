"""One browser's sequential driver cursor with disk-backed random access."""

import sqlite3
from itertools import chain, islice

from app.ui.components.browser_filters import matches_entry, matches_updated_date
from app.ui.components.directory_page import PAGE_SIZES, format_rows


def _record(item):
    return dict(
        raw_name=item.name,
        type=item.type,
        path=item.path,
        extension=item.extension or "-",
        metadata_updated_at=item.custom_updated_at,
        metadata_size=item.size,
    )


def open_directory(manager, path):
    local = getattr(manager, "local_path", None)
    directory = (
        local(str(path))
        if callable(local) and hasattr(type(manager), "iter_directory")
        else None
    )
    stamp = directory.stat().st_mtime_ns if directory else None
    stream = (
        manager.iter_directory(str(path))
        if hasattr(type(manager), "iter_directory")
        else iter(manager.list_files(str(path)))
    )
    try:
        head = list(islice(stream, max(PAGE_SIZES) + 1))
        if len({p.path for p in head}) != len(head):
            raise ValueError("Ambiguous directory entry")
        if len(head) <= max(PAGE_SIZES):
            return [_record(item) for item in head]
        return DirectoryCursor(stream, head, directory, stamp)
    except BaseException:
        if hasattr(stream, "close"):
            stream.close()
        raise


class DirectoryCursor:
    # Connection and iterator are accessed serially under the page refresh lock.
    def __init__(self, stream, head, directory, stamp):
        # Share the bounded initial read with the sidebar without consuming the cursor.
        self.initial_folders = [item.path for item in head if item.type == "dir"]
        self.directory = directory
        self.stamp = stamp
        self.stream = stream
        self.items = chain(head, stream)
        self.complete = False
        self.count = 0
        self.order = None
        self.db = sqlite3.connect("", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            PRAGMA cache_size=-512;
            PRAGMA temp_store=FILE;
            CREATE TABLE entries(raw_name TEXT, type TEXT, path TEXT UNIQUE, extension TEXT,
                metadata_updated_at REAL, metadata_size INTEGER, folded TEXT, suffix TEXT);
        """
        )

    def close(self):
        if hasattr(self.stream, "close"):
            self.stream.close()
        self.db.close()

    def _read(self, limit, obsolete):
        while not self.complete and (limit is None or self.count < limit):
            if obsolete():
                return
            item = next(self.items, None)
            if item is None:
                self.complete = True
                break
            self.db.execute(
                "INSERT INTO entries VALUES(?,?,?,?,?,?,?,?)",
                (
                    *_record(item).values(),
                    item.name.casefold(),
                    (item.extension or "-").casefold(),
                ),
            )
            self.count += 1
        self.db.commit()

    def page(self, requested, filters, timezone, locate=None, obsolete=lambda: False):
        """Unsorted pages read one extra entry. Global operations finish enumeration once."""
        size = requested.get("rowsPerPage")
        if type(size) is not int or size not in PAGE_SIZES:
            size = 15
        page = requested.get("page")
        page = max(1, min(page, self.count // size + 1)) if type(page) is int else 1
        fields = {
            "name": "folded",
            "extension": "suffix",
            "size": "metadata_size",
            "updated_at": "coalesce(metadata_updated_at,0)",
        }
        field = requested.get("sortBy")
        field = field if isinstance(field, str) and field in fields else None
        desc = requested.get("descending") is True
        name, kind, sizes, dates = filters
        global_query = (
            field
            or locate
            or name
            or kind != "all"
            or any(x is not None for x in sizes + dates)
        )
        self._read(None if global_query else page * size + 1, obsolete)
        if obsolete():
            return None
        if self.directory and self.directory.stat().st_mtime_ns != self.stamp:
            raise ValueError("Directory changed during listing")
        source = "entries"
        count = self.count
        if global_query:
            key = (field or "name", desc, filters)
            if self.order != key:

                def matches(raw, typ, size, stamp):
                    return matches_entry(
                        raw, typ, name, kind, size, *sizes
                    ) and matches_updated_date(stamp, dates, timezone)

                self.db.create_function("matches", 4, matches)
                direction = "DESC" if desc else "ASC"
                order = ", ".join(
                    f"{col} {direction}"
                    for col in (fields[field or "name"], "folded", "raw_name")
                )
                self.db.execute("DROP TABLE IF EXISTS ordered")
                self.db.execute(
                    f"""CREATE TABLE ordered AS SELECT * FROM entries
                    WHERE matches(raw_name,type,metadata_size,metadata_updated_at)
                    ORDER BY type, {order}"""
                )
                self.db.commit()
                self.order = key
            source = "ordered"
            count = self.db.execute("SELECT count(*) FROM ordered").fetchone()[0]
            if locate:
                found = self.db.execute(
                    "SELECT rowid FROM ordered WHERE path=?", (locate,)
                ).fetchone()
                if found:
                    page = (found[0] - 1) // size + 1
            field = field or "name"
        page = max(1, min(page, (count + size - 1) // size))
        rows = self.db.execute(
            f"""SELECT raw_name,type,path,extension,metadata_updated_at,metadata_size
                FROM {source} WHERE rowid>? ORDER BY rowid LIMIT ?""",
            ((page - 1) * size, size),
        )
        return format_rows([dict(row) for row in rows], timezone), dict(
            page=page, rowsPerPage=size, rowsNumber=count, sortBy=field, descending=desc
        )
