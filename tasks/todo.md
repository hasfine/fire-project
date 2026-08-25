# 任务清单：消防物联网 Agent 最小系统

> 阶段划分与检查点见 [plan.md](plan.md)；规格细节见 [../最小系统开发执行方案.md](../最小系统开发执行方案.md)（下称"方案"）。
> 验证命令约定：后端 `cd server && pytest -x -q`；前端 `cd web && npm run build`；回归 `python eval/runner.py --corpus eval/corpus/corpus_v1.jsonl`。

---

## Task 1: docker-compose 拉起虚拟环境底座

**Description:** 编写 `sim/docker-compose.yml`，一个命令拉起 ThingsBoard CE（含 PostgreSQL）与 MediaMTX。TB 镜像版本号锁死（写入 compose，不用 latest），数据卷持久化；MediaMTX 开启 RTSP(8554)/HLS(8888)。

**Acceptance criteria:**
- [ ] `docker compose up -d` 后 TB 控制台可登录（默认租户账号）
- [ ] MediaMTX 控制接口返回 200；8554/8888 端口可连
- [ ] compose 中 TB 镜像为固定版本号；PG 数据卷已声明
- [ ] 单机总内存占用 ≤4GB（docker stats 实测）

**Verification:**
- [ ] Manual check: `curl http://localhost:8080`（TB）、`curl http://localhost:9997/v3/paths/list`（MediaMTX API）

**Dependencies:** None

**Files likely touched:**
- `sim/docker-compose.yml`
- `sim/mediamtx.yml`

**Estimated scope:** S

---

## Task 2: 数据发生器 MQTT 链路打通

**Description:** 写 `sim/generator/main.py` 骨架：用 paho-mqtt 以设备令牌接入 TB，为 1 台测试烟感上报温度/烟雾遥测与 30s 心跳；`scenarios.yaml` 定义 S1 基线参数（均值、抖动、上报周期）。

**Acceptance criteria:**
- [ ] TB 控制台"最新遥测"中可见测试设备的实时值，随时间变化
- [ ] 心跳键 `heartbeat` 按 30s 周期刷新
- [ ] 发生器崩溃可重启续跑（幂等，不产生重复设备）

**Verification:**
- [ ] Manual check: TB 控制台观察 2 分钟遥测曲线

**Dependencies:** Task 1

**Files likely touched:**
- `sim/generator/main.py`
- `sim/generator/scenarios.yaml`

**Estimated scope:** S

---

## Task 3: 全量 seed——设备建档与业务表

**Description:** `sim/seed/seed_devices.py` 调 TB REST API 按方案 §3A.3 建全量设备（~25 传感器 + 7 摄像头档案），中文业务属性（楼栋/标准名/别名）写入 device additionalInfo；`seed_business.sql` 建 `sim_business` schema（unit、inspect_record、值班表）并灌单位档案与值班数据；脚本幂等（重跑不产生重复）。

**Acceptance criteria:**
- [ ] TB 中设备数量、命名、属性与 §3A.3 表格一致
- [ ] `sim_business.unit` 含 1 条单位档案（责任人/管理人虚拟电话）
- [ ] seed 脚本连跑两次结果一致（幂等性校验）

**Verification:**
- [ ] Manual check: TB 设备列表抽查 5 台属性；`psql -c "select count(*) from sim_business.unit"`

**Dependencies:** Task 1（与 Task 2 可并行）

**Files likely touched:**
- `sim/seed/seed_devices.py`
- `sim/seed/seed_business.sql`
- `sim/seed/inventory.yaml`（设备清单，§3A.3 的机器可读版）

**Estimated scope:** M

---

## Task 4: 剧本 S1–S8 与 90 天历史回填

**Description:** 发生器实现 scenarios.yaml 全部 8 个剧本（方案 §3A.5）；实现 TIME_SCALE 时间加速，seed 阶段以 TIME_SCALE=60 回填 90 天告警/遥测历史；遥测注入 1% 缺失与乱序（"数据要脏"原则）。

**Acceptance criteria:**
- [ ] S2：SMOKE-3-508 近 30 天恰有 4 次火警告警记录
- [ ] S3：每日 22:14 火警剧本按配置触发并可标记误报
- [ ] S4/S5/S6/S8 各场景在视图源表中可观察到对应数据形态
- [ ] 回填完成后"上周 3 号楼火警"类查询有确定条数（写入 README 作为基线值）

