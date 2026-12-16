"""Exercise the account language switch, theme, focus and touch geometry."""

import json
import os

from playwright.sync_api import expect
from workspace_benchmark import out, run, url

# Resolve color-mix through the browser. Sample opaque text and surface pairs.
SAMPLE = """() => {
    const ctx=document.createElement("canvas").getContext("2d");
    function luma(color) {
        ctx.fillStyle=color;
        ctx.fillRect(0,0,1,1);
        const rgb=ctx.getImageData(0,0,1,1).data.slice(0,3);
        return Array.from(rgb,(c)=>c/255).reduce((n,v,i)=>n+[.2126,.7152,.0722][i]*
            (v<=.04045?v/12.92:((v+.055)/1.055)**2.4),0);
    }
    const css=selector=>getComputedStyle(document.querySelector(selector));
    function contrast(a,b) {
        const x=luma(a)+.05,y=luma(b)+.05;
        return Math.round(100*Math.max(x,y)/Math.min(x,y))/100;
    }
    const upload=css('.sd-actions button.bg-primary');
    const bg=css('.sd-files').backgroundColor;
    return {name:contrast(css('.sd-entry b').color,bg),
        count:contrast(css('.sd-count').color,bg),
        upload:contrast(upload.color,upload.backgroundColor),
        primary:css('body').getPropertyValue('--q-primary').trim(),
        overflow:Math.max(document.documentElement.scrollWidth-innerWidth,
            document.querySelector('.sd-files .q-table__middle').scrollWidth-
            document.querySelector('.sd-files .q-table__middle').clientWidth)};
}"""


def check(p):
    theme = os.environ.get("SD_THEME", "stardrive")
    result = {"browser": p.context.browser.version, "theme": theme}
    p.goto(url + "/account/")
    if not p.get_by_role("button", name="保存语言", exact=True).count():
        p.locator(".q-select").first.click()
        p.get_by_text("中文（中国）", exact=True).last.click()
        p.get_by_role("button", name="Save language", exact=True).click()
    p.get_by_role("button", name="保存语言", exact=True).wait_for()
    p.goto(url + "/home/")
    expect(p.locator(".sd-title")).to_have_text("我的文件")
    more = p.get_by_role("button", name="更多操作", exact=True).first
    for mode in ["light", "dark"]:
        p.emulate_media(color_scheme=mode, reduced_motion="reduce")
        p.locator("body.body--" + mode).wait_for()
        for w, h in [(1440, 900), (320, 568), (844, 390), (390, 844)]:
            p.set_viewport_size(dict(width=w, height=h))
            more.wait_for()
            label = f"{mode}-{w}"
            p.screenshot(path=out / (label + ".png"))
            sample = p.evaluate(SAMPLE)
            result[label] = sample
            print(label, sample, flush=True)
            assert not sample["overflow"]
            assert min(sample["name"], sample["count"], sample["upload"]) >= 4.5
            if theme == "custom":
                assert sample["primary"].lower() == "#24679e"
            if w <= 390:
                for target in [
                    more,
                    p.get_by_role("button", name="上传", exact=True),
                    p.get_by_role("button", name="搜索范围", exact=True),
                ]:
                    expect(target).to_be_visible()
                    box = target.bounding_box()
                    assert min(box["width"], box["height"]) >= 44, box
        p.locator(".sd-entry").first.click()
        p.keyboard.press("ArrowDown")
        focused = p.locator("tbody tr:focus-visible")
        expect(focused).to_have_count(1)
        expect(focused).to_have_css("outline-width", "2px")
        p.screenshot(path=out / (mode + "-focus.png"))
    (out / "appearance.json").write_text(json.dumps(result, indent=2))


run(check)
