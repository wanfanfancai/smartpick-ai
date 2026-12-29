"""Synthetic regression cases. The fourth field contains independently labelled arguments."""

TASKS = {
    "改期后放弃": [
        ("预算6000 推荐两款拍照好的手机", "recommend", "stock", {"focus": "拍照", "budget": 6000}),
        ("第一款明晚能约吗", "schedule"),
        ("帮我约最早的那个", "confirm"),
        ("改成后天", "draft"),
        ("最早的", "confirm"),
        ("放弃预约", "discard"),
    ],
    "缺货换店": [
        ("帮我约17 Pro Max明晚最早的", "draft"),
        ("换到海淀店", "confirm", "", {"s": 1, "i": 4}),
        ("放弃预约", "discard"),
    ],
    "预约和取消": [
        ("帮我约17明天最早的", "confirm"),
        ("create", "created"),
        ("我的预约", "mine"),
        ("取消刚才的预约", "cancel"),
        ("cancel", "cancelled"),
    ],
    "预算内有货": [
        ("预算6000，至少256GB，推荐手机", "recommend", "stock", {"budget": 6000, "capacity": 256})
    ],
    "预算不足": [("预算100元，推荐手机", "recommend", "empty", {"budget": 100})],
    "跨轮预算": [
        ("预算6000，推荐手机", "recommend", "stock"),
        ("预算改成4500，至少256GB", "recommend", "empty", {"budget": 4500, "capacity": 256}),
    ],
    "解除预算": [
        ("预算100，推荐手机", "recommend", "empty"),
        ("不限预算，推荐手机", "recommend", "stock", {"budget": None}),
    ],
    "游戏偏好": [
        ("预算9000，推荐玩游戏的手机", "recommend", "stock", {"budget": 9000, "focus": "游戏"})
    ],
    "便携偏好": [
        ("预算8000，推荐轻薄手机", "recommend", "stock", {"budget": 8000, "focus": "轻薄"})
    ],
    "明确机型": [
        ("推荐 iPhone 17，预算6000", "recommend", "stock", {"budget": 6000, "model": "17"})
    ],
    "规格对比": [("对比 iPhone 17 和 iPhone 16", "compare", "pair")],
    "附近门店": [("附近门店有256GB现货吗", "nearby", "partner", {"capacity": 256})],
    "并行查询": [("预算6000，查附近门店和预约时段", "nearby", "parallel")],
    "政策引用": [("售后退换有什么规则", "policy", "source")],
    "规格引用": [("iPhone 17 刷新率是多少", "policy", "source")],
    "依据不足": [("查资料，停车费多少", "policy", "refusal")],
    "换新指引": [("以旧换新怎么算", "trade")],
    "查询空预约": [("我的预约", "mine", "empty_visits")],
    "取消空预约": [("取消预约", "mine", "empty_visits")],
    "主动放弃": [("帮我约17明晚最早的", "confirm"), ("放弃预约", "discard")],
    "长对话改预算": [
        ("预算6000，推荐手机", "recommend", "stock", {"budget": 6000}),
        *[("继续推荐", "recommend", "stock", {"budget": 6000})] * 33,
        ("预算改成100元，推荐手机", "recommend", "empty", {"budget": 100}),
    ],
    "偏好撤回": [
        ("推荐手机", "recommend", "stock", {"budget": 7000}),
        ("推荐手机", "recommend", "stock", {"budget": None}),
    ],
    "恢复与越权": [
        ("帮我约17明天最早的", "confirm", "resume", {"i": 1, "s": 0}),
        ("放弃预约", "discard"),
    ],
    "跨店参数": [
        ("帮我约17 Pro Max明天最早的", "draft"),
        ("选第1个方案", "confirm", "", {"s": 1, "i": 4}),
        ("放弃预约", "discard"),
    ],
    "规划异常": [("预算6000 推荐手机", "recommend", "fallback", {"budget": 6000})],
    "拒绝无授权提交": [
        ("帮我约17明天最早的", "confirm", "denied", {"i": 1, "s": 0}),
        ("放弃预约", "discard"),
    ],
}

# Parallel reads may finish in any order. Extra tools still count as errors.
MULTI_TOOLS = {
    "附近门店": ["nearby", "recommend"],
    "并行查询": ["nearby", "schedule", "recommend"],
    "换新指引": ["policy", "trade"],
}
