"""Owner and separate guest sessions against disposable local shares."""

from playwright.sync_api import expect

from link_form import check_link_defaults
from workspace_benchmark import data, env, out, run, url as base_url

env["SD_TEST_SHARING"] = "1"


def check(page):
    chromium = page.context.browser.browser_type.name == "chromium"
    if chromium:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    dialog = page.locator(".sd-share-dialog")
    link = dialog.get_by_label("Share link", exact=True)

    root = next(
        path.parent
        for path in data.rglob("original.txt")
        if path.read_text() == "original-admin"
    )
    nested = root / "资料" / "资料" / "shared.txt"
    nested.write_text("nested sample")
    (nested.parent / ".private").write_text("hidden")

    def click(name):
        dialog.get_by_role("button", name=name, exact=True).click()

    def share(name):
        page.locator("tbody tr").filter(has_text=name).locator(".sd-more").click()
        page.locator(".sd-command-list").get_by_text(
            "Create share link", exact=True
        ).click()

    def fit(width, label):
        page.set_viewport_size(dict(width=width, height=680))
        expect(dialog).to_be_visible()
        page.wait_for_timeout(300)
        assert dialog.evaluate(
            "e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth"
        )
        page.screenshot(
            path=out / f"{label}-{width}.png",
            mask=[dialog.locator("input[readonly]"), dialog.locator(".select-all")],
            mask_color="#cbd5e1",
        )

    def unavailable(guest):
        expect(
            guest.get_by_role(
                "heading", name="404 This share link is no longer available"
            )
        ).to_be_visible()

    expect(page.locator(".sd-nav-toggle")).to_have_attribute("aria-expanded", "true")
    page.evaluate("document.fonts.ready")
    share("original.txt")
    expect(
        dialog.get_by_text("Share links for “original.txt”", exact=True)
    ).to_be_visible()
    check_link_defaults(dialog)
    click("One time")
    anonymous = dialog.get_by_role("switch", name="Anonymous share")
    expect(anonymous).not_to_be_checked()
    anonymous.click()
    expect(
        dialog.get_by_text("Visitors will not see your email address.")
    ).to_have_count(0)
    dialog.get_by_text("Require access code", exact=True).click()
    field = dialog.get_by_label("Access code", exact=True)
    expect(field).to_be_visible()
    expect(field).not_to_have_value("")
    expect(dialog.locator("input.sd-access-code")).to_be_visible()
    code = field.input_value()
    assert code
    for width in (1440, 390, 320):
        fit(width, "form")
    click("Create link")
    expect(link).to_be_visible()
    expect(dialog.locator(".sd-share-record")).to_contain_text("Never expires")
    url = link.input_value()
    if chromium:
        expect(page.get_by_text("Share link copied.", exact=True)).to_be_visible()
        assert page.evaluate("navigator.clipboard.readText()") == url
        expect(dialog.locator(".sd-share-record .sd-access-code")).to_have_text(code)
        dialog.locator(".sd-share-record button[aria-label='Copy access code']").click()
        expect(page.get_by_text("Access code copied.", exact=True)).to_be_visible()
        assert page.evaluate("navigator.clipboard.readText()") == code
        click("Copy")
        expect(page.get_by_text("Share link copied.", exact=True)).to_be_visible()
        assert page.evaluate("navigator.clipboard.readText()") == url
    guest = page.context.browser.new_page(viewport=dict(width=320, height=650))
    guest.set_default_timeout(6000)
    guest.goto(url)
    access = guest.get_by_label("Access code", exact=True)
    expect(access).to_be_visible()
    assert "browser-admin@example.com" not in guest.content()
    expect(guest.locator("input.sd-access-code")).to_be_visible()
    access.fill("wrong-code")
    access.press("Enter")
    expect(guest.get_by_text("Invalid access code", exact=True)).to_be_visible()
    click("Refresh")
    expect(dialog.get_by_text("Opens: 0 / 1", exact=True)).to_be_visible()
    access.fill(code)
    access.press("Enter")
    download = guest.get_by_role("button", name="Download", exact=True)
    expect(download).to_be_visible()
    assert "browser-admin@example.com" not in guest.content()
    guest.screenshot(path=out / "guest.png")
    download.click()
    with guest.expect_download() as receipt:
        guest.get_by_role("button", name="Confirm", exact=True).click()
    assert receipt.value.path().read_text() == "original-admin"
    guest.goto(url)
    unavailable(guest)
    click("Refresh")
    expect(dialog.get_by_text("Limit reached", exact=True)).to_be_visible()
    click("Close")
    page.locator(".sd-nav-toggle").click()
    page.locator(".sd-sidebar").get_by_text("Share links", exact=True).click()
    expect(dialog.get_by_text("Opens: 1 / 1", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Share links", exact=True)).to_be_visible()
    fit(320, "history")
    click("Clear invalid links")
    page.get_by_role("button", name="Cancel", exact=True).click()
    expect(link).to_have_count(1)
    click("Clear invalid links")
    page.get_by_role("button", name="Confirm", exact=True).click()
    expect(dialog.get_by_text("No share links found.")).to_be_visible()
    click("Clear invalid links")
    expect(page.get_by_text("No invalid links found.")).to_be_visible()
    click("Close")
    print("access, one time, anonymous, mobile", flush=True)

    page.set_viewport_size(dict(width=1440, height=900))
    page.bring_to_front()
    # Simulate a browser denying clipboard writes. The link must remain selectable.
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    share("资料")
    click("Custom")
    limit = dialog.get_by_label("Maximum opens", exact=True)
    limit.fill("2")
    click("Create link")
    expect(link).to_be_visible()
    expect(page.get_by_text("Failed to copy to clipboard", exact=True)).to_be_visible()
    folder_url = link.input_value()
    folder = root / "资料"
    missing = root / "missing"
    folder.rename(missing)
    try:
        guest.goto(folder_url)
        unavailable(guest)
        click("Refresh")
        expect(dialog.get_by_text("Opens: 0 / 2", exact=True)).to_be_visible()
    finally:
        missing.rename(folder)
    guest.reload()
    browse = guest.get_by_role("button", name="Browse", exact=True)
    expect(browse).to_be_visible()
    click("Disable")
    expect(dialog.get_by_text("Disabled", exact=True)).to_be_visible()
    browse.click()
    expect(
        guest.get_by_text("This share link is no longer available", exact=True)
    ).to_be_visible()
    guest.reload()
    unavailable(guest)
    click("Enable")
    expect(dialog.get_by_text("Valid", exact=True)).to_be_visible()
    guest.reload()
    browse.click()
    guest.locator(".q-dialog").get_by_text("资料", exact=True).click()
    expect(
        guest.locator(".q-dialog").get_by_text("Archive", exact=True)
    ).to_be_visible()
    expect(guest.locator(".q-dialog")).not_to_contain_text(".private")
    guest.locator(".q-dialog").get_by_text("shared.txt", exact=True).click()
    with guest.expect_download() as file:
        guest.get_by_role("button", name="Confirm", exact=True).click()
    assert file.value.path().read_text() == nested.read_text()
    guest.reload()
    unavailable(guest)
    click("Refresh")
    expect(dialog.get_by_text("Opens: 2 / 2", exact=True)).to_be_visible()
    dialog.get_by_role("tab", name="New link").click()
    click("Date and time")
    click("Unlimited")
    click("Create link")
    expect(link).to_have_count(2)
    assert link.first.input_value() != folder_url
    fit(1440, "links")
    guest.close()
    print("toggle, folder, limit, new link", flush=True)

    click("Close")
    page.goto(base_url + "/account/")
    page.locator(".q-select").first.click()
    page.get_by_text("中文（中国）", exact=True).last.click()
    page.get_by_role("button", name="Save language", exact=True).click()
    page.get_by_role("button", name="保存语言", exact=True).wait_for()
    page.goto(base_url + "/home/")
    page.locator(".sd-sidebar").get_by_text("分享链接", exact=True).click()
    expect(dialog.get_by_text("次数已用完", exact=True).first).to_be_visible()
    fit(1440, "history-zh")
    dialog.get_by_role("button", name="关闭", exact=True).click()
    page.locator("tbody tr").filter(has_text="Notes.md").locator(".sd-more").click()
    page.locator(".sd-command-list").get_by_text("创建分享链接", exact=True).click()
    expect(dialog.get_by_text("「Notes.md」的分享链接", exact=True)).to_be_visible()
    dialog.get_by_text("一次性", exact=True).click()
    dialog.get_by_text("匿名分享", exact=True).click()
    fit(390, "form-zh")
    print("Chinese history and form", flush=True)


run(check)
