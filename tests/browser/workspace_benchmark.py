"""Isolated browser benchmark. Run from repository root in a tools environment."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
import psutil
from playwright.sync_api import sync_playwright

tree = Path.cwd()
out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True)
(out / "migrations").symlink_to(tree / "migrations")
data = out / "tmp"
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
url = f"http://127.0.0.1:{port}"
password = secrets.token_urlsafe(24) + "Az1!"
env = {
    k: v
    for k, v in os.environ.items()
    if not k.startswith(("STARDIVE_", "STARDRIVE_", "NICEGUI_")) and k != "APP_SECRET"
}
env.update(
    PYTHONPATH=str(tree),
    STARDIVE_APP_DATA_DIR=str(data),
    STARDRIVE_APP_DATA_DIR=str(data),
    STARDRIVE_APP_SECRET=secrets.token_hex(32),
    FIXTURE_PORT=str(port),
    FIXTURE_PASSWORD=password,
    FIXTURE_KEY=secrets.token_hex(24),
)
bootstrap = """
import runpy, time, os
from app.services.file_service import StorageManager
original=StorageManager.iter_directory
def simulated(self,path):
    if str(path).startswith('Remote'): time.sleep(0.18)
    if str(path)=='Offline': raise OSError('fixture')
    return original(self,path)
StorageManager.iter_directory=simulated
if os.environ.get("SD_TEST_SHARING"):
    from nicegui import app
    @app.on_startup
    async def configure_share_url():
        app.storage.general['service_url']="http://127.0.0.1:"+os.environ['FIXTURE_PORT']
if os.environ.get("SD_THEME"):
    from app.services.theme_service import theme_config, ThemeConfig
    load=theme_config.load
    async def load_theme():
        await load()
        theme_config.apply(ThemeConfig(os.environ["SD_THEME"], {"primary":"#24679E"}))
    theme_config.load=load_theme
