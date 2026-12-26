"""Run with Playwright and Edge against a disposable SmartPick server."""

import os

from playwright.sync_api import expect, sync_playwright

URL = os.getenv("HANDOFF_TEST_URL", "http://127.0.0.1:8766").rstrip("/")
QUESTION = "查资料，儿童推车寄存柜在哪里？"


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 900})
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(URL + "/#advisor")

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def ask():
        composer = page.get_by_label("对话输入")
        composer.fill(QUESTION)
        composer.press("Enter")

    if button("Qwen 在线").first.is_visible():
        button("Qwen 在线").first.click()
    ask()
    button("转交门店处理").click()
    expect(page.get_by_text("已转交当前门店")).to_be_visible()
    page.reload()
    expect(page.get_by_text("已转交当前门店")).to_be_visible()

    button("门店工作台").click()
    page.locator("input[type=password]").fill(os.getenv("HANDOFF_TEST_PIN", "2468"))
    button("进入工作台").click()
    button("知识库").click()
    button("转人工").click()
    task = page.locator(".library article").filter(has_text=QUESTION).first
    task.get_by_label("问题原因").select_option("missing")
    task.get_by_label("处理备注").fill("补充寄存政策")
    task.get_by_role("button", name="保存分类").click()
    task.get_by_role("button", name="用原问题复测").click()
    expect(task).to_contain_text("当前有效资料没有足够依据")
    button("文档管理").click()
    title = f"儿童推车寄存测试{width}"
    page.locator(".library input[name=title]").fill(title)
    page.locator(".library input[type=file]").set_input_files(
        {
            "name": "policy.txt",
            "mimeType": "text/plain",
            "buffer": "儿童推车寄存柜在服务台旁，寄存免费。".encode(),
        }
    )
    button("上传并预览").click()
    item = page.locator(".library article").filter(has_text=title)
    item.get_by_role("button", name="发布", exact=True).click()
    expect(item).to_contain_text("已发布")
    button("转人工").click()
    task.get_by_role("button", name="用原问题复测").click()
    expect(task).to_contain_text("寄存免费")
    task.get_by_role("button", name="确认引用相关").click()
    expect(task).to_contain_text("已人工验证")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.goto(URL + "/#advisor")
    page.reload()
    expect(page.get_by_text("已转交当前门店")).to_be_visible()
    count = page.locator(".chat-turn").count()
    ask()
    expect(page.locator(".chat-turn")).to_have_count(count + 1)
    expect(page.locator(".chat-turn").last).to_contain_text("寄存免费")

    button("门店工作台").click()
    page.locator("input[type=password]").fill(os.getenv("HANDOFF_TEST_PIN", "2468"))
    button("进入工作台").click()
    button("知识库").click()
    item.get_by_role("button", name="下架").click()
    expect(item).to_contain_text("已下架")
    page.close()
    print(f"{width}: handoff, publication and verified replay passed")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        for width in (1400, 390):
            check(browser, width)
