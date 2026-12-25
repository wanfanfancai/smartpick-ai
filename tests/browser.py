import os

from playwright.sync_api import sync_playwright

with sync_playwright() as w:
    b = w.chromium.launch(channel="msedge")
    for width in [390, 1400]:
        p = b.new_page(viewport={"width": width, "height": 860})
        p.set_default_timeout(3500)
        errors = []
        p.on("pageerror", lambda err, errors=errors: errors.append(str(err)))
        p.goto(os.getenv("TEST_URL", "http://127.0.0.1:8766"), wait_until="networkidle")

        def click(q, p=p):
            p.locator(q).first.click()

        def btn(t, p=p):
            p.get_by_role("button", name=t, exact=True).first.click()

        click(".check")
        p.locator(".check").nth(1).click()
        btn("查看对比")
        assert p.locator("th").count() == 3
        btn("智能选机")
        p.locator(".prompt input").fill("6000元以内，拍照好，256GB")
        click(".prompt button")
        p.locator(".answer small").wait_for(timeout=15000)
        print(p.locator(".answer").inner_text())
        assert p.locator(".product").count() == 1
        btn("预约体验")
        click(".slots button")
        p.locator(".dialog input").first.fill("演示用户")
        click(".agree input")
        btn("确认预约")
        p.get_by_text("待确认", exact=True).first.wait_for()
        btn("门店工作台")
        p.locator("input[type=password]").fill("2468")
        btn("进入工作台")
        btn("确认接待")
        p.get_by_text("已确认", exact=True).first.wait_for()
        btn("导购评测")
        btn("运行 12 条用例")
        p.get_by_text("通过 12 / 12").wait_for()
        btn("返回选机")
        btn("我的预约")
        p.get_by_text("已确认", exact=True).wait_for()
        btn("取消预约")
        p.get_by_text("已取消", exact=True).wait_for()
        assert not errors, errors
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print(width, "OK")
        p.close()
    b.close()
