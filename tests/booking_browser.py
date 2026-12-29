"""Run against a disposable test server. Never target the working database."""

import os

from playwright.sync_api import expect, sync_playwright


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 850})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(8000)
    page.goto(
        os.getenv("BOOKING_TEST_URL", "http://127.0.0.1:8766") + "/#advisor",
        wait_until="networkidle",
    )

    def button(name):
        return page.get_by_role("button", name=name, exact=True).last

    if button("Qwen 在线").is_visible():
        button("Qwen 在线").click()

    def send(text):
        box = page.get_by_label("对话输入")
        box.fill(text)
        box.press("Enter")
        expect(page.locator(".bubble").last).to_have_text(text)
        expect(page.locator(".chat-turn").last.locator(".trace")).to_be_visible()

    send("预算6000，推荐两款拍照好的手机")
    send("第一款明晚能约吗？")
    send("帮我约最早的那个")
    expect(button("确认提交")).to_be_disabled()
    send("改为后天")
    expect(button("确认提交")).to_have_count(0)
    page.locator(".booking .choices button").first.click()
    expect(button("确认提交")).to_be_visible()
    page.reload(wait_until="networkidle")
    page.get_by_placeholder("仅用于门店接待").fill("测试顾客")
    page.locator(".booking input[type=checkbox]").check()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    button("确认提交").click()
    expect(page.locator(".bubble").last).to_have_text("确认提交")
    expect(page.locator(".chat-turn").last).to_contain_text("待确认")
    send("取消刚才的预约")
    button("确认取消").click()
    expect(page.locator(".chat-turn").last).to_contain_text("已取消")
    assert page.request.get(page.url.split("#")[0] + "api/mine").json()[0]["status"] == "已取消"
    send("帮我约17 Pro Max明天最早的")
    alternative = page.locator(".chat-turn").last.locator(".booking .choices button").first
    expect(alternative).to_contain_text("海淀")
    alternative.click()
    expect(button("确认提交")).to_be_visible()
    page.reload(wait_until="networkidle")
    expect(page.locator(".chat-turn").last.locator(".booking")).to_contain_text("海淀")
    expect(button("确认提交")).to_be_disabled()
    button("放弃预约").click()
    expect(page.locator(".chat-turn").last).to_contain_text("已结束本次操作")
    assert len(page.request.get(page.url.split("#")[0] + "api/mine").json()) == 1
    assert not errors, errors
    page.close()
    print(width, "booking passed")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        for width in (1400, 390):
            check(browser, width)
        browser.close()