runpy.run_path(os.path.join(os.environ['PYTHONPATH'],'tests/browser/s3_console_app.py'),run_name='__main__')
"""


def launch():
    return subprocess.Popen(
        [tree / ".venv/bin/python", "-c", bootstrap],
        cwd=out,
        env=env,
        stdout=(out / "server.log").open("w"),
        stderr=subprocess.STDOUT,
    )


def now():
    return round(time.monotonic() * 1000)


def login(p):
    p.goto(url + "/login/")
    p.get_by_label("Email", exact=True).fill("browser-admin@example.com")
    p.locator("input[type=password]").fill(password)
    p.get_by_role("button", name="Sign in", exact=True).click()
    p.wait_for_url("**/home/**")
    p.locator(".sd-entry").first.wait_for()


def sample(p):
    c = p.context.new_cdp_session(p)
    c.send("Network.enable")
    counts = dict(ws_in=0, ws_out=0, http=0)

    def add(kind, n):
        counts[kind] += n

    for event, kind in [("Received", "ws_in"), ("Sent", "ws_out")]:
        c.on(
            "Network.webSocketFrame" + event,
            lambda e, k=kind: add(k, len(e["response"]["payloadData"].encode())),
        )
    c.on("Network.loadingFinished", lambda e: add("http", e["encodedDataLength"]))
    c.send("Performance.enable")
    process = psutil.Process(proc.pid)

    def metrics():
        m = {x["name"]: x["value"] for x in c.send("Performance.getMetrics")["metrics"]}
        return dict(
            **counts,
            dom=p.locator("*").count(),
            heap=int(m["JSHeapUsedSize"]),
            rss=process.memory_info().rss,
            cpu=round(sum(process.cpu_times()[:2]), 3),
            browser_task=round(m["TaskDuration"], 3),
        )

    result = {"browser": p.context.browser.version}
    start = now()
    p.reload()
    p.locator(".sd-entry").first.wait_for()
    result["ready_ms"] = now() - start
    for w, h in [
        (320, 568),
        (375, 667),
        (390, 844),
        (430, 932),
        (768, 1024),
        (1280, 800),
        (1440, 900),
        (1920, 1080),
    ]:
        p.set_viewport_size(dict(width=w, height=h))
        p.screenshot(path=out / f"{w}.png")
        result[str(w)] = p.evaluate(
            """()=>[document.documentElement.scrollWidth-innerWidth,...[...document.querySelectorAll('.sd-files .q-table__middle')].map(e=>e.scrollWidth-e.clientWidth)]"""
        )
        assert result[str(w)] == [0, 0], (w, result[str(w)])
    p.evaluate("document.body.classList.replace('body--light','body--dark')")
    p.screenshot(path=out / "dark.png")
    p.evaluate("document.body.classList.replace('body--dark','body--light')")
    p.set_viewport_size(dict(width=1440, height=900))
    names = (
        "Local100",
        "Local1000",
        "Local10000",
        "Remote100",
        "Remote1000",
        "Remote10000",
    )
    # Capture-to-DOM excludes Playwright's actionability waits and polling cost.
    p.evaluate(
        """() => {
        document.addEventListener("click", e=>{
            if (!e.target.closest("tbody")) return;
            const start=performance.now();
            const obs=new MutationObserver(()=>{
                if (!document.querySelector(".sd-entry")?.textContent.includes("item-")) return;
                obs.disconnect();
                window.listingTime=performance.now()-start;
            });
            window.listingTime=null;
            obs.observe(document.body,{childList:true,subtree:true,characterData:true});
        },true);
    }"""
    )
    for name in names:
        a = metrics()
        start = now()
        p.locator("tbody").get_by_text(name, exact=True).first.click()
        p.wait_for_function(
            "document.querySelector('.sd-entry')?.textContent.includes('item-')"
        )
        loaded = now() - start
        b = metrics()
        dom_ms = p.evaluate("window.listingTime")
        p.locator(".sd-entry").first.click()
        p.locator("tr.selected, tr[aria-selected=true]").first.wait_for()
        start = now()
        p.keyboard.press("ArrowDown")
        p.locator("tbody tr").nth(1).locator("b").wait_for()
        p.wait_for_function(
            "document.querySelector('tbody tr:nth-child(2)').matches('.selected,[aria-selected=true]')"
        )
        key = now() - start
        for _ in range(10):
            p.keyboard.press("ArrowDown")
        p.wait_for_timeout(800)
        end = metrics()
        result[name] = dict(
            load_ms=loaded, dom_ms=[dom_ms], key_ms=key, start=a, loaded=b, end=end
        )
        print(
            name,
            loaded,
            key,
            b["ws_in"] - a["ws_in"],
            end["ws_in"] - b["ws_in"],
            flush=True,
        )
        (out / "metrics.json").write_text(json.dumps(result, indent=2))
        p.get_by_text("Home", exact=True).first.click()
        p.locator("tbody").get_by_text("Local100", exact=True).first.wait_for()
    for _ in range(4):
        for name in names:
            p.locator("tbody").get_by_text(name, exact=True).first.click()
            p.wait_for_function("window.listingTime > 0")
            result[name]["dom_ms"].append(p.evaluate("window.listingTime"))
            p.get_by_text("Home", exact=True).first.click()
            p.locator("tbody").get_by_text("Local100", exact=True).first.wait_for()
    for latency in [0, 80, 200]:
        c.send(
            "Network.emulateNetworkConditions",
            dict(
                offline=False,
                latency=latency,
                downloadThroughput=-1,
                uploadThroughput=-1,
            ),
        )
        start = now()
        p.reload()
        p.locator(".sd-entry").first.wait_for()
        result[f"http_{latency}_ms"] = now() - start
    c.send(
        "Network.emulateNetworkConditions",
        dict(offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1),
    )
    c.send("HeapProfiler.collectGarbage")
    result["cycle0"] = metrics()
    for i in range(int(os.environ.get("SD_LOOPS", 20))):
        p.locator("tbody").get_by_text("Local100", exact=True).first.click()
        p.wait_for_function(
            "document.querySelector('.sd-entry')?.textContent.includes('item-')"
        )
        p.get_by_text("Home", exact=True).first.click()
        p.locator("tbody").get_by_text("Local100", exact=True).first.wait_for()
        if i % 10 == 9:
            result["cycle" + str(i + 1)] = metrics()
    c.send("HeapProfiler.collectGarbage")
    result["collected"] = metrics()
    (out / "metrics.json").write_text(json.dumps(result, indent=2))


def run(check):
    global proc
    proc = launch()
    try:
        for _ in range(300):
            if proc.poll() is not None:
                raise RuntimeError("See server.log")
            try:
                if json.load(
                    urllib.request.urlopen(
                        urllib.request.Request(
                            url + "/api/fixture/state",
                            headers={"x-fixture-key": env["FIXTURE_KEY"]},
                        )
                    )
                )["ready"]:
                    break
            except OSError:
                pass
            time.sleep(0.05)
        root = next(
            x.parent
            for x in data.rglob("original.txt")
            if x.read_text() == "original-admin"
        )
        for size in (100, 1000, 10000):
            folder = root / f"Local{size}"
            folder.mkdir()
            for i in range(100 if check is not sample else size):
                (folder / f"item-{i:05}.txt").touch()
            remote = root / f"Remote{size}"
            remote.mkdir()
            for f in folder.iterdir():
                (remote / f.name).hardlink_to(f)
        (root / "Offline").mkdir()
        (root / "资料" / "资料" / "Archive" / "2026" / "December").mkdir(parents=True)
        (root / ("Weekly reports — 中文 " * 6 + ".csv")).write_text("name,total\nA,1")
        (root / "Proposal.pdf").touch()
        (root / "Notes.md").write_text("# Hello")
        with sync_playwright() as playwright:
            browser = getattr(
                playwright, os.environ.get("SD_BROWSER", "chromium")
            ).launch()
            p = browser.new_page(locale="en-US", viewport=dict(width=1440, height=900))
            errors = []
            p.on("pageerror", lambda error: errors.append(error))
            p.set_default_timeout(15000)
            login(p)
            try:
                check(p)
                assert not errors, f"{len(errors)} uncaught page errors {errors!r}"
            except Exception:
                p.screenshot(path=out / "error.png")
                raise
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=20)


if __name__ == "__main__":
    run(sample)
