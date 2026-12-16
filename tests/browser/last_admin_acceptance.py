"""Normal login and console actions, read-only fixture receipts, loopback only."""

import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import urllib.request
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from last_admin_sample import prepare_sample

TREE = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ["STARDIVE_APP_DATA_DIR"]).resolve()
assert ROOT != TREE and TREE not in ROOT.parents
PASSWORD = "Synthetic-Only-42!"
KEY = secrets.token_hex(32)
results = []
process = None


def state():
    request = urllib.request.Request(
        origin + "/api/fixture/state", headers={"x-fixture-key": KEY}
    )
    with urllib.request.urlopen(request, timeout=2) as response:
        return json.load(response)


def start():
    global process
    process = subprocess.Popen(
        [
            os.environ["STARDRIVE_BROWSER_APP_PYTHON"],
            str(TREE / "tests/browser/last_admin_app.py"),
        ],
        cwd=data,
        env=env,
        stdout=log,
        stderr=log,
    )
    for _ in range(300):
        try:
            if state()["ready"]:
                return
        except OSError:
            pass
        assert process.poll() is None, "Application exited; inspect last-admin log"
        time.sleep(0.1)
    raise AssertionError("Application startup timed out")


def stop():
    if process and process.poll() is None:
        process.terminate()
        process.wait(timeout=15)


def login(email):
    page.goto(origin + "/login/")
    page.get_by_label("Email", exact=True).fill(email)
    page.locator("input[type=password]").fill(PASSWORD)
    page.get_by_role("button", name="Sign in", exact=True).click()
    page.wait_for_url("**/home/**")
    page.goto(origin + "/console/")
    page.get_by_role("button", name="User management", exact=True).click()
    expect(page.get_by_role("button", name="Batch select", exact=True)).to_be_visible()


def info(email):
    page.locator(".q-table:visible tbody tr").filter(has_text=email).click()
    expect(page.get_by_text("User information", exact=True)).to_be_visible()


def action(label, confirm=False):
    page.get_by_role("button", name=label, exact=True).click()
    if confirm:
        page.get_by_role("button", name="Confirm", exact=True).click()


def notice(text):
    expect(page.locator(".q-notification").filter(has_text=text).last).to_be_visible()


def available(receipt):
    return [
        u for u in receipt["users"] if u["admin"] and u["active"] and not u["deleted"]
    ]


def promote():
    info("browser-other@example.com")
    action("Toggle admin")
    notice("User role updated.")
    assert len(available(state())) == 2