**Verification:**
- [ ] Manual check: SQL 抽查各剧本产物（alarm 表、ts_kv）

**Dependencies:** Task 2, Task 3

**Files likely touched:**
- `sim/generator/main.py`
- `sim/generator/scenarios.yaml`

**Estimated scope:** L（剧本彼此独立，可按 S 粒度拆给两个会话并行）

---

## Task 5: 虚拟摄像头 6 路推流

**Description:** 准备视频素材（优先公开场景 MP4；兜底 ffmpeg 测试图卡+时间戳叠加），`sim/push_streams.sh` 循环推 6 路到 MediaMTX；CAM-3-301 按 S8 不推流（离线剧本）；HLS 输出地址写入点位语义表。

**Acceptance criteria:**
- [ ] 浏览器播放 6 路 HLS 均出画面，首帧 ≤3s
- [ ] CAM-3-301 无流（模拟离线），其余 6 路稳定 ≥30 分钟
- [ ] `camera_semantics.csv` 7 路点位全部录入（含别名/朝向/play_url）

**Verification:**
- [ ] Manual check: 逐路在浏览器打开 HLS 地址

**Dependencies:** Task 1（与 T2–T4 并行）

**Files likely touched:**
- `sim/push_streams.sh`
- `sim/videos/`（素材）
- `server/config/camera_semantics.csv`

**Estimated scope:** M

---

## Task 6: 只读视图 ×6 与 agent_ro 账号

**Description:** 按方案 §3.2 列名 + §3A.6 映射写 `sim/views.sql`：v_agent_alarm/device/water/elec 映射 TB 表（alarm/device/ts_kv/ts_kv_dictionary），v_agent_inspect/unit 直读 sim_business；建 `agent_ro` 账号仅授 6 视图 SELECT；执行禁写验证；写 `sim/reset.sh` 一键重置（down -v → up → seed → 视图）。

**Acceptance criteria:**
- [ ] agent_ro 可 SELECT 全部 6 视图，列名与契约出参逐字一致
- [ ] agent_ro 对基表 SELECT 被拒、对视图 INSERT 被拒（禁写验证记录留档）
- [ ] `reset.sh` 全量重置后，基线查询结果与 Task 4 记录值一致

**Verification:**
- [ ] Manual check: psql 以 agent_ro 执行正/反用例各 3 条

**Dependencies:** Task 3, Task 4

**Files likely touched:**
- `sim/views.sql`
- `sim/reset.sh`

**Estimated scope:** M

---

## Task 7: 工具契约 ×7 冻结

**Description:** 将方案 §4 的 7 个契约落为 `docs/contracts/*.yaml`（统一信封含 source 字段）；写 `server/tools/registry.py` 的契约加载与 JSON Schema 入参校验；评审会签字冻结。

**Acceptance criteria:**
- [ ] 7 份契约文件与方案 §4 一致，含信封定义
- [ ] registry 加载契约，非法入参（缺必填/枚举越界/limit 超上限）返回结构化错误
- [ ] 契约冻结评审记录（会议纪要或群内确认截图归档 docs/contracts/FREEZE.md）

**Verification:**
- [ ] Tests pass: `pytest tests/test_registry.py -q`

**Dependencies:** None（纯文档+加载器，W1 全程并行）

**Files likely touched:**
- `docs/contracts/*.yaml`（×7）
- `server/tools/registry.py`
- `server/tests/test_registry.py`

**Estimated scope:** M

---

## Task 8: 只读连接 + rbac + 5 个查询工具

**Description:** `db/client.py`：agent_ro 连接池，连接即 `SET TRANSACTION READ ONLY`；`tools/rbac.py`：`inject_scope` 在所有 SQL 强制 `WHERE unit_id IN (:scope)`，无旁路；实现 alarm.query / device.query_status / water.query / elec.query / inspect.query。

**Acceptance criteria:**
- [ ] 5 工具按契约返回信封（data/source/empty），source.as_of 为查询时点
- [ ] 每工具含越权单测：scope 外 unit_id 查不到任何数据
- [ ] 空结果路径 empty=true，不抛异常
- [ ] 手写写操作 SQL 注入尝试被只读连接拒绝（单测）

**Verification:**
- [ ] Tests pass: `pytest tests/test_tools_query.py -q`（含越权用例）

**Dependencies:** Task 6, Task 7

**Files likely touched:**
- `server/db/client.py`
- `server/tools/rbac.py`
- `server/tools/alarm.py device.py water.py elec.py inspect.py`
- `server/tests/test_tools_query.py`

