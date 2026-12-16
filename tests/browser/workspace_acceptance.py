"""Complete workspace, isolated SQLite and local files. Use workspace_benchmark's CLI."""

from playwright.sync_api import expect
from workspace_benchmark import out, run, data, login


def check(p):
    def snap(name):
        p.evaluate(
            "async()=>await Promise.allSettled(document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished))"
        )
        p.screenshot(path=out / (name + ".png"))
        print(name, flush=True)

    def row(name):
        return p.locator("tbody tr").filter(has_text=name).first

    def button(name):
        return p.get_by_role("button", name=name, exact=True)

    cmd = p.locator(".sd-command-list")
    snap("start")
    row("original.txt").click(button="right")
    expect(cmd).to_be_visible()
    expect(cmd.locator("button").first).to_be_focused()
    snap("menu")
    p.keyboard.press("Escape")
    expect(cmd).not_to_be_visible()
    row("original.txt").locator(".sd-more").click()
    cmd.get_by_text("Details", exact=True).click()
    expect(p.locator(".q-dialog")).to_contain_text("Metadata")
    p.keyboard.press("Escape")
    expect(p.locator(".q-dialog")).to_have_count(0)
    row("original.txt").locator(".sd-entry").click()
    p.keyboard.press("F2")
    expect(p.locator(".q-dialog")).to_contain_text("Rename")
    p.keyboard.press("Escape")
    expect(p.locator(".q-dialog")).to_have_count(0)
    row("original.txt").locator(".sd-entry").dblclick()
    expect(p.locator(".q-dialog")).to_contain_text("original-admin")
    expect(p.locator(".sd-preview-bar")).to_contain_text("original.txt")
    snap("preview")
    button("Previous file").click()
    expect(p.locator(".sd-preview-bar")).to_contain_text("Notes.md")
    button("Next file").click()
    expect(p.locator(".sd-preview-bar")).to_contain_text("original.txt")
    expect(p.locator(".sd-preview-bar")).to_have_count(1)
    p.keyboard.press("Escape")
    expect(p.locator(".q-dialog")).to_have_count(0)
    row("original.txt").locator(".sd-entry").click()
    p.keyboard.press("Control+k")
    search = p.locator(".sd-name-filter input")
    expect(search).to_be_focused()
    search.fill("original")
    search.press("ControlOrMeta+a")
    expect(search).to_be_focused()
    assert search.evaluate("e=>e.selectionEnd-e.selectionStart") == len("original")
    expect(p.locator("tbody tr")).to_have_count(1)
    button("Search scope").click()
    p.get_by_text("All my files", exact=True).click()
    expect(p.locator(".q-dialog")).to_contain_text("original.txt")
    snap("search")
    p.keyboard.press("Escape")
    expect(p.locator(".q-dialog")).to_have_count(0)
    search.fill("")
    expect(p.locator("tbody tr")).to_have_count(12)
    p.get_by_text("Local100", exact=True).click()
    rows = p.locator("tbody tr")
    expect(rows).to_have_count(15)
    rows.first.click()
    p.keyboard.press("ArrowDown")
    expect(rows.nth(1)).to_have_attribute("aria-selected", "true")
    rows.nth(4).click(modifiers=["Shift"])
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 4")
    rows.nth(8).click(modifiers=["ControlOrMeta"])
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 5")
    button("Select page").click()
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 15")
    snap("batch")
    button("Clear selection").click()
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 0")
    p.keyboard.press("Escape")
    expect(p.locator(".sd-batch")).not_to_be_visible()
    rows.first.click()
    p.keyboard.press("ControlOrMeta+a")
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 15")
    button("Done").click()
    p.locator(".q-table__bottom button").nth(-2).click()
    expect(rows.first).to_contain_text("item-00015")
    p.locator(".sd-files th").filter(has_text="Name").first.click()
    expect(rows.first).to_contain_text("item-00099")
    p.get_by_text("Home", exact=True).click()
    p.get_by_text("Remote100", exact=True).click()
    expect(p.locator(".sd-files")).to_have_attribute("inert", "")
    expect(rows.first).to_contain_text("item-00099")  # Keep descending sort.
    p.reload()  # Slow initial listing must survive the initial response.
    expect(p.locator(".sd-path")).to_contain_text("Remote100")
    expect(rows.first).to_contain_text("item-00000")
    search.fill("item-00087")
    expect(rows).to_have_count(1)
    button("Search scope").click()
    p.get_by_text("Include subfolders", exact=True).click()
    p.locator(".q-dialog").get_by_text("item-00087.txt", exact=True).click()
    expect(p.locator(".q-dialog")).to_contain_text("Metadata")
    expect(rows.first).to_contain_text("item-00075")
    p.keyboard.press("Escape")
    expect(p.locator(".q-dialog")).to_have_count(0)
    expect(p.locator("tbody tr[aria-selected=true]")).to_contain_text("item-00087.txt")
    p.get_by_text("Home", exact=True).click()
    p.get_by_text("Offline", exact=True).click()
    expect(p.get_by_text("Failed to load directory.")).to_be_visible()
    button("Retry").click()
    p.get_by_text("Home", exact=True).click()
    expect(p.locator("tbody tr")).to_have_count(12)
    for name in ["资料", "资料", "Archive", "2026", "December"]:
        p.locator("tbody").get_by_text(name, exact=True).click()
    expect(p.locator(".sd-empty")).to_be_visible()
    snap("empty")
    p.get_by_text("Home", exact=True).click()
    expect(p.locator("tbody tr")).to_have_count(12)
    # Hold the real PUT until a different directory is visible, then verify disk contents.
    uploads = []
    p.route("**/api/upload", lambda route: uploads.append(route))
    button("Upload").click()
    queue = p.locator(".sd-upload")
    queue.locator("input:not([webkitdirectory])").first.set_input_files(
        {"name": "background.txt", "mimeType": "text/plain", "buffer": b"pinned"}
    )
    button("Start upload").click()
    expect(queue).to_contain_text("Stop upload")
    button("Minimize").click()
    expect(queue).not_to_be_visible()
    p.locator("tbody").get_by_text("Local100", exact=True).click()
    expect(rows).to_have_count(15)
    expect(p.locator(".sd-transfer-toggle")).to_contain_text("0/1")
    snap("minimized")
    button("Upload").click()
    expect(queue.locator(".sd-upload-path")).not_to_contain_text("Local100")
    expect(queue).to_contain_text("background.txt")
    assert len(uploads) == 1
    uploads.pop().continue_()
    expect(queue).to_contain_text("Saved 1")
    snap("saved")
    queue.get_by_role("button", name="Done", exact=True).click()
    expect(queue).not_to_be_visible()
    expect(p.locator(".sd-path")).to_contain_text("Local100")
    assert [f.parent for f in data.rglob("background.txt")] == [
        next(
            x.parent
            for x in data.rglob("original.txt")
            if x.read_text() == "original-admin"
        )
    ]
    assert next(data.rglob("background.txt")).read_bytes() == b"pinned"
    button("Upload").click()
    expect(queue.locator(".sd-upload-path")).to_contain_text("Local100")
    queue.get_by_role("button", name="Close", exact=True).click()
    p.get_by_text("Home", exact=True).click()
    expect(rows).to_have_count(13)
    p.unroute("**/api/upload")
    ctx = p.context.browser.new_context(
        has_touch=True,
        is_mobile=True,
        viewport=dict(width=320, height=568),
        color_scheme="dark",
    )
    phone = ctx.new_page()
    login(phone)
    phone.locator(".sd-more").first.tap()
    expect(phone.locator(".q-dialog .sd-command-list")).to_be_visible()
    phone.screenshot(path=out / "sheet.png")
    phone.keyboard.press("Escape")
    expect(phone.locator(".q-dialog")).to_have_count(0)
    box = phone.locator(".sd-entry").first.bounding_box()
    session = ctx.new_cdp_session(phone)
    session.send(
        "Input.dispatchTouchEvent",
        dict(type="touchStart", touchPoints=[dict(x=box["x"] + 10, y=box["y"] + 15)]),
    )
    phone.wait_for_timeout(650)
    session.send("Input.dispatchTouchEvent", dict(type="touchEnd", touchPoints=[]))
    expect(phone.locator(".sd-batch")).to_contain_text("Selected: 1")
    phone.screenshot(path=out / "touch.png")
    ctx.close()


run(check)