try:
    with sync_playwright() as pw:
        launch = {"headless": True}
        if os.environ.get("STARDRIVE_BROWSER_CHROMIUM"):
            launch["executable_path"] = os.environ["STARDRIVE_BROWSER_CHROMIUM"]
        browser = pw.chromium.launch(**launch)
        for width in (1440, 390):
            for scenario in (
                "role",
                "active",
                "delete",
                "batch-active",
                "batch-delete",
            ):
                data = ROOT / f"last-admin-data-{width}-{scenario}"
                prepare_sample(data, TREE)
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                origin = f"http://127.0.0.1:{port}"
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith(("STARDRIVE_", "STARDIVE_", "NICEGUI_"))
                    and k != "APP_SECRET"
                }
                env.update(
                    PYTHONPATH=str(TREE),
                    STARDIVE_APP_DATA_DIR=str(data),
                    STARDRIVE_APP_DATA_DIR=str(data),
                    STARDRIVE_APP_SECRET=secrets.token_hex(32),
                    FIXTURE_PASSWORD=PASSWORD,
                    FIXTURE_KEY=KEY,
                    FIXTURE_PORT=str(port),
                    PYTHONDONTWRITEBYTECODE="1",
                )
                log = (ROOT / f"last-admin-app-{width}-{scenario}.log").open("w")
                start()
                context = browser.new_context(viewport={"width": width, "height": 900})
                context.route(
                    "**/*",
                    lambda route: (
                        route.continue_()
                        if urlsplit(route.request.url).hostname == "127.0.0.1"
                        else route.abort()
                    ),
                )
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                operations = []
                # Count actual user input events, excluding navigation and fixture reads.
                page.expose_function(
                    "recordInput", lambda kind: operations.append(kind)
                )
                page.add_init_script(
                    """for (const type of ['click','keydown']) document.addEventListener(type, e => {if(e.isTrusted) window.recordInput(type)}, true)"""
                )
                login("browser-admin@example.com")
                before = state()
                initial_inputs = len(operations)
                started = time.monotonic()
                refusal_seconds = None
                if scenario.startswith("batch"):
                    promote()
                    action("Batch select")
                    page.locator(".q-table:visible thead .q-checkbox").click()
                    action(
                        "Disable selected" if scenario == "batch-active" else "Delete",
                        True,
                    )
                    notice("Succeeded: 1; failed: 1.")
                    notice("First enable and grant admin access")
                    after = state()
                    assert len(available(after)) == 1
                    changed = [
                        u for u in after["users"] if not u["active"] or u["deleted"]
                    ]
                    assert len(changed) == 1
                    rows = page.locator(".q-table:visible tbody tr")
                    expect(rows).to_have_count(2 if scenario == "batch-active" else 1)
                    retained = available(after)[0]
                    for user in after["users"]:
                        if not user["deleted"]:
                            visible = rows.filter(has_text=user["email"])
                            expect(visible.locator("td").nth(2)).to_have_text(
                                "Yes" if user["active"] else "No"
                            )
                            expect(visible.locator("td").nth(3)).to_have_text(
                                "Yes" if user["admin"] else "No"
                            )
                    survivor = retained["email"]
                else:
                    label = {
                        "role": "Toggle admin",
                        "active": "Enable/Disable",
                        "delete": "Delete",
                    }[scenario]
                    info("browser-admin@example.com")
                    page.keyboard.press("Escape")
                    expect(
                        page.get_by_text("User information", exact=True)
                    ).not_to_be_visible()
                    assert state() == before
                    info("browser-admin@example.com")
                    refusal_started = time.monotonic()
                    action(label, scenario == "delete")
                    notice("First enable and grant admin access")
                    refusal_seconds = round(time.monotonic() - refusal_started, 3)
                    assert state() == before
                    expect(
                        page.get_by_text("User information", exact=True)
                    ).not_to_be_visible()
                    assert page.locator(".q-notification.bg-positive").count() == 0
                    # Keyboard can return to management without a full-page reload.
                    batch = page.get_by_role("button", name="Batch select", exact=True)
                    batch.focus()
                    expect(batch).to_be_focused()
                    page.keyboard.press("Enter")
                    expect(
                        page.get_by_role("button", name="Done", exact=True)
                    ).to_be_visible()
                    action("Done")
                    promote()
                    info("browser-admin@example.com")
                    action(label, scenario == "delete")
                    notice(
                        {
                            "role": "User role updated.",
                            "active": "User status updated.",
                            "delete": "User deleted.",
                        }[scenario]
                    )
                    assert len(available(state())) == 1
                    survivor = "browser-other@example.com"
                elapsed = time.monotonic() - started
                input_count = len(operations) - initial_inputs
                assert not state()["setup_required"]
                page.screenshot(
                    path=str(ROOT / f"last-admin-{width}-{scenario}.png"),
                    full_page=True,
                )
                # Stop the old NiceGUI client before restarting the server. Its
                # reconnect navigation can otherwise abort the fresh login.
                page.goto("about:blank")
                # Restart, clear the old session and prove the remaining admin can log in normally.
                stop()
                start()
                context.clear_cookies()
                login(survivor)
                assert not state()["setup_required"] and len(available(state())) == 1
                assert not errors, errors
                results.append(
                    dict(
                        width=width,
                        scenario=scenario,
                        passed=True,
                        seconds=round(elapsed, 3),
                        user_input_events=input_count,
                        refusal_seconds=refusal_seconds,
                        remaining_admins=1,
                        restart_login=True,
                    )
                )
                (ROOT / "last-admin-results.json").write_text(
                    json.dumps(results, indent=2)
                )
                context.close()
                stop()
                log.close()
        browser.close()
finally:
    stop()