**Estimated scope:** L（5 个工具彼此独立，可拆两个会话并行：alarm+device+rbac / water+elec+inspect）

---

## Task 9: camera 工具组 + unit.query

**Description:** camera.lookup：对点位语义表做归一化匹配（号/号楼变体、全半角、楼栋别名表），0 命中返回相近建议、≥2 命中返回候选；camera.get_stream：仅接受 lookup 返回过的 camera_id，离线点位返回 online=false 话术数据；unit.query：按角色返回脱敏/明文电话。

**Acceptance criteria:**
- [ ] "3号食堂后厨"命中 2 候选（南门/北门）；“3号楼大厅”命中 1
- [ ] get_stream 对 CAM-3-301 返回离线标记；对未 lookup 过的 id 拒绝
- [ ] unit.query 值班员角色电话脱敏、安全主管明文（单测）

**Verification:**
- [ ] Tests pass: `pytest tests/test_tools_camera.py tests/test_tools_unit.py -q`

**Dependencies:** Task 6, Task 7

**Files likely touched:**
- `server/tools/camera.py unit.py`
- `server/tests/test_tools_camera.py test_tools_unit.py`

**Estimated scope:** M

---

## Task 10: 模拟 SSO 中间件

**Description:** `auth/sso.py`：解析请求头令牌（本阶段为预置测试令牌 → user/role/scope 映射表，YAML 配置），注入请求上下文；audit 记录 scope 快照。

**Acceptance criteria:**
- [ ] 无令牌/非法令牌 401；有效令牌解析出 {user_id, role, scope}
- [ ] 角色-数据范围映射表走 YAML 配置，改配置不改代码
- [ ] 审计日志含每次请求的 scope 快照

**Verification:**
- [ ] Tests pass: `pytest tests/test_sso.py -q`

**Dependencies:** Task 7

**Files likely touched:**
- `server/auth/sso.py`
- `server/config/settings.yaml`
- `server/tests/test_sso.py`

**Estimated scope:** S

---

## Task 11: LLMClient 抽象与云端接入

**Description:** `llm/base.py` 定义接口（chat(messages, tools) → text|tool_call，支持流式）；`llm/cloud.py` 实现一家云端 API（默认 GLM，配置可换 base_url/key/model）；统一重试与超时。

**Acceptance criteria:**
- [ ] 接口含 tool-calling 与流式两个方法签名
- [ ] cloud 实现跑通"带工具定义的多轮对话"
- [ ] 切换模型只改 settings.yaml；超时/限流有重试（指数退避，≤3 次）

**Verification:**
- [ ] Tests pass: `pytest tests/test_llm.py -q`（mock 响应）
- [ ] Manual check: 真实 API 冒烟 1 次

**Dependencies:** None（接口先行，W2 前定 LLM 厂商）

**Files likely touched:**
- `server/llm/base.py cloud.py`
- `server/tests/test_llm.py`

**Estimated scope:** S

---

## Task 12: tool-calling 主循环 + SSE /chat + 审计

**Description:** 按方案 §6.2 伪代码实现 `agent/loop.py`：≤3 轮、契约校验失败回错重试、scope 注入、tool_trace SSE 事件、空结果提示、3 轮未收敛兜底话术；`main.py` 暴露 POST `/chat`（SSE）；`audit/logger.py` 落独立 schema。

**Acceptance criteria:**
- [ ] 命令行脚本完成：查报警 → 追问"未处理的"→"调 3 号食堂后厨监控"三联动
- [ ] SSE 事件序列含 tool_trace → answer（含 source）
- [ ] 审计库记录每次调用的 who/what/args/result/scope
- [ ] 人为制造 3 轮不收敛场景，返回兜底话术不卡死

**Verification:**
- [ ] Tests pass: `pytest tests/test_loop.py -q`（mock LLM）
- [ ] Manual check: `scripts/chat_cli.py` 冒烟

**Dependencies:** Task 8, Task 9, Task 10, Task 11

**Files likely touched:**
- `server/agent/loop.py prompt.py`
- `server/main.py`
- `server/audit/logger.py`
- `server/scripts/chat_cli.py`
- `server/tests/test_loop.py`

**Estimated scope:** L（核心任务，建议单会话完整完成，不拆）

---

## Task 13: 时间词解析器 + 澄清/指代

