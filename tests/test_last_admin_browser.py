"""Managed Chromium acceptance; missing infrastructure is a failure, never a skip."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest


@pytest.mark.external
def test_last_admin_browser():
    tools = os.environ.get("STARDRIVE_BROWSER_TOOLS_PYTHON")
    assert tools, "Managed Playwright/Chromium is required"
    root = Path(os.environ["STARDIVE_APP_DATA_DIR"]).resolve()
    tree = Path(__file__).resolve().parents[1]
    assert root != tree and tree not in root.parents
    root.mkdir(parents=True, exist_ok=True)
    results = root / "last-admin-results.json"
    results.unlink(missing_ok=True)
    env = {
        **os.environ,
        "STARDRIVE_BROWSER_APP_PYTHON": os.environ.get(
            "STARDRIVE_BROWSER_APP_PYTHON", sys.executable
        ),
    }
    env.pop("PYTEST_CURRENT_TEST", None)
    with (root / "last-admin-acceptance.log").open("w") as log:
        process = subprocess.Popen(
            [tools, str(tree / "tests/browser/last_admin_acceptance.py")],
            cwd=root,
            env=env,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout=240)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
    assert code == 0, "Inspect last-admin-acceptance.log"
    rows = json.loads(results.read_text())
    assert {(r["width"], r["scenario"]) for r in rows} == {
        (width, case)
        for width in (1440, 390)
        for case in ("role", "active", "delete", "batch-active", "batch-delete")
    }
    assert len(rows) == 10 and all(r["passed"] for r in rows)
