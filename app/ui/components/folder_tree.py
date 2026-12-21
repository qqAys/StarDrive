"""Per-page directory navigation. Only server-issued, visible nodes are targets."""

from pathlib import Path

from app.ui.components.directory_page import PAGE_SIZES

BATCH = max(PAGE_SIZES)


def list_folders(manager, parent: Path):
    """Explicit expansion reads one level, never child counts or descendants."""
    result = set()
    for entry in manager.iter_directory(str(parent)):
        if entry.type != "dir":
            continue
        child = Path(entry.path)
        if (
            not child.name
            or child.parent != parent
            or child.name != entry.name
            or child.name.startswith(".")
        ):
            raise ValueError("Invalid child folder")
        result.add(child)
    return sorted(result, key=lambda p: (p.name.casefold(), p.name))


class FolderTree:
    def __init__(self):
        self.children: dict[Path, list[Path]] = {}
        self.partial: set[Path] = set()
        self.expanded: set[Path] = set()
        self.limits: dict[Path, int] = {}
        self.visible: dict[str, Path] = {}

    def reveal(self, current: Path, folders, *, partial=False):
        """Seed from the listing without starting any extra backend requests."""
        self.current = current
        self.expanded.update([current, *current.parents])
        for parent in current.parents:
            if parent not in self.children:
                self.partial.add(parent)
        # A malformed snapshot must never introduce a cycle or a foreign branch.
        self.children[current] = sorted(
            (
                p
                for p in folders
                if p.parent == current and p.name and not p.name.startswith(".")
            ),
            key=lambda p: (p.name.casefold(), p.name),
        )
        if partial:
            self.partial.add(current)
        else:
            self.partial.discard(current)

    def toggle(self, path):
        if path in self.expanded:
            self.expanded.remove(path)
        elif path in self.children:
            self.expanded.add(path)
        else:
            return False
        return True

    def load(self, path, children):
        self.children[path] = children
        self.partial.discard(path)
        self.expanded.add(path)

    def rows(self):
        # A restored path may be outside the initial batch or the only known
        # branch of an ancestor. Keep it visible without enumerating siblings.
        trail = {
            child.parent: child
            for child in (self.current, *self.current.parents)
            if child.parts
        }
        rows = []
        self.visible.clear()
        stack = [Path(".")]
        while stack:
            path = stack.pop()
            self.visible[str(path)] = path
            children = self.children.get(path, [])
            limit = self.limits.get(path, BATCH)
            expanded = path in self.expanded
            rows.append(
                dict(
                    path=str(path),
                    name=path.name,
                    depth=len(path.parts),
                    expanded=expanded,
                    leaf=path in self.children
                    and not children
                    and path not in self.partial
                    and path not in trail,
                    more=expanded and (path in self.partial or len(children) > limit),
                )
            )
            if expanded:
                batch = children[:limit]
                if path in trail and trail[path] not in batch:
                    batch.insert(0, trail[path])
                stack.extend(reversed(batch))
        return rows
