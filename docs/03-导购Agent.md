# 对话式导购 · V0.15.1

## 请求与事件

FastAPI 的 /api/shop/{store_id}/chats 管理对话。POST 创建、GET 列表、GET /{id} 读取历史、DELETE /{id} 删除、POST /{id}/stream 提交一轮。请求携带 text、revision、live。首轮 revision 为 0，每次成功提交后递增。服务端使用访客 Cookie 的摘要和门店共同限定读写范围。

`conversations.py` 负责 HTTP 与 SSE，`turns.py` 产出事件类型和数据。前端以 fetch POST 读取 status、plan、results、delta、done 或 error。代理应关闭该路径缓冲。断流后先读取历史，确认服务端是否已提交。

## 只读流程

1. 预约意图优先交给 [预约流程](05-对话预约.md)。其他咨询读取显式偏好与会话条件，取最近 32 轮中的安全问题作为可用历史，最近两个问题参与知识检索改写。
2. `planning.py` 将当前问题、约束、目录和上一轮候选编号放入规划输入，在 2048 字节的数据预算内从近到远补充去重历史。解析工具名和参数时应用白名单及 Pydantic 校验。模型异常时使用本地规则。
3. `advisor.py` 编排 plan、read 与可选 replan。每批至多三个只读任务，通过 `workers.py` 传播追踪和时间预算。`tools.py` 查询本店或同商户另一家门店的商品、对比、时段、政策与换新指引。缺货时最多补查一次，保留已成功的工具结果。
4. 商品卡直接显示服务端价格和库存。在线规划成功后，`advice.py` 可根据规格和偏好生成体验建议。按句过滤，生成中断保留已验证卡片。网关集中处理可重试的非流式读取与 Token 用量。流式建议不自动重放。
5. `chat_repository.py` 在短事务中检查会话版本、写入轮次和关联统计。冲突时只接受先提交的版本。删除会话同步清理轮次、预约断点、转交及关联统计，已提交预约保留。

## 验证

使用 `tests/test_conversations.py` 检查隔离、参数、并发和建议中断。使用 `tests/test_reliability.py` 检查预算、429、局部降级和预约回执。跨模块约束见[系统架构](01-系统架构.md)。
