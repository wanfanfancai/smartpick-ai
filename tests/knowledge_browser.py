"""Use a disposable server on 8766."""

import os

from playwright.sync_api import expect, sync_playwright


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 910})
    page.set_default_timeout(5000)
    page.on("dialog", lambda d: d.accept())
    url = os.getenv("KNOWLEDGE_TEST_URL", "http://127.0.0.1:8766").rstrip("/") + "/"
    page.goto(url, wait_until="networkidle")

    def click(label):
        page.get_by_role("button", name=label, exact=True).first.click()

    click("门店工作台")
    page.locator("input[type=password]").fill("2468")
    click("进入工作台")
    click("知识库")
    click("检索评测")
    click("运行评测")
    expect(page.locator(".library h3")).to_contain_text("18 / 18")
    click("文档管理")
    page.locator(".library input[name=title]").fill("雨伞借用")
    page.locator(".library input[type=file]").set_input_files(
        {
            "name": "loan.md",
            "mimeType": "text/markdown",
            "buffer": "雨伞借用期限为三天。请携带借用凭证归还。".encode(),
        }
    )
    page.get_by_label("仅适用于本门店").check()
    click("上传并预览")
    expect(page.locator(".parts")).to_contain_text("三天")
    click("发布")
    expect(page.locator(".library article").first).to_contain_text("已发布")
    expect(page.locator(".library article").first).to_contain_text("本门店")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    if os.getenv("CAPTURE_KNOWLEDGE_SCREENSHOTS") == "1":
        page.screenshot(path=f"docs/kb-{width}.png", full_page=True)
    click("检索测试")
    click("查询资料")
    expect(page.locator(".library .evidence")).to_contain_text("120")
    page.goto(url + "#advisor")
    page.reload(wait_until="networkidle")
    if page.get_by_role("button", name="Qwen 在线", exact=True).is_visible():
        click("Qwen 在线")
    box = page.get_by_label("对话输入")
    box.fill("查资料 雨伞借用期限")
    box.press("Enter")
    page.locator(".chat-turn .evidence summary").last.click()
    expect(page.locator(".chat-turn .evidence").last).to_contain_text("三天")
    page.close()
    print(width, "PASS")


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge")
    for width in (1400, 390):
        check(browser, width)
    browser.close()
