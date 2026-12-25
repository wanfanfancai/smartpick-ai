"""Run against a fresh demo instance, never a live store."""

import os

from playwright.sync_api import expect, sync_playwright


def exercise(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 900})
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto("http://127.0.0.1:8766", wait_until="networkidle")

    def button(name):
        return page.get_by_role("button", name=name, exact=True).first

    def snap(label):
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=f"docs/{label}-{width}.png", full_page=True)

    snap("home")
    sample = page.locator(".pair").first.screenshot()
    page.locator(".quick button").first.click()
    page.locator(".answer small").wait_for(timeout=25000)
    button("预约能改期吗？").click()
    expect(page.locator(".answer")).to_contain_text("体验店服务指南")
    button("换新估价").click()
    expect(page.locator(".amount")).to_be_visible()
    button("轻微划痕").click()
    expect(page.locator(".amount")).to_have_text("¥4,969")
    snap("trade")
    if width == 390 and os.getenv("CHECK_VISION"):
        page.locator("input[type=file]").set_input_files(
            {"name": "sample.png", "mimeType": "image/png", "buffer": sample}
        )
        page.locator(".inspection input").check()
        button("分析外观").click()
        page.locator(".inspection p,.toast").first.wait_for(timeout=26000)
        print(page.locator(".inspection p,.toast").first.inner_text())
    button("预约到店验机").click()
    page.locator(".slots button").first.click()
    page.locator(".dialog input").first.fill("测试顾客")
    page.locator(".agree input").check()
    button("确认预约").click()
    expect(page.locator(".visit").first).to_contain_text("预估抵扣")
    button("门店工作台").click()
    page.locator("input[type=password]").fill("2468")
    button("进入工作台").click()
    button("客户跟进").click()
    if width == 390 and os.getenv("CHECK_VISION"):
        button("生成邀约草稿").click()
        page.get_by_label("邀约草稿").wait_for(timeout=24000)
        print(page.locator(".dialog .info small").first.inner_text())
    page.locator("form textarea").fill("已安排验机")
    button("保存跟进记录").click()
    expect(page.get_by_text("已安排验机", exact=True)).to_be_visible()
    button("关闭").click()
    button("确认接待").click()
    button("登记到店").click()
    button("完成接待").click()
    expect(page.locator(".visit").first).to_contain_text("已完成")
    button("经营看板").click()
    page.locator(".measure").first.wait_for()
    page.locator(".toast").wait_for(state="hidden")
    snap("dashboard")
    assert not errors, errors
    print(width, "MVP OK")
    page.close()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge")
    for width in [390, 1400]:
        exercise(browser, width)
    browser.close()
