"""Isolated owner, anonymous sender and separate signed-in sender."""

from playwright.sync_api import expect

from link_form import check_link_defaults
from workspace_benchmark import data, env, out, password, run, url as base_url

env["SD_TEST_SHARING"] = "1"


def check(page):
    browser = page.context.browser
    print(browser.browser_type.name, browser.version, flush=True)
    if browser.browser_type.name == "chromium":
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    folder = (
        next(
            p.parent
            for p in data.rglob("original.txt")
            if p.read_text() == "original-admin"
        )
        / "资料"
    )
    (folder / "private.txt").write_bytes(b"private")
    dialog = page.locator(".sd-share-dialog")
    links = dialog.get_by_label("Upload link", exact=True)

    def button(scope, name):
        return scope.get_by_role("button", name=name, exact=True)

    def click(name):
        button(dialog, name).click()

    def screenshot(label):
        expect(dialog).to_be_visible()
        page.wait_for_timeout(300)
        assert dialog.evaluate(
            "e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth"
        )
        page.screenshot(
            path=out / f"{label}.png",
            mask=[dialog.locator("input[readonly]"), dialog.locator(".select-all")],
            mask_color="#cbd5e1",
        )

    def send(guest, names):
        button(guest, "Upload files and folders").click()
        queue = guest.locator(".sd-upload")
        queue.locator("input[type=file]").first.set_input_files(
            [dict(name=name, mimeType="text/plain", buffer=b"sample") for name in names]
        )
        button(queue, "Start upload").click()
        expect(queue).to_contain_text("Saved 1")
        expect(button(queue, "Replace skipped files")).to_have_count(0)
        assert queue.evaluate("e=>e.scrollWidth<=e.clientWidth")
        assert (folder / names[0]).read_bytes() == b"sample"

    page.locator("tbody tr").filter(has_text="资料").locator(".sd-more").click()
    page.locator(".sd-command-list").get_by_text(
        "Create upload link", exact=True
    ).click()
    expect(dialog.get_by_text("Upload links for “资料”", exact=True)).to_be_visible()
    check_link_defaults(dialog)
    click("One time")
    anonymous = dialog.get_by_role("switch", name="Anonymous upload")
    expect(anonymous).to_be_checked()
    expect(
        dialog.get_by_text("Anonymous upload lets anyone", exact=False)
    ).to_have_count(0)
    dialog.get_by_text("Require access code", exact=True).click()
    code = dialog.get_by_label("Access code", exact=True)
    expect(code).not_to_have_value("")
    secret = code.input_value()
    screenshot("form")
    page.set_viewport_size(dict(width=320, height=680))
    screenshot("mobile")
    click("Create link")
    expect(links).to_have_count(1)
    expect(dialog.locator(".sd-share-record")).to_contain_text("Never expires")
    url = links.first.input_value()
    screenshot("record")
    chinese = browser.new_page(locale="zh-CN", viewport=dict(width=390, height=844))
    chinese.goto(url)
    expect(chinese.get_by_label("访问码", exact=True)).to_be_visible()
    chinese.close()
    guest = browser.new_page(locale="en-US", viewport=dict(width=320, height=680))
    guest.set_default_timeout(7500)
    guest.goto(url)
    field = guest.get_by_label("Access code", exact=True)
    field.fill("wrong")
    field.press("Enter")
    expect(guest.get_by_text("Invalid access code", exact=True)).to_be_visible()
    click("Refresh")
    expect(dialog.get_by_text("Opens: 0 / 1", exact=True)).to_be_visible()
    field.fill(secret)
    field.press("Enter")
    expect(button(guest, "Upload files and folders")).to_be_visible()
    assert "private.txt" not in guest.content()
    guest.screenshot(path=out / "guest.png")
    send(guest, ["匿名.txt", "private.txt"])
    expect(guest.locator(".sd-upload")).to_contain_text("Skipped existing file 1")
    assert (folder / "private.txt").read_bytes() == b"private"
    guest.screenshot(path=out / "queue.png")
    guest.goto(url)
    expect(
        guest.get_by_role("heading", name="404 This upload link is no longer available")
    ).to_be_visible()
    click("Refresh")
    expect(dialog.get_by_text("Opens: 1 / 1", exact=True)).to_be_visible()
    click("Close")
    print("anonymous, access code, one time, multiple files, collision", flush=True)

    page.set_viewport_size(dict(width=1440, height=900))
    page.locator("tbody tr").filter(has_text="资料").locator(".sd-more").click()
    page.locator(".sd-command-list").get_by_text(
        "Create upload link", exact=True
    ).click()
    expect(dialog.get_by_role("tab", name="New link")).to_have_attribute(
        "aria-selected", "true"
    )
    expect(anonymous).to_be_checked()
    anonymous.click()
    expect(anonymous).not_to_be_checked()
    click("Custom")
    click("Date and time")
    click("Create link")
    expect(links).to_have_count(2)
    signed_url = links.first.input_value()
    guest.goto(signed_url)
    guest.get_by_label("Email", exact=True).fill("browser-other@example.com")
    guest.locator("input[type=password]").fill(password)
    click("Refresh")
    expect(dialog.get_by_text("Opens: 0 / 2", exact=True)).to_be_visible()
    button(guest, "Sign in").click()
    send(guest, ["signed.txt"])
    click("Close")
    page.locator(".sd-sidebar").get_by_text("Upload links", exact=True).click()
    expect(dialog.get_by_text("Opens: 1 / 2", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Upload links", exact=True)).to_be_visible()
    button(dialog, "Disable").first.click()
    expect(dialog.get_by_text("Disabled", exact=True)).to_be_visible()
    guest.goto(signed_url)
    expect(
        guest.get_by_role("heading", name="404 This upload link is no longer available")
    ).to_be_visible()
    button(dialog, "Enable").click()
    expect(dialog.get_by_text("Valid", exact=True)).to_be_visible()
    guest.goto(signed_url)
    expect(button(guest, "Upload files and folders")).to_be_visible()
    button(dialog, "Delete").first.click()
    button(page, "Confirm").click()
    expect(links).to_have_count(1)
    button(guest, "Upload files and folders").click()
    expect(
        guest.get_by_text("This upload link is no longer available", exact=True)
    ).to_be_visible()
    assert (folder / "signed.txt").read_bytes() == b"sample"
    print(
        "login redirect, upload as another user, history, disable, enable, delete",
        flush=True,
    )

    click("Close")
    page.goto(base_url + "/account/")
    page.locator(".q-select").first.click()
    page.get_by_text("中文（中国）", exact=True).last.click()
    button(page, "Save language").click()
    button(page, "保存语言").wait_for()
    page.goto(base_url + "/home/")
    expect(page.locator(".sd-nav-toggle")).to_have_attribute("aria-expanded", "true")
    page.evaluate("document.fonts.ready")
    page.locator("tbody tr").filter(has_text="资料").locator(".sd-more").click()
    page.locator(".sd-command-list").get_by_text("详情", exact=True).click()
    details = page.locator(".sd-details")
    expect(button(details, "创建分享链接")).to_be_visible()
    button(details, "创建上传链接").click()
    expect(dialog.get_by_role("tab", name="新建链接")).to_have_attribute(
        "aria-selected", "true"
    )
    expect(dialog.get_by_text("「资料」的上传链接", exact=True)).to_be_visible()
    expect(dialog.get_by_role("switch", name="匿名上传")).to_be_checked()
    page.set_viewport_size(dict(width=390, height=844))
    screenshot("form-zh")
    click("创建链接")
    expect(
        dialog.locator(".sd-share-record").get_by_label("上传链接", exact=True)
    ).to_have_count(2)
    screenshot("links-zh")
    print("Chinese form, anonymous link, default expiration", flush=True)


run(check)
