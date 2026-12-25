"""Render reviewed summaries, one sourced topic per page, with selectable Chinese text."""

import json
from html import escape
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "docs" / "sources"
OUT = ROOT / "reference"
OUT.mkdir(exist_ok=True)
manifest = json.loads((SOURCES / "sources.json").read_text(encoding="utf8"))
topics = [
    (
        "iphone17",
        "iPhone 17 · 屏幕与续航",
        "规格速查",
        [
            "屏幕与刷新率",
            "6.3 英寸 OLED 全面屏，支持全天候显示和 ProMotion 自适应刷新率，最高可达 120Hz。",
        ],
        ["容量与芯片", "配备 A19 芯片，机身重量约 177 克。容量提供 256GB 和 512GB。"],
        [
            "视频播放",
            "视频播放最长可达 30 小时，流媒体视频播放最长可达 27 小时。实际使用时间与设置、网络和使用方式有关。",
        ],
    ),
    (
        "air",
        "iPhone Air · 厚度与续航",
        "规格速查",
        ["重量与厚度", "机身厚度 5.64 毫米，重量约 165 克。采用钛金属设计。"],
        ["容量与芯片", "配备 A19 Pro 芯片。容量提供 256GB、512GB 和 1TB。"],
        [
            "视频播放",
            "单机视频播放最长可达 27 小时。搭配 iPhone Air 专用 MagSafe 电池时，最长可达 40 小时，两者测试条件不同。",
        ],
    ),
    (
        "iphone16",
        "iPhone 16 · 机身与电池",
        "规格速查",
        ["重量与厚度", "机身重量约 170 克，厚度 7.80 毫米，铝金属设计。"],
        [
            "芯片与防护",
            "配备 A18 芯片。实验室条件下防溅、抗水、防尘达到 IP68 级别，不能据此承诺进水保修。",
        ],
        [
            "视频播放",
            "视频播放最长可达 22 小时，流媒体视频播放最长可达 18 小时。实际续航取决于使用习惯。",
        ],
    ),
    (
        "battery",
        "电池保养与长期存放",
        "使用指南",
        [
            "长期存放要留多少电量",
            "长时间不用设备时，建议把电量保持在约 50%，避免完全放空或充满后长期闲置。",
        ],
        ["如何省电", "电量较低时可以打开低电量模式，减少部分后台活动，延长本次充电的使用时间。"],
        [
            "延缓电池老化",
            "优化电池充电会参考日常充电习惯调整充电过程。可用选项取决于具体机型和系统版本。",
        ],
    ),
    (
        "switch",
        "安卓换机与数据迁移",
        "使用指南",
        [
            "安卓手机怎么迁移到 iPhone",
            "在原手机上下载「转移到 iOS」App，按指引把资料转移到新 iPhone。",
        ],
        [
            "可以迁移哪些资料",
            "可转移的内容包括联系人、信息、照片、视频、邮件账户和通话记录等。具体支持内容请核对 App 提示。",
        ],
        [
            "换机前准备",
            "建议先备份，在新机上核对重要资料后再抹掉旧设备。不要仅凭迁移完成提示就删除原始数据。",
        ],
    ),
    (
        "trade",
        "Apple Trade In · 旧机折抵",
        "渠道说明",
        [
            "旧机怎么换购",
            "Apple Trade In 可通过 Apple 线上渠道或 Apple Store 零售店办理折抵。具体条件以办理渠道要求为准。",
        ],
        [
            "线上估价和门店验机",
            "旧机实际状况与在线描述不一致时，店内评估金额可能不同。SmartPick 模拟估价不属于 Apple 官方报价。",
        ],
        [
            "旧机隐私",
            "交回设备前请备份、转移资料并抹掉个人数据。请先核实新设备上重要内容是否齐全。",
        ],
    ),
    (
        "returns",
        "Apple Store · 退货与退款",
        "渠道说明",
        [
            "适用范围",
            "本页仅概述 Apple Store 销售渠道的帮助信息。授权经销商和其他零售商应按原销售渠道核实，不可直接套用。",
        ],
        [
            "退货期限",
            "在 Apple Store 购买且符合退货条件的商品，可在交付之日起 14 个自然日内申请退货。需同时核对 iPhone 或 iPad 专项条款及销售与退款政策。",
        ],
        [
            "门店处理",
            "仅凭设备已激活这一信息无法确认是否符合退货条件。请保留购买凭证，向原销售渠道咨询。",
        ],
    ),
]
style = """@page{size:A4;margin:0}*{box-sizing:border-box}body{margin:0;font:16px/1.8 'Microsoft YaHei';color:#172b48}section{position:relative;height:296mm;padding:19mm;break-after:page;border-top:9px solid #285ee3}section:last-child{break-after:auto}header{display:flex;justify-content:space-between;font-size:15px;color:#254fa3;border-bottom:1px solid #dde6f6;padding-bottom:16px}h1{font-size:32px;margin:42px 0 8px}em{font-style:normal;color:#5c6a80;font-size:14px}article{margin-top:36px;border-left:4px solid #bad2ff;padding-left:20px}h2{font-size:20px;margin:0 0 6px;color:#1d51bc}p{margin:0}footer{position:absolute;left:19mm;right:19mm;bottom:18mm;background:#eff5ff;border-radius:12px;padding:19px;font-size:14px}a{color:#254fa3}"""
pages = []
for index, (key, title, category, *blocks) in enumerate(topics, 1):
    origin = manifest[key]
    url = escape(origin["url"])
    content = "".join(
        f"<article><h2>{escape(h)}</h2><p>{escape(text)}</p></article>" for h, text in blocks
    )
    pages.append(f"""<section><header><b>SmartPick　智选 / 零售知识库</b><span>{category}　{index:02} / 07</span></header>
    <h1>{title}</h1><em>公开资料摘要 · 非 Apple 官方文件 · 门店价格与售后以实际渠道为准</em>{content}
    <footer>资料来源　{escape(origin["title"])}<br><a href="{url}">{url}</a><br>采集时间　{origin["accessed"]}　｜　适用地区　中国大陆</footer></section>""")
with sync_playwright() as api:
    browser = api.chromium.launch(channel="msedge")
    page = browser.new_page()
    page.set_content('<meta charset="utf-8"><style>' + style + "</style>" + "".join(pages))
    page.pdf(path=str(OUT / "Apple-China.pdf"), prefer_css_page_size=True, print_background=True)
    browser.close()