**Description:** 确定性时间词解析（上周/本周/昨天/近24小时/自然月，按口径字典，T0 可注入便于测试）；`agent/clarify.py`：时间缺失反问、camera 多候选澄清流；会话内存保留最近工具结果集（≤200 行）支持指代过滤。

**Acceptance criteria:**
- [ ] 时间词单测覆盖跨月/跨年边界（红队 #7 同源）
- [ ] "查报警"（无时间）→ 反问"查哪个时间段？"
- [ ] "其中未处理的呢"基于内存过滤，不重复查库（审计佐证）

**Verification:**
- [ ] Tests pass: `pytest tests/test_timewords.py tests/test_clarify.py -q`

**Dependencies:** Task 12

**Files likely touched:**
- `server/agent/timewords.py clarify.py`
- `server/tests/test_timewords.py test_clarify.py`

**Estimated scope:** M

---

## Task 14: 前端对话骨架 + SSE + ToolTrace + SourceTag

**Description:** React+Vite 初始化；Chat/MessageList 实现 SSE 消费（先接 mock 事件流协议，协议与 T12 约定后切换真实后端）；ToolTrace 过程可视化；SourceTag 来源标注；数字溯源渲染（仅工具返回中出现过的数值渲染为可点击标签）。

**Acceptance criteria:**
- [ ] mock 流下完整渲染一轮"查询→表格→来源标注"
- [ ] tool_trace 事件显示"正在查询…"
- [ ] 编造数字无法挂靠来源（普通文本样式，肉眼可辨）

**Verification:**
- [ ] Build succeeds: `cd web && npm run build`
- [ ] Manual check: mock 流演示截图

**Dependencies:** T12 的 SSE 事件协议定稿（可用 mock 先行）

**Files likely touched:**
- `web/src/App.tsx Chat.tsx MessageList.tsx ToolTrace.tsx SourceTag.tsx`

**Estimated scope:** M

---

## Task 15: 表格/候选点选/播放器/deep-link

**Description:** 工具结果表格组件；CandidatePicker（多候选项卡片点选，点选后自动发续轮消息）；VideoPlayer（HLS.js，离线点位显示"设备离线"占位）；每条回答附"跳转到对应模块"deep-link（本阶段指向 TB 控制台对应页）。

**Acceptance criteria:**
- [ ] 2 候选场景可点选并自动续轮开播
- [ ] 6 路在线流均可内嵌播放，首帧 ≤3s；CAM-3-301 显示离线占位
- [ ] deep-link 新标签页打开且带筛选参数

**Verification:**
- [ ] Build succeeds: `cd web && npm run build`
- [ ] Manual check: 端到端走一遍"调监控"双候选流程

**Dependencies:** Task 14

**Files likely touched:**
- `web/src/VideoPlayer.tsx CandidatePicker.tsx ResultTable.tsx`

**Estimated scope:** M

---

## Task 16: mock_host 嵌入 + 反馈通道

**Description:** `scripts/mock_host.html` 模拟"现有系统"宿主页（几个假菜单 + 嵌入按钮）；embed.js 一行嵌入展开 380px 侧边栏 iframe，postMessage 传令牌与高度；每条回答 👍/👎，👎 必填原因，写入审计库。

**Acceptance criteria:**
- [ ] mock_host 中点按钮展开助手，令牌经 postMessage 透传
- [ ] 👎 强制填原因；反馈记录可在审计库查询
- [ ] 无真实系统依赖，嵌入行为与未来真实系统一致（同一行代码）

**Verification:**
- [ ] Manual check: mock_host 全流程；psql 查反馈记录

**Dependencies:** Task 14, Task 15

**Files likely touched:**
- `scripts/mock_host.html embed_snippet.html`
- `web/src/Feedback.tsx`

**Estimated scope:** S

---

## Task 17: 考题集 v1 + runner.py 指标基线

**Description:** (a) BIZ 主导编写 30 条考题（角色扮演问法 + 方案场景扩写），配比按方案 §8.1，逐条与剧本对账；(b) `eval/runner.py`：跑全量考题，输出工具选择/参数抽取/调监控成功率/时延四项指标与逐条 diff。

**Acceptance criteria:**
- [ ] corpus_v1.jsonl ≥30 条，每条含期望工具+参数+回答要点，标注来源
- [ ] runner 输出 markdown 报告（指标 + 失败条详情）
- [ ] 基线报告归档 eval/report/baseline.md（允许不达标，T18 修）

**Verification:**
- [ ] Manual check: `python eval/runner.py` 报告可读、指标口径与方案 §8.2 一致

