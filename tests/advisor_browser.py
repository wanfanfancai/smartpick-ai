"""Run on a disposable local database with a fresh store."""

import os

from playwright.sync_api import expect, sync_playwright


def check(browser, width):
    p = browser.new_page(viewport={"width": width, "height": 850})
    errors = []
    p.on("pageerror", lambda error: errors.append(str(error)))
    p.set_default_timeout(6000)
    p.goto("http://127.0.0.1:8766/#advisor", wait_until="networkidle")

    def button(label):
        return p.get_by_role("button", name=label, exact=True).first

    def snap(name):
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
        p.screenshot(path=f"docs/agent-{name}-{width}.png")

    def send(text, count):
        box = p.get_by_label("对话输入")
        box.fill(text)
        box.press("Enter")
        expect(p.locator(".trace")).to_have_count(count, timeout=45000)

    snap("start")
    if (width == 390 or not os.getenv("CHECK_ONLINE")) and button("Qwen 在线").is_visible():
        button("Qwen 在线").click()
    send("预算 6000 元，拍照好，至少 256GB", 1)
    expect(p.locator(".chat-product").first).to_contain_text("iPhone 17")
    snap("result")
    if button("Qwen 在线").is_visible():
        button("Qwen 在线").click()
    send("附近的门店有货吗", 2)
    expect(p.locator(".chat-turn").last).to_contain_text("海淀中关村店")
    p.reload(wait_until="networkidle")
    expect(p.locator(".trace")).to_have_count(2)
    if button("Qwen 在线").is_visible():
        button("Qwen 在线").click()
    send("对比 iPhone 17 和 16", 3)
    expect(p.locator(".chat-turn").last.locator(".chat-product")).to_have_count(2)
    send("现在预算改成 4500 元", 4)
    expect(p.locator(".chat-turn").last).to_contain_text("暂无")
    send("预算改回 6000 元", 5)
    p.locator(".chat-turn").last.get_by_text("预约体验", exact=True).first.click()
    p.locator(".slots button").first.click()
    p.locator(".dialog input").first.fill("V3测试")
    p.locator(".agree input").check()
    button("确认预约").click()
    expect(p.locator(".visit").first).to_contain_text("待确认")
    button("取消预约").click()
    expect(p.locator(".visit").first).to_contain_text("已取消")
    button("AI 导购").click()
    expect(p.locator(".trace")).to_have_count(5)
    if width == 390:
        button("会话").click()
    p.once("dialog", lambda dialog: dialog.accept())
    button("删除会话").click()
    expect(p.locator(".welcome")).to_be_visible()
    assert not errors, errors
    print(width, "advisor passed")
    p.close()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge")
    for width in (1400, 390):
        check(browser, width)
    browser.close()
