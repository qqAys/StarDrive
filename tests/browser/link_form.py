"""Shared assertions for the two owner link forms."""

from playwright.sync_api import expect


def check_link_defaults(dialog):
    toggles = dialog.locator(".q-btn-toggle")
    for index, labels in enumerate(
        (
            ["Never expires", "Days", "Date and time"],
            ["Unlimited", "One time", "Custom"],
        )
    ):
        buttons = toggles.nth(index).get_by_role("button")
        expect(buttons).to_have_text(labels)
        expect(buttons.first).to_have_attribute("aria-pressed", "true")
    days = dialog.get_by_label("Expire days", exact=True)
    expect(days).to_be_hidden()
    expect(dialog.get_by_label("Maximum opens", exact=True)).to_be_hidden()
    dialog.get_by_role("button", name="Days", exact=True).click()
    expect(days).to_have_value("1")
    dialog.get_by_role("button", name="Never expires", exact=True).click()
    expect(days).to_be_hidden()
