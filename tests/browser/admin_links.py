"""Exercise console link controls against a separate owner and guest on loopback."""

from playwright.sync_api import expect

from workspace_benchmark import data, env, out, password, run, url

env["SD_TEST_SHARING"] = "1"


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def check(page):
    browser = page.context.browser
    print(browser.browser_type.name, browser.version, flush=True)
    owner = browser.new_page(locale="en-US", viewport=dict(width=1440, height=900))
    guest = browser.new_page(locale="en-US")
    email = "browser-other@example.com"
    root = next(
        p.parent
        for p in data.rglob("original.txt")
        if p.read_text() == "original-other"
    )
    folder = root / "收件 _100%"
    folder.mkdir()
    (folder / "received.txt").write_text("saved")
    owner.goto(url + "/login/")
    owner.get_by_label("Email", exact=True).fill(email)
    owner.locator("input[type=password]").fill(password)
    button(owner, "Sign in").click()
    owner.wait_for_url("**/home/**")
    owner.goto(url + "/console/")
    expect(owner.locator(".sd-entry").first).to_be_visible()
    expect(button(owner, "Link management")).to_have_count(0)
    dialog = owner.locator(".sd-share-dialog")

    def create(target, kind):
        owner.locator("tbody tr").filter(has_text=target).locator(".sd-more").click()
        owner.locator(".sd-command-list").get_by_text(
            f"Create {kind.lower()} link", exact=True
        ).click()
        button(dialog, "Create link").click()
        address = dialog.get_by_label(f"{kind} link", exact=True).input_value()
        button(dialog, "Close").click()
        return address

    share = create("original.txt", "Share")
    upload = create(folder.name, "Upload")
    guest.goto(share)
    expect(button(guest, "Download")).to_be_visible()
    page.goto(url + "/console/")
    button(page, "Link management").click()
    record = page.locator(".sd-console-panel .sd-share-record")
    expect(record).to_contain_text(email)
    expect(record).to_contain_text("Opens: 1 / Unlimited")
    query = page.get_by_label("Creator email, file name or path")
    query.fill("missing")
    query.press("Enter")
    expect(page.get_by_text("No share links found.")).to_be_visible()
    query.fill(email)
    query.press("Enter")
    expect(record).to_contain_text("original.txt")
    assert share.split("/")[-1] not in page.content()
    page.screenshot(path=out / "desktop.png")
    button(record, "Disable").click()
    expect(record).to_contain_text("Disabled")
    button(guest, "Download").click()
    button(guest, "Confirm").click()
    expect(
        guest.get_by_text("This share link is no longer available", exact=True)
    ).to_be_visible()
    guest.goto(share)
    expect(
        guest.get_by_role("heading", name="404 This share link is no longer available")
    ).to_be_visible()
    owner.locator(".sd-sidebar").get_by_text("Share links", exact=True).click()
    expect(dialog).to_contain_text("Disabled")
    button(record, "Enable").click()
    expect(record).to_contain_text("Enabled")
    expect(record).to_contain_text("Opens: 1 / Unlimited")
    button(record, "Delete").click()
    confirm = page.get_by_role("dialog")
    for value in ("Share link", email, "original.txt"):
        expect(confirm).to_contain_text(value)
    button(confirm, "Cancel").click()
    expect(record).to_have_count(1)
    button(record, "Delete").click()
    button(confirm, "Confirm").click()
    expect(record).to_have_count(0)
    button(dialog, "Refresh").click()
    expect(dialog).to_contain_text("No share links found.")
    assert (root / "original.txt").read_text() == "original-other"
    page.get_by_role("tab", name="Upload links").click()
    expect(record).to_contain_text(folder.name)
    assert upload.split("/")[-1] not in page.content()
    page.set_viewport_size(dict(width=320, height=740))
    button(record, "Disable").click()
    expect(record).to_contain_text("Disabled")
    guest.goto(upload)
    expect(
        guest.get_by_role("heading", name="404 This upload link is no longer available")
    ).to_be_visible()
    page.get_by_role("combobox", name="Status").click()
    page.get_by_role("option", name="Enabled", exact=True).click()
    expect(page.get_by_text("No upload links found.")).to_be_visible()
    page.get_by_role("combobox", name="Status").click()
    page.get_by_role("option", name="Disabled", exact=True).click()
    expect(record).to_contain_text(folder.name)
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    expect(page.get_by_role("alert")).to_have_count(0, timeout=10000)
    assert record.evaluate(
        "e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth"
    )
    page.screenshot(path=out / "mobile.png")
    page.get_by_role("tab", name="Share links").click()
    expect(page.get_by_text("No share links found.")).to_be_visible()
    page.get_by_role("tab", name="Upload links").click()
    expect(record).to_contain_text(folder.name)
    button(record, "Delete").click()
    for value in ("Upload link", email, folder.name):
        expect(confirm).to_contain_text(value)
    response = page.request.post(
        url + "/api/fixture/user",
        headers={"x-fixture-key": env["FIXTURE_KEY"]},
        data={"admin": False},
    )
    assert response.ok
    button(confirm, "Confirm").click()
    expect(
        page.get_by_text("You don’t have access to this page.", exact=True)
    ).to_be_visible()
    expect(record).to_have_count(0)
    button(dialog, "Close").click()
    owner.locator(".sd-sidebar").get_by_text("Upload links", exact=True).click()
    expect(dialog).to_contain_text(folder.name)
    expect(dialog).to_contain_text("Disabled")
    assert (folder / "received.txt").read_text() == "saved"
    print("owner, guest, console, narrow screen and live demotion passed", flush=True)


run(check)
