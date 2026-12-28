"""Use the same disposable demo server as knowledge_browser.py."""

from playwright.sync_api import expect, sync_playwright


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 840})
    page.set_default_timeout(6000)
    page.on("dialog", lambda d: d.accept())
    page.goto("http://127.0.0.1:8766/#advisor", wait_until="networkidle")

    def click(name):
        page.get_by_role("button", name=name, exact=True).first.click()

    if width < 600:
        page.locator(".mobile-history").click()
    click("购机偏好")
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("预算上限").fill("6000")
    dialog.get_by_role("checkbox").check()
    click("保存偏好")
    expect(dialog.get_by_role("status")).to_contain_text("已启用")
    click("关闭")
    click("购机偏好")
    expect(dialog.get_by_label("预算上限")).to_have_value("6000")
    click("撤回授权")
    expect(dialog.get_by_role("status")).to_contain_text("已停用")
    click("删除偏好")
    expect(dialog.get_by_role("status")).to_contain_text("未保存")
    assert dialog.evaluate("d=>d.scrollWidth<=d.clientWidth")
    page.close()
    print(width, "preferences passed")


with sync_playwright() as driver:
    browser = driver.chromium.launch(channel="msedge")
    for width in (1400, 390):
        check(browser, width)
    browser.close()
