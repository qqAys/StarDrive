"""Destructive actions use only the disposable application and synthetic files."""

import tarfile
from pathlib import Path

from playwright.sync_api import expect
from workspace_benchmark import run, url, password, data, out, env

env["SD_TEST_SHARING"] = "1"


def check(p):
    def click(name):
        p.get_by_role("button", name=name, exact=True).click()

    def action(name, command):
        p.locator("tbody tr").filter(has_text=name).locator(".sd-more").click()
        p.locator(".sd-command-list").get_by_text(command, exact=True).click()

    def row(name):
        return p.locator(".sd-files tbody").get_by_text(name, exact=True)

    def confirm():
        p.locator(".q-dialog").last.get_by_role(
            "button", name="Confirm", exact=True
        ).click()

    row("original.txt").click()
    row("Notes.md").click(modifiers=["ControlOrMeta"])
    expect(p.locator(".sd-batch")).to_contain_text("Selected: 2")
    click("Download")
    with p.expect_download() as archive:
        confirm()
    with tarfile.open(archive.value.path(), "r:gz") as bundle:
        assert {
            Path(member.name).name: bundle.extractfile(member).read()
            for member in bundle
            if member.isfile()
        } == {"original.txt": b"original-admin", "Notes.md": b"# Hello"}
    click("Done")
    print("archive", flush=True)
    action("original.txt", "Create share link")
    click("Create link")
    expect(p.get_by_label("Share link", exact=True)).to_be_visible()
    link = p.get_by_label("Share link", exact=True).input_value()
    assert link.startswith(url + "/share/")
    guest = p.context.browser.new_page()
    guest.goto(link)
    expect(guest.get_by_text("original.txt", exact=True)).to_be_visible()
    expect(guest.get_by_text("browser-admin@example.com", exact=True)).to_be_visible()
    expect(guest.get_by_role("button", name="Download", exact=True)).to_be_visible()
    p.locator(".q-dialog").get_by_role("button", name="Delete", exact=True).click()
    expect(p.locator(".q-dialog")).to_have_count(2)
    confirm()
    expect(p.get_by_label("Share link", exact=True)).to_have_count(0)
    p.locator(".q-dialog").get_by_role("button", name="Close", exact=True).click()
    expect(p.get_by_text("Share link deleted", exact=True)).to_be_visible()
    guest.reload()
    expect(
        guest.get_by_role(
            "heading", name="404 This share link is no longer available", exact=True
        )
    ).to_be_visible()
    expect(guest.get_by_role("button", name="Download", exact=True)).to_have_count(0)
    guest.close()
    action("资料", "Create share link")
    p.get_by_text("Anonymous share", exact=True).click()
    click("Create link")
    expect(p.get_by_label("Share link", exact=True)).to_be_visible()
    guest = p.context.browser.new_page()
    guest.goto(p.get_by_label("Share link", exact=True).input_value())
    expect(guest.get_by_text("Shared by", exact=True)).to_have_count(0)
    assert "browser-admin@example.com" not in guest.content()
    guest.get_by_role("button", name="Browse", exact=True).click()
    folder = guest.locator(".q-dialog")
    folder.get_by_text("资料", exact=True).click()
    expect(folder.get_by_text("Archive", exact=True)).to_be_visible()
    folder.locator("button").filter(has_text="arrow_upward").click()
    expect(folder.get_by_text("资料", exact=True)).to_be_visible()
    guest.close()
    p.locator(".q-dialog").get_by_role("button", name="Close", exact=True).click()
    click("Share links")
    expect(p.get_by_label("Share link", exact=True)).to_have_count(1)
    query = p.get_by_label("Search by path", exact=True)
    query.fill("original.txt")
    query.press("Enter")
    expect(p.get_by_text("No share links found.", exact=True)).to_be_visible()
    p.locator(".q-dialog").get_by_role("button", name="Close", exact=True).click()
    print("share", flush=True)
    click("New Directory")
    p.get_by_label("Directory Name", exact=True).fill("Archive")
    confirm()
    expect(row("Archive")).to_be_visible()
    action("Notes.md", "Rename")
    p.get_by_label("New name", exact=True).fill("Review.md")
    confirm()
    expect(p.locator(".q-dialog")).to_have_count(2)
    confirm()
    expect(row("Review.md")).to_be_visible()
    action("资料", "Move")
    for path in ("资料", "资料/资料", "资料/资料/Archive"):
        p.locator(".q-dialog tbody").get_by_text(Path(path).name, exact=True).click()
        expect(p.locator(".q-dialog")).to_contain_text(f"to {path}")
    confirm()
    expect(
        p.get_by_text(
            "Cannot move a folder into itself or one of its subfolders. Choose another location.",
            exact=True,
        )
    ).to_be_visible()
    expect(
        p.get_by_text("Operation may be partially complete.", exact=False)
    ).to_have_count(0)
    expect(row("资料")).to_be_visible()
    action("Review.md", "Move")
    p.locator(".q-dialog tbody").get_by_text("Archive", exact=True).click()
    expect(p.locator(".q-dialog")).to_contain_text("to Archive")
    confirm()
    expect(row("Review.md")).to_have_count(0)
    row("Archive").click()
    expect(row("Review.md")).to_be_visible()
    assert next(data.rglob("Archive/Review.md")).read_text() == "# Hello"
    action("Review.md", "Download")
    with p.expect_download() as receipt:
        confirm()
    assert receipt.value.path().read_text() == "# Hello"
    action("Review.md", "Delete")
    click("Cancel")
    expect(row("Review.md")).to_be_visible()
    action("Review.md", "Delete")
    confirm()
    expect(p.locator(".sd-empty")).to_be_visible()
    assert not list(data.rglob("Archive/Review.md"))
    p.get_by_text("Home", exact=True).first.click()
    expect(row("original.txt")).to_be_visible()
    print("operations", flush=True)
    p.goto(url + "/account/")
    click("Logout")
    confirm()
    p.wait_for_url("**/login/**")
    p.goto(url + "/forgot-password/")
    p.get_by_label("Email", exact=True).fill("browser-admin@example.com")
    click("Send reset link")
    expect(
        p.get_by_text("Password reset email is not configured.", exact=False)
    ).to_be_visible()
    p.goto(url + "/register/")
    p.get_by_label("Email", exact=True).fill("browser-new@example.com")
    for field in p.locator("input[type=password]").all():
        field.fill(password)
    click("Create account")
    p.wait_for_url("**/home/**")
    expect(p.locator(".sd-empty")).to_be_visible()
    expect(row("original.txt")).to_have_count(0)
    p.screenshot(path=out / "new-account.png")
    print("accounts", flush=True)


run(check)
