"""Check the two layouts against the same page, selection, usage and cursor."""

from playwright.sync_api import expect
from workspace_benchmark import out, run, data, tree


def check(p):
    p.on("pageerror", lambda exc: print("Page error", exc, flush=True))
    root = next(
        f.parent
        for f in data.rglob("original.txt")
        if f.read_text() == "original-admin"
    )
    (root / "Brand.png").write_bytes(
        (tree / "app/static/android-chrome-192x192.png").read_bytes()
    )
    folder = root / "Local1000"
    for i in range(100, 1000):
        (folder / f"item-{i:05}.txt").touch()

    def button(label):
        return p.get_by_role("button", name=label, exact=True)

    def snapshot(name):
        p.wait_for_timeout(250)
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
        p.screenshot(path=out / f"{name}.png")
        print(name, flush=True)

    button("Refresh").click()
    expect(p.locator("tbody tr")).to_have_count(13)
    button("Calculate usage").click()
    expect(p.locator(".sd-sidebar")).to_contain_text("Used")
    button("Toggle sidebar").click()
    expect(p.locator(".sd-sidebar")).not_to_be_visible()
    button("Toggle sidebar").click()
    p.locator("tbody").get_by_text("Local1000", exact=True).click()
    expect(p.locator(".sd-count")).to_contain_text("Storage order")
    rows = p.locator("tbody .sd-entry")
    names = rows.evaluate_all("rows=>rows.map(e=>e.dataset.path)")
    assert len(names) == 15
    snapshot("cursor")
    p.locator(".q-table__bottom button").last.click()
    expect(rows.first).not_to_have_attribute("data-path", names[0])
    assert not set(names).intersection(
        rows.evaluate_all("rows=>rows.map(e=>e.dataset.path)")
    )
    p.locator(".q-table__bottom button").first.click()
    expect(rows.first).to_have_attribute("data-path", names[0])
    search = p.locator(".sd-name-filter input")
    search.fill("00997")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("00997")
    search.fill("")
    expect(rows).to_have_count(15)
    button("Sort").click()
    p.locator(".q-menu").get_by_text("Name", exact=True).click()
    expect(rows.first).to_contain_text("00999")
    p.locator(".q-table__bottom .q-select").click()
    p.get_by_role("option", name="100", exact=True).click()
    expect(p.locator(".sd-files .q-virtual-scroll")).to_be_visible()
    p.wait_for_function(
        "document.querySelectorAll('tbody .sd-entry').length>1 && document.querySelectorAll('tbody .sd-entry').length<100"
    )
    assert 1 < rows.count() < 100
    print("virtual rows", rows.count(), flush=True)
    expect(p.locator(".q-menu")).to_have_count(0)
    rows.first.click()
    for key, target in [("End", "00900"), ("Home", "00999"), ("End", "00900")]:
        p.keyboard.press(key)
        expect(p.locator("tbody tr:focus .sd-entry")).to_contain_text(target)
        p.evaluate(
            "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))"
        )
        expect(p.locator("tbody tr:focus .sd-entry")).to_contain_text(target)
    rows.last.click(modifiers=["Shift"])
    button("Select page").click()
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 100")
    button("Grid view").click()
    expect(p.locator(".sd-grid-state")).to_have_count(1)
    expect(rows).to_have_count(100)
    button("List view").click()
    expect(p.locator(".sd-files .q-virtual-scroll")).to_be_visible()
    button("Done").click()
    p.locator(".sd-sidebar").get_by_text("My files").click()
    expect(rows).to_have_count(13)
    snapshot("list")
    button("Grid view").click()
    expect(p.locator(".sd-grid-state")).to_have_count(1)
    image = p.locator(".sd-thumb")
    p.locator(".sd-entry").filter(has=image).scroll_into_view_if_needed()
    expect(image).to_have_js_property("naturalWidth", 192)
    p.locator(".q-table__middle").evaluate("e=>e.scrollTop=0")
    p.mouse.move(10, 10)
    snapshot("grid")
    p.locator("tbody").get_by_text("original.txt").dblclick()
    expect(p.locator(".sd-preview-name")).to_have_text("original.txt")
    p.keyboard.press("ArrowUp")
    expect(p.locator(".sd-preview-name")).to_have_text("Proposal.pdf")
    expect(p.locator("tbody tr[aria-selected=true]")).to_contain_text("Proposal.pdf")
    p.keyboard.press("Escape")
    expect(p.locator("tbody tr:focus")).to_contain_text("Proposal.pdf")
    p.locator(".sd-entry").first.click()
    p.keyboard.press("ArrowRight")
    expect(p.locator("tbody tr").nth(1)).to_have_attribute("aria-selected", "true")
    button("Batch select").click()
    rows.nth(2).click()
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 1")
    button("List view").click()
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 1")
    p.set_viewport_size(dict(width=320, height=568))
    expect(p.locator("tbody tr.selected,tbody tr[aria-selected=true]")).to_have_count(1)
    snapshot("batch")
    button("Delete").click()
    expect(p.locator(".q-dialog")).to_be_visible()
    button("Cancel").click()
    button("Done").click()
    button("Toggle sidebar").click()
    expect(p.locator(".q-dialog .sd-sidebar")).to_be_visible()
    snapshot("drawer")
    button("Close").click()
    p.set_viewport_size(dict(width=390, height=844))
    button("Grid view").click()
    expect(p.locator(".sd-grid-state")).to_have_count(1)
    p.evaluate("window.scrollTo(0,0)")
    snapshot("phone")
    p.set_viewport_size(dict(width=844, height=390))
    snapshot("rotated")
    button("List view").click()
    p.locator("tbody").get_by_text("original.txt").dblclick()
    expect(p.locator(".sd-preview")).to_be_visible()
    expect(p.locator(".sd-preview-name")).to_have_text("original.txt")
    snapshot("preview")
    p.keyboard.press("Escape")
    expect(p.locator(".q-dialog")).to_have_count(0)
    p.set_viewport_size(dict(width=390, height=844))
    button("Upload").click()
    queue = p.locator(".sd-upload")
    queue.locator("input:not([webkitdirectory])").first.set_input_files(
        {"name": "interrupted.txt", "mimeType": "text/plain", "buffer": b"recovered"}
    )
    p.route("**/api/upload", lambda route: route.abort("connectionreset"), times=1)
    button("Start upload").click()
    expect(queue).to_contain_text("Failed 1")
    assert not (root / "interrupted.txt").exists()
    button("Retry unfinished").click()
    expect(queue).to_contain_text("Saved 1")
    assert (root / "interrupted.txt").read_bytes() == b"recovered"
    snapshot("recovered")
    queue.get_by_role("button", name="Done", exact=True).click()
    button("Upload").click()
    toggle = queue.get_by_text("Ignore hidden files and folders", exact=True)
    folder = out / "settings"
    (folder / ".config").mkdir(parents=True)
    (folder / ".config" / "nested.txt").write_text("nested")
    (folder / "public.txt").write_text("public")
    queue.locator("input[webkitdirectory]").set_input_files(folder)
    queue.locator("input:not([webkitdirectory])").first.set_input_files(
        {"name": ".env", "mimeType": "text/plain", "buffer": b"sample"}
    )
    expect(queue).to_contain_text("Items · 1")
    expect(queue).to_contain_text("Hidden or duplicate items skipped · 2")
    toggle.click()
    expect(queue).to_contain_text("Items · 3")
    toggle.click()
    expect(queue).to_contain_text("Items · 1")
    toggle.click()
    snapshot("include-hidden")
    button("Start upload").click()
    expect(queue).to_contain_text("Saved 3")
    assert (root / "settings/.config/nested.txt").read_text() == "nested"
    assert (root / ".env").read_bytes() == b"sample"
    queue.get_by_role("button", name="Done", exact=True).click()
    expect(p.locator("tbody").get_by_text(".env", exact=True)).to_be_visible()
    button("Upload").click()
    expect(queue.locator(".q-toggle")).to_have_attribute("aria-checked", "true")
    # Exercise Chromium's directory entry API with an actual dropped directory.
    dropped = out / "dropped"
    (dropped / ".private").mkdir(parents=True)
    (dropped / ".private" / "file.txt").write_text("nested")
    (dropped / "visible.txt").write_text("visible")
    queue.locator(".sd-upload-drop").hover()
    area = queue.locator(".sd-upload-drop").bounding_box()
    cdp = p.context.new_cdp_session(p)
    for event in ("dragEnter", "dragOver", "drop"):
        cdp.send(
            "Input.dispatchDragEvent",
            dict(
                type=event,
                x=area["x"] + area["width"] / 2,
                y=area["y"] + area["height"] / 2,
                data=dict(items=[], files=[str(dropped)], dragOperationsMask=1),
            ),
        )
    expect(queue).to_contain_text("Items · 1")
    expect(queue).to_contain_text("Hidden or duplicate items skipped · 1")
    toggle.click()
    expect(queue).to_contain_text("Items · 2")
    toggle.click()
    button("Start upload").click()
    expect(queue).to_contain_text("Saved 1")
    assert (root / "dropped/visible.txt").read_text() == "visible"
    assert not (root / "dropped/.private").exists()


run(check)