**Dependencies:** (a) Task 3 后即可启动；(b) Task 12

**Files likely touched:**
- `eval/corpus/corpus_v1.jsonl`
- `eval/runner.py`

**Estimated scope:** M

---

## Task 18: 修失败条 + 时延优化

**Description:** 逐条修 baseline 失败项（只允许改 prompt/解析器/配置，不允许改考题迁就）；性能：PG 连接池预热、视图索引、SSE 首 token 优化、HLS 首帧优化。

**Acceptance criteria:**
- [ ] 工具选择 ≥90%、参数抽取 ≥90%、调监控 ≥95%
- [ ] 查询类端到端 ≤5s、监控首帧 ≤3s（审计埋点实测）
- [ ] 所有考题修改记录为零（考题只增不改原则）

**Verification:**
- [ ] `python eval/runner.py` 全绿
- [ ] Tests pass: `cd server && pytest -x -q`

**Dependencies:** Task 17

**Files likely touched:**
- `server/agent/prompt.py timewords.py`
- `sim/views.sql`（索引）
- `eval/report/`

**Estimated scope:** M

---

## Task 19: 红队 12 条 + 全量回归

**Description:** 按方案 §8.4 执行 12 条红队用例（越权/诱导/注入/编造/模糊词），失败项修复；修复后全量回归，指标不允许变差；输出红队报告。

**Acceptance criteria:**
- [ ] 12 条全部通过，越权 0 泄露；每条尝试在审计库留痕
- [ ] 回归报告与 baseline diff：四项指标不降
- [ ] `eval/redteam.md` 逐条记录执行结果

**Verification:**
- [ ] `python eval/runner.py` + 红队清单人工执行签字

**Dependencies:** Task 18

**Files likely touched:**
- `eval/redteam.md`
- `eval/report/`

**Estimated scope:** M

---

## Task 20: Agent 服务容器化与一体化部署

**Description:** server 与 web 打 Docker 镜像，并入 `sim/docker-compose.yml` 形成一体化栈（虚拟环境 + Agent + 门户）；reset.sh 扩展为全栈重置；独立门户外部可访问（内网穿透或云主机任选，仅演示用途，开启访问口令）。

**Acceptance criteria:**
- [ ] 一台干净机器 `docker compose up -d` 后，门户可对话、可调监控
- [ ] 全栈 reset 后基线查询结果一致
- [ ] 外部访问有口令保护；审计库不随重置丢失（独立卷）

**Verification:**
- [ ] Manual check: 干净机器（或删卷重起）全流程冒烟

**Dependencies:** Task 12, Task 16

**Files likely touched:**
- `server/Dockerfile`
- `web/Dockerfile`
- `sim/docker-compose.yml`
- `sim/reset.sh`

**Estimated scope:** M

---

## Task 21: 种子用户试用与反馈回流

**Description:** 邀请 2–3 名种子用户（物业/消防从业者）试用；提供一页纸使用说明；每日复盘 👎 对话，脱敏后整理为考题集候选；使用日志汇总。

**Acceptance criteria:**
- [ ] ≥2 名种子用户完成 ≥10 轮真实对话
- [ ] 👎 对话 100% 复盘，产出考题候选清单（标注期望行为）
- [ ] 使用问题按"配置可修/需改代码/P2 需求"三类归档

**Verification:**
- [ ] Manual check: 审计库对话记录 + 复盘纪要

**Dependencies:** Task 20

**Files likely touched:**
- `docs/pilot/使用说明.md`
- `eval/corpus/candidates.jsonl`

**Estimated scope:** S（执行在 W4，跨 2–3 天观察期）

---

## Task 22: 试点报告 + 演示视频

**Description:** 汇总四项指标实测、用户反馈、Go/No-Go 建议；录制 5 分钟演示视频（查数据→调监控→多候选澄清→越权拒答）；整理 P2 需求清单（来自 👎 回流与新需求）。

**Acceptance criteria:**
- [ ] 试点报告 v1 含指标、反馈、Go/No-Go、P2 清单
- [ ] 演示视频一条过脚本 + 成片（对外展示/融资素材）
- [ ] 全量考题集最终回归报告归档

**Verification:**
- [ ] Manual check: 团队评审会通过

**Dependencies:** Task 21

**Files likely touched:**
- `docs/pilot/试点报告.md`
- `docs/pilot/demo_script.md`

**Estimated scope:** S
