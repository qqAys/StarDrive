"""Hold parallel requests in Chromium to exercise queue progress and failures."""

from playwright.sync_api import expect
from workspace_benchmark import out, run


def check(page):
    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    held = []
    page.route("**/api/upload", lambda route: held.append(route))
    button("Upload").click()
    queue = page.locator(".sd-upload")
    names = ["长" * 80 + ".txt", "short", "other", "last"]
    queue.locator("input[type=file]").first.set_input_files(
        [dict(name=name, mimeType="text/plain", buffer=b"text") for name in names]
    )
    button("Start upload").click()
    current = queue.locator(".sd-current")
    expect(current).to_contain_text(names[0])
    page.wait_for_timeout(350)
    assert len(held) == 3
    assert current.locator(".ellipsis").evaluate("e=>e.scrollWidth>e.clientWidth")
    height = current.bounding_box()["height"]
    page.screenshot(path=out / "parallel.png")
    next(r for r in held if "%" in r.request.headers["x-upload-path"]).continue_()
    expect(current).to_contain_text("short")
    assert current.bounding_box()["height"] == height
    expect(queue).to_contain_text("Saved 1")
    button("Stop upload").click()
    button("Confirm").click()
    expect(queue).to_contain_text("Cancelled 3")
    page.unroute("**/api/upload")
    button("Retry unfinished").click()
    expect(queue).to_contain_text("Saved 4")


if __name__ == "__main__":
    run(check)
