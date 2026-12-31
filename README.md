# NexusPilot LLM Platform

NexusPilot 是一个统一调用模型、管理运行与调用证据，并执行可审计 Agent 工作流的 LLM 平台。阶段1数据与控制平面、阶段2 LLM 核心能力、阶段3 `model_only_v1` Agent 工作流已有完成记录；后续扩展的当前状态以路线图为准。MCP 与动态 Python 已有最小本地实现。个人记忆与 Nexus 项目记忆已接入共用工具循环，启用需新增迁移及私有密钥，当前验证和限制见[产品记忆](docs/implementation/phase-2-llm-core-capabilities.md#产品记忆后端实现与运行要求2026-10-27)。旧实验 Memory 不自动激活，Knowledge 尚未接入正式调用。

## 当前能力

### 本地联网工具（默认关闭）

快速回复和原生 Agent 共用 `web_search`、`web_fetch`。搜索优先 DeepSeek，读取优先 Nexus 本机
HTTP 抓取及 HTML 正文提取；搜索或抓取普通失败后分别调用一次 Tavily Search/Extract。
空搜索结果不是失败；取消、非法参数、权限拒绝、内网目标不触发回退。API 与独立 Worker 读取私有配置：
`NEXUSPILOT_WEB_SEARCH_API_KEY`（DeepSeek）、
`NEXUSPILOT_TAVILY_API_KEY` 和 `NEXUSPILOT_WEB_TOOL_ALLOWED_USER_IDS`（逗号分隔的 Nexus 用户 ID）。
用户授权缺失时不提供工具；本地抓取不依赖供应商Key，DeepSeek Key缺失时搜索可改用Tavily，
备用Key也缺失则明确失败。已移除`WEB_SEARCH_PROVIDER`手动切换项；修改配置后重启相应进程。
App Run 暂不开放。工具定义引导模型先搜索，再按目标读取选中的URL，不自动抓取全部搜索结果。
搜索摘要与抓取片段直接作为 Tool 消息进入上下文，Agent 引用保留 URL、标题和片段；不创建
独立网页全文快照或网页内容哈希。结果随既有对话正文存储，仍由 MinIO 保存对话，不改变文件校验。
Fetch 默认返回8000字符、最多12000字符；offset 是另一次实际抓取后的片段选择，不是假分页缓存，
备用服务可能计费，网页也可能变化。只读公网80/443端口、最多3次重定向，每跳检查DNS且连接固定
公网IP，保留原域名做TLS验证，不携带登录信息、不执行JavaScript；最多读取2MiB解压后响应。
每条路由最多30秒、工具总上限75秒，取消传播；路由及错误原因记录在原Tool结果中，不另建记录表。
本批新本机适配器真实读取Gmail帮助页成功，其他新路由/回退通过模拟测试，未新增付费模型调用。
此前已通过两种模式的 OpenCode Go + DeepSeek
Search、真实 MySQL/MinIO 本地联调。后续真实Fetch在DeepSeek首页成功，Gmail帮助页404、Python
文档超时；Tavily适配器搜索及两页提取成功。浏览器快速回复Fetch和刷新通过，但Agent来源抽屉
仍使用文件文案、未逐条展示网页URL/标题，展示验收未通过。
详见[工具主计划](docs/implementation/phase-7-tool-runtime-plan.md#联网工具本地实现与待验事项2026-10-26)。

### 已有平台能力

- FastAPI 健康检查和版本化 REST API；
- 部署级 API Key 认证，以及本地密码登录、浏览器会话管理、修改昵称/登录邮箱/密码和独立开关控制的邮件找回；
- 受信 API 调用方可以创建、查询、分页筛选和受限更新用户及会话；分页 cursor 与完整筛选条件绑定；
- 可以追加不可变会话消息，按数据库分配的序号分页读取，并验证 Message、Run 与 Session 归属；
- Run 和 Task 支持独立签名 cursor 分页、归属与状态过滤；列表只返回有界预览，Run 兼容聚合详情对每类子资源最多返回 100 条并明确标记是否还有更多；
- Run/Task 取消和 Task 重试经过状态机保护，运行中取消及重试请求与 outbox 事实原子提交；
- Attempt 支持按 Run/Task、Provider、Model、状态和时间独立分页，物理请求 Retry 可按 Attempt 顺序查询；
- Artifact 支持元数据独立分页和受控流式内容读取，查询响应不暴露 MinIO 内部对象 URI；
- Model Tool Call、Task Evaluation 和 Outbox Event 提供双密钥内部分页、归属校验和脱敏详情；
- 基础用户身份创建与运行归属校验；
- 创建运行、任务和模型调用记录，并通过独立详情和分页接口读取执行历史；
- 保存任务依赖、工具调用、产物、审核结果和 outbox 事件的数据结构；
- Alembic MySQL 数据库迁移；
- MinIO 对象存储客户端和产物上传接口；
- Docker Compose 本地基础设施定义。
- OpenAI、DeepSeek、Anthropic 和 Gemini 的独立 Provider codec；
- 可配置的通用 OpenAI Chat Completions 兼容 Provider；
- 单一 `POST /api/v1/responses` 普通生成和 SSE 流式接口；在新建、无会话的 Run 上可显式选择
  [`run_lifecycle: "standalone"`](docs/implementation/phase-2-llm-core-capabilities.md#通用模型调用的-run-归属) 让平台管理一次生成，省略时兼容原编排；
- 平台管理员可在「模型目录 → 平台运行管理 → [历史预览](docs/implementation/phase-6-platform-operations.md#历史-run-只读修正预览)」只读核对历史待处理 Run。运行本批代码前需迁移到 `20261230_0058`，无须开放注册；
- 文件执行环境：`deployments/file-runtime` 提供 Office/Poppler Linux 镜像，以及本机 Unix Socket 执行器。API 不直接访问 Docker；PDF/DOCX/XLSX/PPTX 在独立无网络容器中提取正文、表格及位置。构建、配置与云端验收要求见[文件执行环境说明](docs/implementation/phase-7-tool-runtime-plan.md#预装文件执行环境)；
- 文件输入：浏览器可上传 UTF-8 文本、CSV/TSV、JSON，以及配置执行器后的 PDF 正文和 DOCX/XLSX/PPTX；原件与固定解析结果保存在 MinIO，同一会话后续快速回复和 Agent 节点可复用之前附件的文字/表格，每轮保存来源与内容快照。支持私有文件列表、下载与删除。两种模式均自动向模型提供当前回合允许读取的附件工具，由模型决定是否调用，无需选择“读取附件”；本地验证范围见[工具主计划](docs/implementation/phase-7-tool-runtime-plan.md#首批附件工具实现与运行2026-10-09)。OCR、跨版本解析缓存尚未实现；Python接入见下项，Shell不向模型开放。上传限制见[文件上传说明](docs/implementation/phase-2-llm-core-capabilities.md#正式文件上传2026-年-9-月-16-日)；
- 本地任务执行器：`deployments/task-runtime` 提供隔离执行环境；原生 Agent 已通过显式用户授权接入 Python、调用记录和 Artifact，Shell 不向模型开放。使用 `make task-runtime-build`、`make task-runtime-test` 构建和检查。目录、资源限制与运行方式见[任务执行器说明](docs/implementation/phase-7-tool-runtime-plan.md#本地执行器实现与运行2026-10-09)；
- 原生 Agent 扩展：MCP 只读 HTTP 桥接和当前任务动态 Python 已有最小实现，默认关闭，只完成固定响应/模拟执行器测试。连接与启用方法见[工具扩展最小实现](docs/implementation/phase-7-tool-runtime-plan.md#工具扩展最小实现与配置2026-10-26)。不等于真实 MCP 服务或新增动态容器验收；产品记忆已开始本地实现，两个 App 项目映射仍仅规划。
- `model_only_v1` Agent 工作流支持 Controller 规划、工作 Agent、Handoff、确定性验证、独立审核和最终汇总，并可返回或查询每个完整节点结果；
- `POST /api/v1/runs/{run_id}/agent-workflows` 支持同步 JSON 和实时 SSE；Workflow、完整 Result、Node 及持久化事件回放提供独立查询接口；
- 供应商注册发现、超时、重试、结构化输出、工具调用和费用估算；
- 每次物理 HTTP 重试及原始请求/响应的持久化证据。
- 当前用户长期 Memory 事实账本支持有来源的候选/有效事实、不可变版本、显式 User/Session/Run/Task 范围、激活/拒绝/替代/逻辑删除、持久化幂等和乐观并发控制；
- Memory Retrieval 使用有界的中英文词法候选、版本化整数评分、整条内容 token 预算和持久化检索证据，不返回跨 User、范围不匹配、非有效或已过期内容。
- L0 手动 Agent Working State、L1 Session State/Summary、L2 Handoff/Run Snapshot、L3 Project/Profile 和 L4 User Profile 已有实验性同步接口；这些接口不属于当前模型响应链，Memory Packet 不在阶段2创建或绑定 Model Attempt。

无附件时，默认 `model_only_v1` Agent 工作流只允许模型生成和确定性程序节点；存在当前回合可访问的附件时，服务端自动使用 `tool_enabled_v1`，可读取附件和工具目录。无依赖工作 Agent 同组最多两个并行。Implementer、Agent 命令/网络副作用、请求结束后的恢复、进程重启恢复以及 OpenTelemetry 尚未实现；显式工作流取消已经可用。GET `/events` 只回放查询时已经提交的事件，运行中的实时事件由创建接口的 SSE 响应提供。

当前 Memory 只作为规划与实验性准备代码保留，不继续扩展，也不接入 `/responses`。Context Preview 的稳定合同已移除 Memory/Knowledge 候选字段，只选择显式 instruction、安全 instruction 和 Session Message，并使用 Model Catalog 与不可变来源快照。Knowledge 属于后续独立知识库规划；现有 Knowledge 结构代码不是稳定能力。Conversation Context、Prompt/模型能力目录和 Evaluation/Guardrail 已通过阶段2行为与基础设施验收。默认不引入 Vector Store 或 Mem0。

## 后端结构

后端采用按职责分层的 MVC 风格结构。Router 是 HTTP Controller，不直接编写数据库事务；Service 承担业务规则；SQLAlchemy Model 和 Pydantic Schema 分开维护：

```text
apps/api/src/nexuspilot_api/
├── main.py                 # 应用创建与顶层资源生命周期
├── core/                   # 配置、认证、FastAPI 依赖注入
├── features/
│   ├── identity/           # 登录身份、密码校验、会话、认证审计
│   └── memory/             # Memory 业务域，内部按 models/schemas/services/routers 分层
├── commands/               # 可信终端账户预置等运维入口
├── routers/                # 其他业务资源的 HTTP Controller
├── services/               # 按业务资源拆分的事务与业务逻辑
├── models/                 # SQLAlchemy 持久化模型
├── schemas/                # Pydantic HTTP 请求和响应结构
└── infrastructure/         # 数据库、MinIO、Provider 注册等外部适配
```

`packages/models` 是独立的模型供应商适配包，不依赖 FastAPI 和平台数据库。新增接口时应在对应资源 Router 和 Service 中扩展，不再向单一聚合路由文件追加所有行为。

## 后端本地启动

生产部署说明见 [deployments/production/README.md](deployments/production/README.md)：包含独立生产Compose、私有配置、HTTPS、非root镜像和单独迁移步骤。2026年11月1日已将服务器API/独立Worker更新至 `15dbeae`、数据库升级至 `20261031_0050`，并启用私有Python执行器；范围及限定验收见[服务器部署记录](docs/implementation/server-deployment-20261101.md)。Python仅授权给当时可登录的原生账号，新账号须显式加入；自助注册未开启。入口沿用自签证书，同机备份尚未做异地和恢复演练。后续本地提交不会自动更新服务器；开发Compose不直接用于公网。

2026 年 9 月 17 日授权变更：FastAPI 业务接口现在独立校验当前用户和资源归属；启用登录时，仅部署 `X-API-Key` 不再足以读取会话或调用模型。关闭登录仍固定为本地 `nexuspilot-web`，不能通过请求指定其他 owner。用户创建／更新、兼容 Attempt 记录写入及 System Prompt 管理／渲染等管理接口需要部署 Key 与内部 Key，且不接受浏览器 Cookie/Bearer；原有受信脚本需按[Phase 5 兼容说明](docs/implementation/phase-5-platform-identity-credentials.md#本次实现与调用方兼容说明)调整。没有新增数据库迁移；旧分页 cursor 可能失效，重新读取第一页即可。

后端必须使用项目虚拟环境：

```bash
cp apps/api/.env.example apps/api/.env
cp apps/web/.env.example apps/web/.env.local
make api-install
docker compose --env-file apps/api/.env -f deployments/compose/docker-compose.yml up -d mysql minio
make api-migrate
make api-run
```

`make api-install` 同时安装 Token 分词依赖并预缓存 `cl100k_base` 公开词表到
`apps/api/.venv/tiktoken-cache`。已有虚拟环境可单独运行 `make api-tokenizer` 准备词表。
首次准备需要访问静态词表，不调用模型；API Docker 镜像在构建期预缓存。服务运行时优先尊重已有
`TIKTOKEN_CACHE_DIR` / `DATA_GYM_CACHE_DIR`。如使用自定义目录，在启动 API、Worker 前向该目录预缓存。
缺失或损坏时模型请求不会同步下载词表，标准接口返回 `503 tokenizer_unavailable`。
输入 Token 为跨供应商估算，实际计费以 Provider usage 为准。

新版 Web 的轮次保存重试需要迁移 `20260912_0021`（新增 `llm_conversation_turns`，不修改旧消息字段）。先完成迁移再启动新版前端；不要只更新前端而保留旧数据库。完整轮次重试语义见[Session 与 Message](docs/implementation/phase-1-foundation.md#session-与-message)。

文件上传及新对话正文保存均需启动MinIO；当前迁移链最新版本为 `20261226_0056`，包含正文对象引用、提交身份/执行所有权、项目文件、类型化记忆及版本/共享、用户指令、账号关联、App 接入策略、应用成员、模型池及运行路由等结构。备份并确认目标库后执行 `make api-migrate`，再重启 API 和 Worker；2026-11-01服务器已备份升级至0050，其他环境仍须独立核对。PDF/Office还需按[执行器启动说明](docs/implementation/phase-7-tool-runtime-plan.md#office-执行器启动与权限)构建、检查镜像并启动执行器；未配置时明确拒绝PDF/Office，不会自动安装依赖。

#### 历史对话正文迁移与恢复

API 新写入将完整正文保存为 MinIO 不可变对象，MySQL 保存归属、统计和校验引用。旧行引用为空时继续读取 SQL 原文，读取不会隐式迁移；对象读取失败会报错，不返回空白消息。API 返回格式不变。完整字段与验收范围见[阶段2](docs/implementation/phase-2-llm-core-capabilities.md#完整对话正文对象化)。备份必须同时包含数据库和对象，不能只恢复其中之一。

以下命令从 `apps/api` 执行，使用该目录 `.env` 指向的数据库与 MinIO；先确认环境并备份。默认只检查，不写入：

```bash
.venv/bin/python -m nexuspilot_api.services.conversation_body_maintenance backfill --table llm_messages --limit 100
# 确认检查结果后才应用这一批：
.venv/bin/python -m nexuspilot_api.services.conversation_body_maintenance backfill --table llm_messages --limit 100 --apply
```

按输出 `last_id` 通过 `--after ID` 继续；对字段清单中每张表分别执行。游标按主键字典序，不是创建时间，完成后从无游标再检查一遍，避免漏掉并发产生的较小 ID。每批先上传并校验，再事务清空原文并保存引用；失败批次可重新检查和执行。

回退必须先停止 API、后台任务和其他写入者，然后使用 `restore --table TABLE --apply --writers-stopped` 分批校验对象并恢复旧列；所有表完成恢复后才能降级数据库及旧代码。该参数是操作者确认，不会代替你停止服务。对象丢失时先从备份恢复，不可直接删引用。新正文可能大于旧 TEXT 列容量，此时恢复会失败而非截断，须保留当前版本或另行审批旧模式容量变更，不能强行降级。新增迁移在仍有对象引用时拒绝降级。

写入记录核对使用 `reconcile --limit 100`，默认只报告；停止所有写入后才可加 `--apply --writers-stopped`。它只检查超过 24 小时的写入记录并删除 SQL 未引用的精确对象，不扫描删除其他业务前缀。成功但后来被替换的对象也会被视为未引用；如需保留历史版本，应先备份，不执行清理。本次没有自动清理定时任务。

本地启用 Office/PDF：先执行 `make file-runtime-build`、`make file-runtime-check`；然后在一个终端运行 `make file-runtime-run`，另一个终端用 `make api-run-with-files` 启动 API。两者共用 `/tmp/nexuspilot-file-runtime-<uid>/executor.sock`，可用相同的 `FILE_RUNTIME_SOCKET` 覆盖；不改写私有 `.env`。API 启动目标仍会先执行迁移，需先确认开发库和备份。已有检查通过的自定义镜像可用 `FILE_RUNTIME_IMAGE` 指定。前端从需身份认证的 `GET /api/v1/files/capabilities` 获取可用格式；仅填写 Socket 路径但未启动服务，不会被视为已启用。快速回复和 Agent 的文件工具均读取上传时保存的解析结果，续聊不重复解析；自动提供工具不能替代执行器部署。

默认 `NEXUSPILOT_AUTHENTICATION_ENABLED=false`，本地打开 Web 即进入工作台，资源归属固定为历史本地用户 `nexuspilot-web`（不存在时由后端创建，不创建密码或登录会话）。该模式仅供个人本机使用，只监听回环地址，不能暴露到公网或不可信局域网；所有访问者会共享本地数据。生产环境拒绝关闭登录。

需要登录时，在 `apps/api/.env` 设置 `NEXUSPILOT_AUTHENTICATION_ENABLED=true` 并重启 API，再通过可信终端预置首个可登录账户。密码只从终端交互读取，不接受命令行参数：

```bash
apps/api/.venv/bin/python -m nexuspilot_api.commands.provision_local_user \
  --user-id operator \
  --display-name "Operator" \
  --email operator@example.com
```

已有预置账号不用重新注册。登录后进入「个人设置 → 账户」改昵称和登录邮箱。
修改邮箱要输入当前密码并填写两次新邮箱，不发送验证码；新邮箱立即用于登录及找回密码，
务必先确认自己可以收信。原账号编号、数据和权限不变，其他 Nexus 浏览器会话退出。

**只启用找回密码，不开放注册**：参考 [API 配置示例](apps/api/.env.example)，在服务端私有配置中
保留 `NEXUSPILOT_REGISTRATION_ENABLED=false`，确认已启用登录，准备独立
`NEXUSPILOT_REGISTRATION_VERIFICATION_KEY`（Fernet 密钥）及一套 SMTP 配置。
使用 [Resend SMTP](https://resend.com/docs/send-with-smtp) 时先验证发件域名，然后配置
`NEXUSPILOT_REGISTRATION_SMTP_` 前缀下的 `HOST=smtp.resend.com`、`PORT=587`、
`STARTTLS=true`、`USERNAME=resend`、`SENDER`（已验证域名下的发件地址）和 `PASSWORD`
（仅发件权限的 Resend 密钥）。注册和找回共用这套发信配置，但不共用验证码或开关。
准备好后再设 `NEXUSPILOT_PASSWORD_RESET_ENABLED=true` 并重启 API。登录只用邮箱和密码。
本机模拟 SMTP 使用 `127.0.0.1` 及测试端口，清空用户名和密码，仅回环地址允许关闭 STARTTLS。
详见 [Phase 5 账户与找回说明](docs/implementation/phase-5-platform-identity-credentials.md)。

后端只读取 `apps/api/.env`；前端只读取 `apps/web/.env.local`。前端文件中的
`NEXUSPILOT_API_KEY` 必须与后端同名配置一致，但 Provider 密钥、数据库和对象存储配置
不得复制到前端文件。根目录不再使用共享 `.env`。

如果宿主机 MySQL 已占用 `3306`，可以把项目 MySQL 隔离到其他端口：

```bash
NEXUSPILOT_MYSQL_HOST_PORT=3307 \
  docker compose --env-file apps/api/.env -f deployments/compose/docker-compose.yml up -d mysql minio
```

此时本地虚拟环境使用：

```text
NEXUSPILOT_DATABASE_URL=mysql+aiomysql://nexuspilot:nexuspilot@localhost:3307/nexuspilot
```

Compose 中的 API 会自动使用容器内部的 `mysql:3306` 和 `minio:9000`，不会读取宿主机地址。

API 文档位于 `http://127.0.0.1:8000/docs`。`/health` 及启用登录后的 `/api/v1/auth/*` 登录会话接口不要求调用方预先持有部署级密钥；关闭登录时只有 `/auth/me` 提供本地 owner，且必须携带部署级密钥，其余登录/账号管理接口拒绝访问。其他迁移期接口仍需携带：

```text
X-API-Key: apps/api/.env 中的 NEXUSPILOT_API_KEY
```

`/api/v1/internal/*` 审计接口还必须同时携带：

```text
X-Internal-API-Key: apps/api/.env 中独立配置的 NEXUSPILOT_INTERNAL_API_KEY
```

公共和内部密钥必须不同，否则应用配置校验失败。

### OpenCode Provider

OpenCode 使用独立 Provider ID `opencode`，本地登记模型 `deepseek-v4.1-flash`。
当前Key属于Go，Base URL为 `https://opencode.ai/inference/go/openai/v1`，实际调用 `/chat/completions`；
不把完整 `/chat/completions` 路径作为Base URL，也不复用官方DeepSeek的Key。
Key只保存于 `apps/api/.env` 的 `NEXUSPILOT_OPENCODE_API_KEY`，允许模型由
`NEXUSPILOT_OPENCODE_MODELS=deepseek-v4.1-flash` 指定。

```bash
PYTHONPATH=apps/api/src:packages/models/src apps/api/.venv/bin/python \
 -m nexuspilot_api.commands.register_opencode
```

该命令只增加本机数据库地址、模型登记和能力快照，不保存Key、不调用模型、不改其他Provider；
现有provider列为VARCHAR，无需新增结构迁移。重启API后加载新Provider。
模型ID/Go端点见[OpenCode Go官方目录](https://opencode.ai/v2/docs/console/go/)，
上下文窗口1,000,000及工具能力取自[公开模型元数据](https://models.dev/api.json)的对应条目。
tokenizer沿用平台cl100k_base估算，不声称是供应商精确分词器。

本次复用通用Chat JSON/SSE、工具结果与用量解析，保留reasoning_content的工具续接；
不宣称原生JSON Schema或显式思考等级控制已验证，当前思考配置使用供应商默认。
Responses路径尚未接入；本地PA联调角色已按用户要求切换为opencode/deepseek-v4.1-flash。
请求携带真实User-Agent NexusPilot/0.1及稳定workflow会话ID；不冒充其他客户端。
2026-10-23：后端Provider/续接/端点测试74项、前端相关测试12项和TypeScript检查通过；
本地目录服务确认selectable=true；后续Go入口的真实PA普通回答和任务/笔记/日历工具调用已通过，
见[App联调记录](docs/implementation/personal-assistant-app-integration.md)。未执行浏览器页面交互验收。

### 标准 AI 与应用接入

标准客户端使用 Nexus 的 `/v1` 作为 Base URL，发送个人 Key 或正式 App 接入 Key（Bearer），
从 `GET /v1/models` 查看可用入口，经 `POST /v1/chat/completions` 提交文本。
推荐 `{"model":"auto","messages":[{"role":"user","content":"你好"}]}`。`auto`、`default`、省略模型或旧名
`nexus-chat` 均交给平台选择；标准响应保留请求别名。`nexus-memory` 仅返回非流式记忆建议，不保存为长期记忆。
生产 Nginx 已为标准客户端单独配置 [HTTPS 标准入口](deployments/production/README.md#标准-ai-公网入口)。
设置独立 API 域名后，Base URL 使用 `https://<API 域名>:8443/v1`（端口以实际部署为准）。
该站点仅提供上述两条 HTTPS 路径，不提供工作台、登录和管理接口；正式证书使用客户端默认信任库。
工作台旧地址加 `/v1` 保持兼容。签发和更新见[独立域名与自动续签](deployments/production/README.md#独立-api-域名与自动续签)。
新 App 登记可不填供应商；旧的显式模型限制保留，不能借别名绕过。工作台快速回复和通用 Agent
也支持默认目标；具体用法见[统一默认模型](docs/implementation/phase-2-llm-core-capabilities.md#统一默认模型与无进展超时)。

未启用默认池时，在 API 和 Worker 共用的服务端配置中，可设置 `NEXUSPILOT_DEFAULT_MODEL=provider/model`（替换成已登记的实际值）。
未指定时按启用模型的 `sort_order`、供应商名、模型标识升序确定唯一目标。该目标不可用时明确失败，
不会静默切换供应商。`NEXUSPILOT_MODEL_IDLE_TIMEOUT_SECONDS` 默认 90 秒，只限制无有效进展的等待；
已有更短期限继续生效。更改配置后重启 API 和 Worker，已接收的后台请求不会改选模型。
更新时先保证数据库已迁移、Worker 能读取新请求，再让 API 接收默认入口任务。
见[标准接口与限制](docs/implementation/phase-2-llm-core-capabilities.md#标准-ai-接口)。

迁移至 `20261226_0055` 后，平台管理员可经 `/api/v1/internal/model-pools`
[配置模型池和查看成员健康状态](docs/implementation/phase-2-llm-core-capabilities.md#模型池管理)。
初始无池，只有启用池不会分配请求。健康状态来自历史调用，不主动访问供应商。
迁移至 `20261226_0056` 后，可在 API 和 Worker 同时设置 `NEXUSPILOT_DEFAULT_MODEL_POOL`
及 `NEXUSPILOT_MODEL_POOL_ALLOWED_PROVIDERS` 启用[按优先级路由及有限故障转移](docs/implementation/phase-2-llm-core-capabilities.md#自动路由与故障转移)。
未指定池时仍用单一默认模型；指定池但没有合格成员时明确失败。显式选择不改选。

App 服务端可按[内部签发与限额](docs/implementation/phase-5-platform-identity-credentials.md#受控管理操作)
取得正式 App Key，不向客户端或 Nexus 传递本应用的二级 Key。只有需要按用户运行 Agent、回放、
取消或业务回调时才使用[深度 App 入口](docs/implementation/phase-3-agent-workflow-plan.md#深度生态接入)。
新接入须先完成数据库迁移；当前仅离线测试，未切换既有应用。

在迁移至 `20261223_0054` 并启用登录后，平台管理员按[首次授权说明](docs/implementation/phase-5-platform-identity-credentials.md#首位负责人和角色管理)
为已登记的应用指定 Nexus 负责人。进入「应用 → 管理应用」或 `/settings/keys?view=apps`，
负责人可以管理成员，签发、轮换和撤销本应用密钥。旧密钥不会因签发替换项而失效，确认服务端切换后再撤销。
开发者仅管理本人签发的标准 AI 开发密钥；查看者只读。默认无成员，账号关联、项目身份和个人 Key 不授予应用权限。
旧配置 `NEXUSPILOT_APPLICATION_KEY_VIEWERS` 仅作为没有成员记录时的只读授权。

### 个人 API Key（程序调用）

确认数据库地址并备份，执行 `make api-migrate` 到当前版本（个人 Key 自 0026 起支持），
在 `apps/api/.env` 启用 `NEXUSPILOT_AUTHENTICATION_ENABLED=true` 并重启 API。
使用预置账号登录；本批不新增前端设置页。登录用户携带 Cookie、允许的 Origin 和会话 CSRF 请求头调用：

```text
POST /api/v1/me/api-keys
{"name":"my-script","scopes":["read","execute"],"expires_at":"2030-01-01T00:00:00Z"}
GET /api/v1/me/api-keys?offset=0&limit=50
DELETE /api/v1/me/api-keys/{api_key_id}
```

expires_at 可省略，提供时必须是未来的带时区时间。创建响应 `key` 只返回一次原文；
响应丢失只能从列表找到 ID 后撤销重建。程序使用 `Authorization: Bearer np_...`，
不带 Cookie，不需要额外部署 X-API-Key；内部管理接口不接受个人 Key。
read 允许业务查询，execute 允许业务写入、上传、模型运行及取消，通常同时申请两者。
scope 不扩大资源归属，个人 Key 不能管理 Key 或密码。普通回复和 Agent 复用已有请求字段与平台 Provider，
不复制供应商凭据给用户。用户 ID 必须与 Key owner 一致。
到期、撤销、停用后拒绝新请求；已接受任务不自动取消，沿用显式取消。
App 继续使用独立 /api/v1/app/* 身份，不能混用个人 Key；默认免登录模式不启用个人 Key。
本批没有升级开发数据库或部署服务器，先完成上述迁移才能使用新增接口。

浏览器认证配置仅位于 `apps/api/.env`，Web 根据 `/auth/me` 返回的访问方式显示界面，不维护第二个开关。开发环境允许显式列出的 HTTP Origin；生产环境必须启用 `NEXUSPILOT_AUTHENTICATION_ENABLED=true`、`NEXUSPILOT_AUTHENTICATION_COOKIE_SECURE=true`，并将 `NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS` 配置为实际 HTTPS 站点。数据库只保存 Argon2id 密码校验值、会话令牌摘要和审计指纹，不保存密码、Cookie 原文或跨站请求伪造防护令牌原文。启用登录后不会自动转移本地旧对话，认证失败不会降级为免登录；本地 owner 停用或已绑定密码账号时明确拒绝免登录访问。

分页 cursor 使用服务端 HMAC 签名。生产环境应另外配置 `NEXUSPILOT_CURSOR_SIGNING_KEY`；未配置时暂时回退使用 API Key，便于本地启动。

### 个人项目与文件副本（本地开发，2026-10-24）

新增迁移`20261024_0029`，依赖此前0027/0028。启用前核对本地数据库地址、备份并按现有
`make api-migrate`流程升级。2026-10-24本地`localhost:3306/nexuspilot`已备份并从0026升级
至0029；服务器未修改。其他环境API加载新代码前仍需核对迁移。默认执行方式保持inline。

Web入口`/projects`（对话侧栏“项目与文件”另开标签页，避免离开当前运行中的对话）。支持
创建/重命名项目、项目内会话、选择已上传文件或运行产物、另存固定副本及下载；新上传复用
原`/files`解析流程。保存后与原件独立，同名返回冲突，不自动覆盖。项目会话可显式上传附件，
不会自动读取全部项目文件；目前未提供已保存项目文件一键附加、编辑、版本替换或目录同步。

- `/api/v1/projects`的创建/重命名已开放给当前主体，旧无浏览器身份的内部凭据调用保持兼容；
  Memory策略和任意Workspace locator绑定仍是内部接口，BFF不开放。
- `GET/POST /api/v1/projects/{project_id}/files`列出/保存副本；POST只接受`file_id`或`artifact_id`
  之一、`filename`和`idempotency_key`。同键同输入复用，同键不同输入或同名不同请求返回409。
- `GET /api/v1/projects/{project_id}/files/{project_file_id}/content`下载固定副本；MySQL只存元信息
  和引用，正文由现有MinIO客户端保存。单文件20MiB、单项目500条/500MiB，预留记录也占额度。
- `POST /api/v1/projects/{project_id}/files/{project_file_id}/materialize`显式生成只读本地副本。
  先在受信位置创建私有目录，并在`apps/api/.env`设置绝对路径`NEXUSPILOT_PROJECT_WORKSPACE_ROOT`，
  重启API后生效；路径各级不得是符号链接。未配置返回503，不影响MinIO下载。
  目录布局为`<root>/<project_id>/<project_file_id>`，身份来自数据库而非显示名；不返回绝对路径。
  本地已有内容不同时返回409，不覆盖；此副本不是可编辑的同步项目目录。
- `GET/POST /api/v1/projects/{project_id}/sessions`列出/创建项目会话；创建接受标题与幂等键，
  用户身份由服务端决定。列表每页100条，`offset`继续读取。

MinIO保存中断保留`reserved`记录和对象定位，同一保存请求可重试。没有自动删除原件、项目
副本、产物或工作目录；物化过程中只清除本次未发布的临时文件。项目记忆保持关闭。
详细范围和验证见[项目规划](docs/architecture/platform-roadmap.md#个人项目最小实现2026-10-24)。

本次真实本地验证使用MySQL/MinIO及独立认证API8002、前端3100，两个合成账号检查浏览器
项目创建、上传文件/产物另存、下载、本地副本、刷新及跨用户拒绝。记录见
[真实验证结果](output/security/project-workspace-real-20261024.json)。验证发现并修复了
当前用户产物列表无父Run时被误拒绝，以及本地副本POST缺少JSON体被BFF拒绝的问题。
本地受控目录已配置在忽略的`apps/api/.env`中，指向`deployments/data/project-workspaces`的
绝对路径，目录权限0700、发布副本0400。验证实例结束后停止；两个测试账号禁用且会话撤销，
测试文件和备份保留。日常免登录配置未更改，没有调用模型或启用自动删除。

## 统一 Responses 接口

Provider 地址与凭据使用不同配置边界：Base URL 从数据库表
`llm_provider_endpoints` 读取，API Key 只从 `apps/api/.env` 读取。内置 Provider 只有在数据库
存在启用地址且环境文件存在相应密钥时才注册；`openai_compatible` 保持允许无密钥的本地服务。
迁移 `20260831_0019` 会创建并启用以下 DeepSeek 记录：

```text
provider=deepseek
base_url=https://api.deepseek.com
enabled=true
```

Base URL 必须使用 `http` 或 `https`，必须包含主机，不能包含用户名、密码、查询参数或片段；
允许路径和显式端口，例如 `https://gateway.example.com:8443/deepseek/v1`。同一 Provider
可以保留多个停用地址，但最多只能有一个启用地址。Registry 只在进程启动时读取这些记录，
修改后需要重启 API。地址、密钥和内部配置都不会由 Provider 发现接口返回。

### Strata（Chat Completions）

新增 Provider 标识 `strata`，复用 Chat Completions 编码，快速回复和 Agent 都通过 SSE
接收，Agent 收齐后仍执行节点 JSON 校验。数据库地址为 `https://mithfusion.site/v1`，
适配器追加 `/chat/completions`，不要重复追加 `/v1`。只有数据库启用地址与本地密钥同时
存在才注册。密钥只填写 `apps/api/.env` 的 `NEXUSPILOT_STRATA_API_KEY`；
`NEXUSPILOT_STRATA_MODELS=tiel-coder-35b-a3b-ud-q4_k_xl` 指定模型白名单。

先检查目标库的 `llm_provider_endpoints`；没有启用 Strata 地址时可插入
`provider_endpoint_id=UUID()`、`provider=strata`、`base_url=https://mithfusion.site/v1`、
`enabled=1`。不要覆盖其他已配置地址。模型身份和能力仍分别使用现有
`/api/v1/internal/models` 与 `/api/v1/internal/model-catalog-versions` 管理接口登记；
新增枚举不改变已有 VARCHAR 表结构，不包含自动修改生产库的迁移。

2026-10-17 `/v1/models` 返回该模型及 `meta.n_ctx=163840`。目前只确认文本、流式和
JSON-object 请求；Agent 使用 `prompted_json`，不宣称原生 JSON Schema、工具、视觉或
思考等级控制已通过验收。空思考映射表示保留服务默认行为，不发送开关或 effort，
前端不显示无效调节项；显式设置未经支持的思考参数会被拒绝。空 SSE 或缺少结束标记
不能作为成功响应。

本次仅在隔离的本地验证 MySQL 中登记模型。验证入口
`deployments/verification/check_live_strata_plan_repair.py` 的模块说明列出依赖和执行方式；
`seed` 只针对验证库，不是部署命令。快速回复通过；修复后的 Strata Agent 受控样本已完成
一次真实计划修正并保存最终回答，运行中刷新后自动跟进及完成后刷新恢复通过。
最终汇总获得平台保存的修正统计，本次回答未虚构修正过程；这不保证所有模型回答的事实准确性。
真实耗时、用量和失败限制见阶段3的 2026-10-17 验证记录。没有登记价格，不能把数据库
费用 0 解释为调用免费。

JSON-object 模式没有有效 system 指令时，共享 Chat 编码会补充明确 JSON 格式说明；
已有 system 指令保持不变，普通文本请求不添加说明，返回内容仍严格解析。
后续同请求体对照及 Strata 小型 JSON 的增量/收集式调用已通过；完整流程的新增验证和未通过项见阶段3，
样例、耗时和 Token 记录见[阶段2单变量验证](docs/implementation/phase-2-llm-core-capabilities.md#json-请求单变量对照与共享修复2026-10-17-后续授权)。

可以通过以下接口查看当前实际可用 Provider：

```http
GET /api/v1/providers
```

普通生成请求：

```json
{
  "run_id": "已创建的 run_id",
  "provider": "deepseek",
  "model": "供应商实际模型名称",
  "input": "解释事务隔离级别",
  "instructions": "回答应简洁且准确",
  "max_output_tokens": 1000,
  "idempotency_key": "业务侧唯一请求编号"
}
```

DeepSeek 当前通过专用 Chat Completions 适配器调用，不调用 DeepSeek 提供的 Responses 端点。示例模型 allowlist 为 `deepseek-v4-flash,deepseek-v4-pro`；思考控制使用平台统一字段，由适配器转换为 DeepSeek 顶层 `thinking` 和 `reasoning_effort`：

```json
{
  "run_id": "已创建的 run_id",
  "provider": "deepseek",
  "model": "deepseek-v4-flash",
  "input": "分析这段代码的失败边界",
  "reasoning": {
    "enabled": true,
    "effort": "high"
  },
  "idempotency_key": "业务侧唯一请求编号"
}
```

`deepseek-v4-pro` 的 `low` 会在网络请求前被拒绝；思考启用时传入 `temperature` 也会被拒绝。DeepSeek 流式响应必须有实际 `finish_reason` 和 `[DONE]`，错误、拒绝、空答案或中途断连不记为正常完成。关闭思考的工具续接不要求推理状态；开启思考仍保留每轮私有状态。`strict` 工具和结构化 JSON Schema 目前没有经过模型能力目录确认，因此不会被静默降级或发送到普通 DeepSeek 端点。接口复查、JSON 修正职责和真实测试限制见[阶段2模型接口复查](docs/implementation/phase-2-llm-core-capabilities.md#模型接口复查与失败语义2026-10-17)。

同一个接口设置 `"stream": true` 后返回 SSE。公开事件固定为：

```text
response.started
response.text.delta
response.tool_call.delta
reasoning.started
reasoning.raw.delta
reasoning.summary.delta
reasoning.completed
reasoning.interrupted
response.usage
response.completed
response.failed
```

Reasoning 公开内容分为原始推理、Provider 摘要和无文本状态三种语义。逐模型能力来自 `GET /api/v1/providers`；请求可以用 `reasoning_display_policy` 选择 `hidden`、`summary-only` 或 `provider-visible`，但不能超过服务端登记能力。DeepSeek 工具续接原文和 OpenAI `encrypted_content` 使用独立后端加密状态保存，普通响应、消息正文、SSE 和 Provider 原始审计对象均不返回这些字段。生产环境必须配置至少 32 字符的 `NEXUSPILOT_PROVIDER_CONTINUATION_ENCRYPTION_KEY`。

除四家内置适配器外，OpenAI Chat Completions 风格的本地或第三方服务需要先由受控数据库
迁移或管理员操作写入地址，例如：

```sql
INSERT INTO llm_provider_endpoints (
  provider_endpoint_id, provider, base_url, enabled, created_at, updated_at
) VALUES (
  UUID(), 'openai_compatible', 'http://localhost:11434/v1', TRUE, NOW(), NOW()
);
```

其密钥和模型 allowlist 仍在 `apps/api/.env`：

```text
NEXUSPILOT_OPENAI_COMPATIBLE_API_KEY=
NEXUSPILOT_OPENAI_COMPATIBLE_MODELS=example-model
```

请求时使用 `"provider": "openai_compatible"`。模型 allowlist 留空表示允许该 Provider 下任意非空模型名；生产环境建议显式配置。当前没有公开的 Provider 地址写接口，避免把基础设施地址或敏感配置暴露给普通调用方。

## 实验性 Memory 管理接口

以下资源只用于受信开发调用和 Memory 设计验证，不会被 `/responses` 或前端第一版自动使用，也不代表 Memory 已成为正式运行能力。现有 Context Preview 的实验性候选分支不得作为正式消费者。Session、Collaboration、Project 和 Profile 使用 `features/memory` 中的独立实验性接口与持久化结构：

```text
POST   /api/v1/memories
GET    /api/v1/memories
GET    /api/v1/memories/{memory_id}
GET    /api/v1/memories/{memory_id}/versions
PATCH  /api/v1/memories/{memory_id}
DELETE /api/v1/memories/{memory_id}
POST   /api/v1/memory-retrievals
GET    /api/v1/memory-retrievals/{memory_retrieval_id}
```

正文限制为 1～4000 个字符，每个版本必须有 1～20 个来源。模型提出的内容只能从 `candidate` 开始，不能直接成为有效事实。带时区的过期时间会先归一化为 UTC；Session、Run、Task 范围外键禁止通过删除父资源静默放宽。删除会立即使 Memory 不可检索，并擦除所有版本的内联正文和词法检索词；独立的 Message、Artifact 等原始来源不会被级联删除。当前公共 API Key 代表受信服务调用方，不代表已经完成最终用户身份认证授权。

运行测试和静态检查：

```bash
make api-test
make api-lint
```

真实基础设施测试默认跳过，显式配置后执行：

```bash
NEXUSPILOT_TEST_MYSQL_URL=mysql+aiomysql://nexuspilot:nexuspilot@127.0.0.1:3307/nexuspilot \
NEXUSPILOT_RUN_MINIO_TEST=1 \
apps/api/.venv/bin/pytest -q apps/api/tests/test_real_infrastructure.py
```

开发顺序、当前进度与验收要求统一见[开发总计划](docs/architecture/platform-roadmap.md)。计划按可交付能力组织，原 Phase 编号保留作技术与历史索引，不要求按编号逐个完成。工具发现、连续调用、执行、代码组合、自主创建和相关界面统一由工具主计划安排。

- 阶段1数据与控制平面：[`phase-1-foundation.md`](docs/implementation/phase-1-foundation.md)
- 阶段2 LLM 核心能力：[`phase-2-llm-core-capabilities.md`](docs/implementation/phase-2-llm-core-capabilities.md)
- 阶段3 Agent 工作流：[`phase-3-agent-workflow-plan.md`](docs/implementation/phase-3-agent-workflow-plan.md)
- 阶段4 Web 前端规划：[`phase-4-web-ui-plan.md`](docs/frontend/phase-4-web-ui-plan.md)
- 阶段5身份与凭据规划：[`phase-5-platform-identity-credentials.md`](docs/implementation/phase-5-platform-identity-credentials.md)
- Agent 工具完整主计划（保留 Phase 7 编号）：[`phase-7-tool-runtime-plan.md`](docs/implementation/phase-7-tool-runtime-plan.md)
- 阶段10 RabbitMQ 规划（按需触发，尚未实施）：[`phase-10-rabbitmq-task-execution-plan.md`](docs/implementation/phase-10-rabbitmq-task-execution-plan.md)

## Web 前端本地启动

阶段4第一版前端位于 `apps/web`，采用 Next.js 服务端转发层连接 FastAPI。浏览器不直接持有平台 API Key：

```bash
cd apps/web
npm install
cd ../..
make web-run
```

打开 `http://localhost:3000`，使用已预置账户登录。登录成功后界面以三栏黑白主题为基线，包含会话侧栏、对话工作区、SSE 流式响应和运行证据检查器。Next.js 服务端转发层从 Cookie 解析当前用户并覆盖业务请求中的资源归属；FastAPI 业务 Router 全面改为主体依赖及个人 API Key、用户 Provider 凭据仍属于阶段5后续工作。具体行为边界见 [`phase-4-web-ui-plan.md`](docs/frontend/phase-4-web-ui-plan.md)。
