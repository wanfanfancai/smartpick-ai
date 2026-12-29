# SmartPick AI · 消费电子零售助手

SmartPick AI 是一个面向消费电子门店的 B2B2C MVP。顾客可以通过对话选机、查询门店政策和预约体验。店员可以在工作台确认接待、登记到店并查看咨询与预约数据。V0.16 使用模拟门店、商品和库存，可在本地完整演示。

![SmartPick AI 导购界面](docs/agent-result-1400.png)

## 本地运行

安装 Python 3.14 和 Node.js 24，从仓库根目录运行以下命令。启动脚本会准备 Python 环境、构建前端并启动 API。无模型密钥时可用本地规则体验选机和预约。

```powershell
git clone https://github.com/wanfanfancai/smartpick-ai.git
cd smartpick-ai
./start.ps1
```

打开 [AI 导购](http://127.0.0.1:8765/#advisor)。员工工作台默认使用账号登录。只在本机演示时可使用 `./start.ps1 -DemoAuth` 启用体验码，默认 `2468`，可通过 `STAFF_PIN` 覆盖。SQLite 数据保存在 `var/data/smartpick.db`。

## 两分钟演示

1. 输入「预算 6000，推荐两款拍照好的手机」，再输入「第一款明晚能约吗？」。
2. 输入「帮我约最早的那个」，核对门店、机型、报价和时段。可以先改为后天，再选择新时段。
3. 填写虚构昵称并授权，点击确认。记录预约编号，再到同一门店的工作台核对状态。
4. 回到对话，输入「取消刚才的预约」，点击确认并在「我的预约」核对状态。
5. 另开一段对话问「iPhone 17 刷新率是多少」，展开引用查看依据。

工作台还支持知识库文档管理、导购评测及客户跟进草稿。换新页面支持按机况估价，配置在线模型后可用照片辅助初筛。[预约演示与边界](docs/05-对话预约.md) · [知识库](docs/04-知识库.md) · [工作台截图](docs/dashboard-1400.png)

## V0.7 门店接手与知识复测

知识库拒答后，顾客可确认将当前问题转交本店。店员在工作台标记原因，发布资料后可用原问题复测并人工确认引用是否相关。[转交流程与部署验收](docs/07-转门店与复测.md)

## V0.8–V0.9 员工身份、审计与试点指标

员工账号按门店或商户授权，关键操作可在工作台追溯。经营看板展示转化、转人工等待、复测和模型降级。预约确认的响应中断后，顾客端可以查询回执。[账号开通、数据升级与验收](docs/08-09-身份审计与试点.md)

## V0.10–V0.11 导购可靠性与记忆

在 AI 导购的会话栏打开「购机偏好」，填写预算、最低容量、使用重点或目标机型，勾选同意后保存。新对话输入「推荐两款」，再输入「预算改成 5000」验证覆盖。只有主动保存才会改变长期偏好。偏好按访客 Cookie 和商户隔离，可在同商户门店复用，最长生效 30 天。清除 Cookie 或访客身份到期后无法取回。撤回立即停止后续调用，删除清除偏好表记录，两者均保留历史对话。过期记录停止使用，当前没有定时清理任务。

- 会话条件优先于长期偏好，当前轮的明确修改优先。规划保留当前意图、结构化条件和最近候选，从最近 32 条问题中由近及远去重。按 UTF-8 字节保守估算动态输入的 Token 上限，规划数据 2048、摘录原文 4096，固定系统指令及工具定义另计。规划、摘录和体验建议分别限制输出为 420、400 和 180 Token。
- 单进程按分钟限流，SMARTPICK_VISITOR_RPM 默认 120，客户端 IP 上限为其 5 倍，SMARTPICK_MERCHANT_RPM 默认 1200。超限返回 429 和 Retry-After。多实例部署需共享计数，代理部署需正确配置可信来源。
- SMARTPICK_TURN_SECONDS 默认 15 秒，控制规划等待、只读工具和上游重试。每轮最多六种工具，每批最多三个，全局最多 12 个工作线程。SMARTPICK_UPSTREAM_CONCURRENCY 默认 8。只读调用共享两次重试，遇到 429 优先遵守 Retry-After，预算不足时停止本轮上游调用。已开始的流式输出和预约写入不自动重放。超时不会强制中止已运行的驱动调用。
- API 返回 X-Request-ID 和 X-Trace-ID。OpenTelemetry 在应用日志中输出 JSON，按 trace_id 关联规划、模型、检索、工具与确认，按 request_id 核对请求。默认无需独立采集服务。

工作台「知识库 → 检索评测」使用当前商户生效资料。POST /api/staff/{store_id}/knowledge/report 返回 18 条固定本地样本及逐题耗时。Recall@3 统计可答题中正确片段进入前三的比例。依据正确率统计已作答题中引用片段正确且回答、原文都包含预设短语的比例。应拒答命中率和误拒答率分别以无依据题、可答题为分母。这是固定回归，不能替代真实顾客试点和人工语义审核。

升级前备份 SQLite 文件或对 PostgreSQL 执行 pg_dump。启动时迁移 2 新增 preferences 表。回退可先停服并恢复上一版应用，保留新增表。需要恢复旧数据时使用升级前备份，注意备份后的新增业务记录。GitHub Actions 在推送和 PR 时执行 Ruff、pytest、前端构建、Compose 迁移复跑及数据库重启验收。

## V0.12 · 预约任务恢复和局部重规划

在朝阳大悦城店发送「帮我约 17 Pro Max 明天最早的」。模拟数据中该款缺货，选择海淀店同款或本店替代机型后刷新页面。重新打开对话会核对报价、库存和时段。无变化时保留原卡，有变化时展示更新后的选择。确认提交仍需本人填写昵称、勾选授权并点击确认。发送「放弃预约」结束当前任务，已经提交的预约不受影响。

- [预约工作流](backend/advisor/workflow.py) 使用 LangGraph interrupt 和 Command(resume)。每个会话只保留一个等待中的任务。每次调用独立使用 InMemorySaver，等待时将最新检查点和中断引用以 JSON 写入业务数据库，与会话版本在同一事务提交。仅支持当前单中断图，升级 LangGraph 时需复测快照兼容性。模型调用和处理中断的 HTTP 流不会从半途重放。
- 重新打开时客户端调用 `POST /api/shop/{store_id}/chats/{chat_id}/resume?revision=N`。按服务端门店、访客、会话、版本和任务校验，确认接口仍会在事务中复查。任务空闲 24 小时失效，最多保留 24 个等待步骤，连续三次提交相同结果时提示修改或放弃。完成、放弃、删除会话或切换到其他咨询时结束原任务。过期检查点启动时清理，旧卡保留在历史中。
- 导购先规划并行只读工具，再按查询结果最多补查一次未执行的工具。指定机型确实缺货才自动查同商户门店；其他门店查询失败时可补充本店结果，明确标注失败。两次共用单轮限额。「停止查询」按请求 ID 取消单进程内的进行中查询，阻止后续派发和未提交结果写入。已发出的网络请求可能继续至超时，已提交的操作不会撤销。
- 升级前备份数据库。迁移 3 新增 booking_checkpoints 表和过期索引。升级前尚未提交的旧确认卡需重新发起，已写入的预约与回执保留。回退时先停止流量、备份和核对新增记录，再恢复旧应用；旧版不检查断点期限，回退期间应暂停对话确认入口。恢复新版本后重新核验未完成任务。
- 使用临时库运行 `python -m pytest -q tests/test_booking.py`，桌面与移动端使用 `python tests/booking_browser.py`。仅对独立测试部署运行 `tests/deployment_smoke.py`，传入 `--base-url`、`--db-container` 和 `--app-container` 会重启指定的应用及数据库容器。

## V0.13 · RAG 检索与知识治理

知识工作台支持按商户、门店和渠道发布资料。同一范围内重复导入相同正文与有效期时复用原记录。Markdown、Word 标题层级和文字 PDF 的表格行可在预览和引用中核对。向量化需再次授权，索引更新只发送缺失或变更的片段。对话中的机型与渠道指代优先用当前问题，条件明确时才补用近期同会话信息。发现相同指标的有效资料给出矛盾数值时，系统拒答并提示门店核实。

复跑评测、查看 BM25 与真实向量及 Cross-Encoder 的实测对比，以及了解迁移与回退步骤，见 [商户知识库](docs/04-知识库.md)。

## V0.14 · Agent 安全与数据保留

对话、知识检索和模型草稿共用可疑指令筛查与敏感文本处理。工具参数、资源权限和预约写入继续由服务端检查。可疑资料在工作台显示「已隔离」，无法预览正文、发布或向量化。图片接口仅在授权后解码 JPEG，校验像素并重新编码，原始 EXIF 不会发送给模型。

浏览器写入核对同源。反向代理部署设置 `SMARTPICK_PUBLIC_ORIGIN` 为用户访问的 HTTPS 源，并启用 `SMARTPICK_SECURE_COOKIES=1`。登录按来源 IP 单独限流，默认每分钟 12 次，并限制并行密码验证。清理默认预览，部署方可以按保留策略执行。 [安全配置与数据保留](docs/07-安全与数据保留.md)

## V0.15.1 · 架构与工程取舍

[系统架构与库存接入说明](docs/01-系统架构.md) 展示一次咨询如何经过规划、只读工具和模型网关。HTTP 与 SSE、轮次协调、会话持久化及预约确认分别维护。商品页和预约复用同一份库存，门店可通过带版本校验的接口批量导入库存。真实 ERP 尚未联调。

Vue 3、TypeScript 和 Vite 构建前端。FastAPI 装配 API 和静态页面。后端采用模块化单体，通过 SQLAlchemy 访问 SQLite，也提供 PostgreSQL 的 Compose 配置。

| 模块 | 职责 |
| --- | --- |
| [advisor](backend/advisor) | LangGraph 只读工具规划、导购和流式会话 |
| [knowledge](backend/knowledge) | 门店政策、文档检索和引用 |
| [visits](backend/visits) | 对话预约草稿、共享预约服务和状态转换 |
| [store](backend/store) | 商店接口、换新估价和门店工作台 |
| [core](backend/core) | 数据访问、库存读写、权限、模型网关和计量 |
| [frontend/src](frontend/src) | 导购、选机、工作台和共享组件 |

会话入口把预约意图交给确定性流程，用户通过确认卡提交。服务端校验访客身份、卡片版本、报价、库存和时段。预约变更和会话回执在同一事务内提交，重复确认返回原回执。[导购实现](docs/03-导购Agent.md) · [预约事务](docs/05-对话预约.md)

## V0.16 · 自动化评测与质量门禁

运行 `python -m scripts.quality`，在独立临时库回放 26 个 Agent 任务和 32 道 RAG 题。报告写入 `var/quality/offline/`。GitHub Actions 比对版本指纹、逐题结果和指标，拦截预约重复、未授权写入、跨租户泄露和已知回归。详见[指标定义、基线复核和在线评测](docs/06-评测与部署.md)。

## 测试与评测

在仓库根目录运行以下命令。pytest 使用独立 SQLite 临时库。

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m pytest -q -s tests/test_booking.py::test_booking_scorecard
.venv/Scripts/python.exe -m pytest -q -s tests/test_reliability.py
npm.cmd --prefix frontend run build
```

V0.6 用同一套 20 条任务比较本地规则和 Qwen 在线模式。两种模式均完成 20/20 条任务，未确认写入和重复预约均为 0。在线模式有 2 轮规划降级，服务端轮次 p95 为 7,964 ms，本地为 29 ms。异常用例另覆盖并行查询部分失败、并发、越权、报价变化、时段满额和模型超时。[评测结果与复测命令](docs/06-评测与部署.md)

浏览器回归使用 Playwright 和 Microsoft Edge。先在独立终端设置临时数据库并启动测试服务，再运行 `python tests/booking_browser.py` 或 `python tests/preferences_browser.py`。

```powershell
$bookingTestDb = Join-Path ([IO.Path]::GetTempPath()) ("smartpick-" + [guid]::NewGuid() + ".db")
$env:DATABASE_URL = "sqlite:///" + ($bookingTestDb -replace '\\', '/')
.venv/Scripts/python.exe -m uvicorn backend.main:app --port 8766
```

## V0.15 · AI 可观测性与成本治理

支持可选 OTLP 导出、流式首事件与首 Token 分析、按商户统计调用费用与每日预算控制。默认不启用外部采集，未配置单价时费用标为未知。参见[配置、报表与回退说明](docs/08-AI可观测性与成本治理.md)。

## 在线模型与部署

- 后端读取 `DASHSCOPE_API_KEY` 和可选的 `DASHSCOPE_BASE_URL`。导购默认使用 `qwen-plus`。在线演示使用虚构咨询和图片，调用可能计费。
- Docker Compose 使用 PostgreSQL 17。设置 `POSTGRES_PASSWORD` 后运行 `docker compose up --build`。V0.7 已在独立 Compose 实例上验证 PostgreSQL 17.12、预约幂等、取消、数据库重启后持久化，以及桌面和手机上的门店转交与复测。
- 员工会话持久化，演示认证默认关闭。外部试点前需配置 HTTPS、可信代理、共享登录配额或网关限流、真实库存及适用的数据保留策略。
