"""Opt-in text Chromium acceptance; fails explicitly without tools."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest


def _browser_tools_python():
    value = os.environ.get("STARDRIVE_BROWSER_TOOLS_PYTHON")
    assert value, "Text acceptance requires managed Playwright/Chromium tools"
    return value


@pytest.mark.external
def test_text_preview_browser():
    # Requires a managed Playwright/Chromium installation. The maintenance
    # runner executes this exact node separately and rejects missing receipts.
    tools_python = _browser_tools_python()
    assets_dir = os.environ.get("STARDRIVE_BROWSER_HIGHLIGHT_ASSETS")
    assert assets_dir, (
        "Provide local upstream highlight.js 11.11.1 highlight.min.js and github.min.css "
        "via STARDRIVE_BROWSER_HIGHLIGHT_ASSETS; no mock or browser network fallback"
    )
    for name in ("highlight.min.js", "github.min.css"):
        assert (Path(assets_dir) / name).is_file(), f"Missing pinned asset: {name}"
    data_dir = os.environ.get("STARDIVE_APP_DATA_DIR")
    assert data_dir, "Set STARDIVE_APP_DATA_DIR to this run's isolated sample directory"
    tree = Path(__file__).resolve().parents[1]
    root = Path(data_dir).resolve()
    assert root != tree and tree not in root.parents
    root.mkdir(parents=True, exist_ok=True)
    results_path = root / "text-preview-results.json"
    results_path.unlink(missing_ok=True)
    env = {
        **os.environ,
        "STARDIVE_APP_DATA_DIR": str(root),
        "STARDRIVE_BROWSER_APP_PYTHON": os.environ.get(
            "STARDRIVE_BROWSER_APP_PYTHON", sys.executable
        ),
    }
    env.pop("PYTEST_CURRENT_TEST", None)
    with (root / "text-preview-acceptance.log").open("w") as log:
        process = subprocess.Popen(
            [tools_python, str(tree / "tests/browser/text_preview_acceptance.py")],
            cwd=root,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout=480)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
    assert (
        code == 0
    ), f"Browser acceptance failed; inspect {root / 'text-preview-acceptance.log'}"
    results = json.loads(results_path.read_text())
    expected = {
        (mode, width, sample)
        for mode in ("loaded", "failed")
        for width in (1440, 390)
        for sample in ("empty.txt", "sample.py", "dense.txt", "large.txt", "recovery")
    }
    assert len(results) == len(expected)
    assert {
        (r["highlight_mode"], r["viewport"][0], r["sample"]) for r in results
    } == expected
    assert all(r["success"] for r in results)
