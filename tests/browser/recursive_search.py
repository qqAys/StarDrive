"""Recursive search in the isolated workspace fixture. See tests/browser/README.md."""

from playwright.sync_api import expect
from workspace_benchmark import data, out, run


def check(p):
    print(p.context.browser.version, flush=True)
    dialog = p.locator(".sd-search")
    rows = dialog.locator(".q-list .q-item")
    name = dialog.locator("input").first
    extensions = dialog.get_by_label("Extensions (pdf, txt)")
    start = dialog.get_by_label("Updated on or after (YYYY-MM-DD)")
    end = dialog.get_by_label("Updated on or before (YYYY-MM-DD)")
    minimum = dialog.get_by_label("Minimum size (MiB)")
    maximum = dialog.get_by_label("Maximum size (MiB)")

    def button(label):
        return dialog.get_by_role("button", name=label, exact=True)

    def open_scope(scope):
        p.get_by_role("button", name="Search scope", exact=True).click()
        p.get_by_text(scope, exact=True).click()
        button("Filters").click()

    def snapshot(label):
        assert dialog.evaluate(
            "e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth"
        )
        p.screenshot(path=out / (label + ".png"))

    p.locator("tbody").get_by_text("Local100", exact=True).click()
    expect(p.locator("tbody tr").first).to_contain_text("item-")
    open_scope("Include subfolders")
    expect(dialog).to_contain_text("Search from Local100")
    extensions.fill(".TXT, pdf")
    minimum.fill("1")
    maximum.fill("0")
    expect(dialog).to_contain_text("Minimum size must not exceed maximum size.")
    minimum.fill("0")
    start.fill("2025-02-29")
    expect(dialog).to_contain_text("Enter a valid date in YYYY-MM-DD format.")
    start.fill("2000-01-01")
    end.fill("1999-01-01")
    expect(dialog).to_contain_text("Start date must not exceed end date.")
    end.fill("2099-01-01")
    expect(rows).to_have_count(30)
    snapshot("filters")
    # Mutate only this fixture's directory between pages to invalidate the listing.
    directory = next(data.rglob("Local100"))
    (directory / "changed.log").touch()
    dialog.locator(".q-scrollarea__container").evaluate("e=>e.scrollTop=e.scrollHeight")
    expect(dialog).to_contain_text("Results are incomplete. Retry to continue.")
    expect(rows).to_have_count(30)
    snapshot("retry")
    button("Retry search").click()
    expect(rows).to_have_count(60)
    assert len(set(rows.all_text_contents())) == 60
    assert all("Local100/" in text for text in rows.all_text_contents())
    name.fill("item-00087")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text(["Local100/item-00087.txt"])
    button("Filters (3)").click()
    expect(dialog).to_contain_text("pdf, txt")
    snapshot("summary")
    p.context.set_offline(True)
    p.wait_for_function("!window.socket.connected")
    p.context.set_offline(False)
    p.wait_for_function("window.socket.connected")
    expect(name).to_have_value("item-00087")
    button("Filters (3)").click()
    expect(start).to_have_value("2000-01-01")
    expect(end).to_have_value("2099-01-01")
    expect(minimum).to_have_value("0")
    expect(maximum).to_have_value("0")
    expect(extensions).to_have_value(".TXT, pdf")
    extensions.fill("csv")
    expect(dialog).to_contain_text("No matching results")
    button("Reset filters").click()
    expect(name).to_have_value("")
    expect(extensions).to_have_value("")
    expect(rows).to_have_count(0)
    button("Close").click()
    expect(dialog).to_have_count(0)

    p.set_viewport_size(dict(width=390, height=844))
    open_scope("All my files")
    expect(dialog).to_contain_text("Search from My files")
    extensions.fill("PDF, md")
    expect(rows).to_have_count(2)
    expect(dialog).to_contain_text("Notes.md")
    expect(dialog).to_contain_text("Proposal.pdf")
    snapshot("mobile")
    dialog.get_by_text("All items", exact=True).click()
    p.get_by_role("option", name="Folders only").click()
    expect(extensions).to_be_disabled()
    expect(extensions).to_have_value("")
    expect(dialog).to_contain_text("Size and extension filters only apply to files.")
    expect(dialog).to_contain_text("Local100")
    snapshot("folders")
    p.set_viewport_size(dict(width=320, height=568))
    button("Reset filters").click()
    expect(extensions).to_be_enabled()
    extensions.fill("md")
    expect(rows).to_have_count(1)
    snapshot("small")
    button("Preview file").click()
    expect(p.locator(".sd-preview")).to_contain_text("Notes.md")
    p.keyboard.press("Escape")
    expect(p.locator(".sd-preview")).to_have_count(0)


if __name__ == "__main__":
    run(check)
