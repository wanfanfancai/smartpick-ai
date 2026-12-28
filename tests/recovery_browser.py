"""Drop a successful confirmation response and check the customer's recovery UI."""

import os

from playwright.sync_api import expect, sync_playwright


def check(browser):
    page = browser.new_page()
    url = os.getenv("BOOKING_TEST_URL", "http://127.0.0.1:8766")
    page.goto(url + "/#advisor")

    def drop_after_commit(route):
        response = route.fetch()
        assert response.ok, response.text()
        route.abort("failed")

    box = page.get_by_label("对话输入")
    box.fill("帮我约17明晚最早的")
    box.press("Enter")
    page.get_by_placeholder("仅用于门店接待").fill("回执验收")
    page.locator(".booking input[type=checkbox]").check()
    page.route("**/confirm", drop_after_commit, times=1)
    page.get_by_role("button", name="确认提交", exact=True).click()
    expect(page.get_by_text("已找回确认结果", exact=False)).to_be_visible()
    visits = page.request.get(url + "/api/mine").json()
    assert len(visits) == 1 and visits[0]["status"] == "待确认"
    page.close()
    print("Browser recovered the committed receipt after a dropped response")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        check(playwright.chromium.launch(channel="msedge"))
