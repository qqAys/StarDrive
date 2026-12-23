"""Deep directory navigation stays inside the sidebar scroll area."""

from playwright.sync_api import expect
from workspace_benchmark import data, out, run


def check(page):
    root = next(
        f.parent
        for f in data.rglob("original.txt")
        if f.read_text() == "original-admin"
    )
    path = "Local100"
    for level in range(20):
        path += f"/level-{level}"
    (root / path).mkdir(parents=True)
    sidebar = page.locator(".sd-sidebar")
    for part in path.split("/"):
        sidebar.get_by_text(part, exact=True).click()
    page.reload()
    active = sidebar.locator(".sd-folder [aria-current]")
    expect(active).to_contain_text("level-19")
    page.wait_for_function(
        """() => {
      const pane = document.querySelector('.sd-sidebar-scroll');
      return pane && pane.scrollLeft>0;
    }"""
    )
    assert sidebar.evaluate(
        """sidebar => {
      const pane = sidebar.querySelector('.sd-sidebar-scroll').getBoundingClientRect();
      const rows = Array.from(sidebar.querySelectorAll('.sd-folder[data-path^="Local100/"]'),
        row => row.getBoundingClientRect());
      return rows.length===20 && rows.every((row,i)=>!i || row.left>rows[i-1].left)
        && rows.at(-1).right <= pane.right+1 && rows.at(-1).left >= pane.left
        && sidebar.scrollWidth===sidebar.clientWidth;
    }"""
    )
    sidebar.screenshot(path=out / "tree.png")


if __name__ == "__main__":
    run(check)
