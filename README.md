# SmartPick AI · 消费电子零售助手

SmartPick AI 是一个面向消费电子门店的 B2B2C MVP。顾客可以通过对话选机、查询门店政策和预约体验。店员可以在工作台确认接待、登记到店并查看咨询与预约数据。V0.9 使用模拟门店、商品和库存，可在本地完整演示。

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

## 架构与工程取舍

Vue 3、TypeScript 和 Vite 构建前端。FastAPI 装配 API 和静态页面。后端采用模块化单体，通过 SQLAlchemy 访问 SQLite，也提供 PostgreSQL 的 Compose 配置。

| 模块 | 职责 |
| --- | --- |
| [advisor](backend/advisor) | LangGraph 只读工具规划、导购和流式会话 |
| [knowledge](backend/knowledge) | 门店政策、文档检索和引用 |
| [visits](backend/visits) | 对话预约草稿、共享预约服务和状态转换 |
| [store](backend/store) | 商店接口、换新估价和门店工作台 |
| [core](backend/core) | 数据访问、请求模型、权限检查和模型客户端 |
| [frontend/src](frontend/src) | 导购、选机、工作台和共享组件 |

会话入口把预约意图交给确定性流程，用户通过确认卡提交。服务端校验访客身份、卡片版本、报价、库存和时段。预约变更和会话回执在同一事务内提交，重复确认返回原回执。[导购实现](docs/03-导购Agent.md) · [预约事务](docs/05-对话预约.md)

## 测试与评测

在仓库根目录运行以下命令。pytest 使用独立 SQLite 临时库。

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m pytest -q -s tests/test_booking.py::test_booking_scorecard
npm.cmd --prefix frontend run build
```

V0.6 用同一套 20 条任务比较本地规则和 Qwen 在线模式。两种模式均完成 20/20 条任务，未确认写入和重复预约均为 0。在线模式有 2 轮规划降级，服务端轮次 p95 为 7,964 ms，本地为 29 ms。异常用例另覆盖并行查询部分失败、并发、越权、报价变化、时段满额和模型超时。[评测结果与复测命令](docs/06-评测与部署.md)

浏览器回归使用 Playwright 和 Microsoft Edge。先在独立终端设置临时数据库并启动测试服务，再运行 `python tests/booking_browser.py`。

```powershell
$bookingTestDb = Join-Path ([IO.Path]::GetTempPath()) ("smartpick-" + [guid]::NewGuid() + ".db")
$env:DATABASE_URL = "sqlite:///" + ($bookingTestDb -replace '\\', '/')
.venv/Scripts/python.exe -m uvicorn backend.main:app --port 8766
```

## 在线模型与部署

- 后端读取 `DASHSCOPE_API_KEY` 和可选的 `DASHSCOPE_BASE_URL`。导购默认使用 `qwen-plus`。在线演示使用虚构咨询和图片，调用可能计费。
- Docker Compose 使用 PostgreSQL 17。设置 `POSTGRES_PASSWORD` 后运行 `docker compose up --build`。V0.7 已在独立 Compose 实例上验证 PostgreSQL 17.12、预约幂等、取消、数据库重启后持久化，以及桌面和手机上的门店转交与复测。
- 员工会话持久化，演示认证默认关闭。外部试点前需配置 HTTPS、登录限流、真实库存及数据保留策略。
