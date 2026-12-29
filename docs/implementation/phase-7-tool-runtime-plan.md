# 阶段7：Agent 工具发现、执行与自主扩展主计划

## 工具发布范围与能力选择

2026-12-29：首批[平台诊断](phase-6-platform-operations.md)只读工具名称、编号、状态与计数；不触发发现、加载或执行。
下一批能力组合复用现有注册及授权，独立意图识别和信息提取仍待实现。高德、MCP 管理页、动态 Python 容器
与连续文件代次分别有下文限定验收，不代表跨任务版本库已上线。

**2026-12-23，P0 已实现目录筛选及按次选择。** Nexus 维护可分发的 AI 能力；调用者选择
这次需要的能力，模型依据任务和证据决定是否调用，Nexus 在执行前核验权限。能接入 Agent
不代表必须加载工具，应用名称也不是一组默认能力。三个产品复用同一套目录、执行和审计机制。

### 工具注册

复用 `RegisteredTool`、`ToolCatalog` 及现有执行器。注册项增加 `capability_id`（能力标识）、
`visibility`（发布范围）与 `interfaces`（适用入口）；沿用名称、版本、归属应用、
参数/结果类型、风险级别、执行类型与限制。它们是后端代码中的登记信息，不是调用方可写的数据库字段。
**发布范围与风险、资源权限分别检查。**

| 发布范围 | 哪些调用者可选 | 典型用途及限制 |
| --- | --- | --- |
| `public_ai` 通用 AI | 通过认证且具备对应执行资格的个人、应用和工作台；平台发布一次，不逐应用改配置 | 首个能力 `memory.generate` → `generate_memory`，只处理授权输入。意图识别、信息提取等后续单独注册，不提前声明可用 |
| `native_only` 工作台私有 | 仅经授权的 Nexus 产品入口及其用户/任务；以标准接口使用同一人的 Key 也不能继承 | 工作台个人/项目记忆读写、项目文件、私有工作笔记。未指定对外发布范围的新工作台工具不得对外发布 |
| `application_private` 应用私有 | 仅匹配归属应用、连接与业务授权的深度调用 | 保留既有应用静态只读工具。应用正文协议中的业务动作由应用解释执行，不自动注册为 Nexus 工具，不在别的应用目录出现 |
| `restricted` 另行批准 | 仅允许的入口和主体，另验连接、用户、任务、资源、费用等授权 | Python、MCP、联网等；保留当前可用入口，不因改分类对外开放。旧托管记忆另按应用、映射及专门授权检查 |

`public_ai` 不是匿名接口，也不是默认给每个请求加载所有工具。工具定义、别名和版本由受控目录发布，
不得由请求、提示词或模型自行登记；调用方业务定义不得覆盖平台工具。应用提供的同名业务动作、
旧远程工具与 Nexus 原生工具按执行来源区分，遇到歧义拒绝执行，不猜测目的地址。

### 请求如何选择能力

1. **先确定入口和调用主体。** 工作台、标准 AI、深度 App 三种执行上下文分开解析。
   标准 App 请求可以没有用户映射，但绝不能走“没有 App 上下文就是工作台”的分支。
   授权由[阶段 5](phase-5-platform-identity-credentials.md#三类凭据的责任边界)解析，模型无权传入。
2. **计算可选目录。** 先按有效版本、发布范围、调用入口、凭据资格、应用归属和资源授权过滤，
   再做搜索、描述、加载和模型说明。目录工具本身也受同一限制，不泄露未授权名称、参数或数量。
   对通用生成，凭据可用且策略允许即可选择；不再为每个 App 重复增改工具名称或回调地址。
3. **表达本次选择。** [标准入口](phase-2-llm-core-capabilities.md#标准-ai-接口)由受控模型/能力别名
   选择，普通聊天默认不带工具。深度入口复用 `capabilities`，使用稳定能力名，不增加一套必填
   `tools` 字段。显式 `[]` 表示不使用可选工具；新接入默认最小集合，旧配置省略字段时维持原有
   已批准集合，平台新发布能力不会自动加入旧请求。显式越权或未知能力拒绝，不静默换工具。
4. **固定与复核。** 本次允许工具 = 可选目录 ∩ 本次选择 ∩ 角色/模式限制。主 Agent 关闭原生工具
   时结果为空，仍可按约定进行正文回调。启动时固定名称、版本、来源和授权范围；执行、读取旧结果、
   恢复时再与当前授权取交集。扩权不追授，撤权不得凭已加载定义、历史或猜名绕过。已成功的调用
   不重复执行。只读查看事件不触发模型、工具调用或业务回调。

| 深度调用示例 | 主 Agent 得到什么 | 结果归谁处理 |
| --- | --- | --- |
| `capabilities: []`，`caller_processed`，关闭原生工具 | 仅业务协议，无原生工具 | App 收到完整模型正文，自行校验并执行；同一个 Agent 根据回执继续 |
| `capabilities: ["memory.generate"]`，允许原生工具 | 仅生成建议，不能访问工作台文件、项目或记忆库 | App 取建议并自行决定保存；无回调也可用 |
| 旧 `app.read` 组合 `memory.generate` | 本应用已登记的只读操作、受限发现工具及生成建议 | 读取结果进入原对话；业务操作与生成建议分别记账 |

### P0 已实现的连接点

- `services/application_tools.py`：`AppCapability` 只约束名称格式，`application_grants` 按目录与策略
  解析授权。通用能力由 `public_capabilities` 统一发布，`STATIC_APP_TOOLS` 只服务旧兼容流程；
  不再通过是否配置操作、处理路径或能力列表判断 App 接入 Key 的合法性。
- `features/identity/routers/application_runs.py`：请求选择与授权上限分离。保留旧工具版本快照、
  已有 `memory.hosted` 及旧管理权限兼容；不要仅依赖配置中是否出现 `capabilities` 区分新旧主体。
  新凭据默认无托管资格。显式只生成不能经管理接口绕回托管存储。
- `features/memory/services/generation.py`：保留原文依据和敏感性检查，把建议生成资格与
  `MemoryRunPermission.allowed` 对长期读写的控制拆开。纯生成只使用本次输入；原生用户仍可使用
  授权会话的已选原话。个人 Key 或 App Key 能生成不表示能取得工作台原文、项目身份或保存权限。
- `agent_file_tool_service.py`、`task_note_tools.py` 及运行恢复：统一使用服务端解析的受限目录；
  当前无映射即走工作台的判断不能用于标准请求。验收用两个无专属工具的合成应用，覆盖同一通用能力
  独立选用、空目录、跨应用和猜名拒绝、关停后恢复拒绝、无隐式长期写入及工作台权限保持。

## P0：可组合工具与独立记忆生成（2026-12-23）

**以下说明现行生成行为及旧配置兼容方式。新应用只使用公共能力时无需静态注册。**

复用 RegisteredTool、ToolCatalog、search_tools/describe_tools 和现有循环。新工具默认只属于
Nexus 工作台，只有显式发布的能力可以供 App 选择。App 从空目录装配，按平台发布范围、应用策略、
请求缩小的范围和身份固定到 run_application_context.allowed_tool_versions，发现、提供给模型、
执行和恢复均检查。旧 operations 只允许该 App 已登记的远程只读操作；关闭原生工具仍优先。
工具定义不含凭据，业务定义仍由 caller_processed 的调用方提供。未配置能力的应用不能获得
工作台通用工具。旧版托管记忆工具须明确选择，不能由生成授权推导。

generate_memory 为内部执行、无长期写入副作用的注册工具；由模型选择 scope、整理正文、原文
引用及用途，服务返回核验来源的结构化建议，不声称语义已验证，不接受 owner、存储地址或授权。
可单独使用，或与原生查询、经授权的保存/候选、业务回调组合。既有 propose_memory 实际持久化
候选，与本工具严格区分。应用不能通过生成工具查询 Nexus 用户、项目或任意历史材料。

### 配置与组合合同

**新应用**：按[阶段 5](phase-5-platform-identity-credentials.md#受控管理操作)取得正式 App Key，
通用生成无需编辑部署配置。标准入口直接选 `nexus-memory`；深度入口创建 Run 时显式选择
`capabilities: ["memory.generate"]`，允许原生工具后由模型按需调用。新应用无静态设置时缺省不选工具。
应用策略 `public_ai_enabled=false` 会收回通用生成能力，普通文本模型按原有模型清单继续提供。

**兼容应用**：以下仅为旧入站凭据示例，不是正式 Key 的登记方法。旧入站凭据、回调、只读操作、
托管记忆及登录目的地址由服务端私有 `NEXUSPILOT_APP_TOOLS_JSON` 按应用名配置。切到正式 Key 后
可以移除 `inbound_key`，单独保留回调和登录等设置。显式填写的旧能力清单仍是深度入口授权上限：

```json
{"research_desk":{"inbound_key":"<替换为该应用独有的至少32字符服务端凭据>","capabilities":["memory.generate"]}}
```

纯生成功能无业务回调，不需要 service_token/base_url；已配置远端路径时二者仍必需。
正式 App 入口 POST /api/v1/app/runs 可附可选的 capabilities 数组；缺省沿用批准集合，空数组
不公开可选工具，超申请拒绝。operations 登记即批准 app.read（仅这些只读操作及目录工具），
memory.generate 只发布 generate_memory；memory.hosted 仅用于已有托管入口的记忆工具，
不会授权 Nexus 项目或工作台工具。配置变更须让 API 和 Worker 共同加载。旧 Run 不追授；
本次工作流 application_native_tools_enabled=false 时主 Agent 仍只走正文协议。

兼容规则：只有此前的两个托管入口使用**旧入站凭据**且服务端**未填写** capabilities 时，保留其人机管理接口；
并不因此向模型发布记忆工具。显式填写后，未批准 memory.hosted 则该应用的记忆列表、修改、
设置和共享接口均拒绝；Run 级管理还需本次运行已固定相关授权。新应用没有托管入口。
memory.hosted 只公开已列明的托管工具，不自动继承今后增加的工作台记忆工具。
扩大配置不会给旧 Run 增权；缩小配置时不再提供相应定义，也不重用被撤权工具的旧成功结果。

示例调用参数：`{"scope":"personal","purpose":"extract","source_quote":"我习惯先看结论","text":"优先给出结论"}`。
scope 可为 run/session/personal，project 仅可由已绑定项目的工作台选用。purpose 可为
extract/summarize/consolidate；额外原文用 supporting_quotes（至多4条）。当前模型提供内容，
服务不额外请求模型。生成并不写长期记忆。应用按映射读取
`GET /api/v1/app/runs/{run_id}/memory-proposals?offset=0&limit=20` 的 items/next_offset：
每条含 proposal_id、scope、purpose、text、sources、text_origin、sensitive、applied=false。
其中 caller_input 只证明引文见于调用方输入，不代表用户授权，尤其输入中有业务历史时，
调用方必须自行核对当次真实用户消息。读取不执行操作；不要把它和已执行回调再各保存一次。
本地原生对话可把 proposal_id、相同 scope 和 text 交给 save_memory 或 propose_memory；
只允许同 Run/任务，写入与重复请求沿用已有操作记录。没有“模型一定调用”的保证。

历史首批限定验收（非本次五批测试）：34 项后端定向用例通过，覆盖原生工具、合成新应用只生成、能力收窄、
猜测工具名、跨用户/项目拒绝、撤权后历史复核、托管兼容、三种审核和正文回调。使用临时
SQLite、内存对象、固定模型与本机模拟 HTTP；不代表真实业务 App、外部模型或正常开发库复验。
隔离与组合用例集中在 `apps/api/tests/test_memory_capabilities.py`。

## 调用平台处理主Agent正文（2026-11-05）

状态：进行中。首批实现已接入主Agent、App私有连接、持久处理记录、消息追加、三种审核、
未知结果停止及HTTP在途取消；已通过固定模型/本地HTTP和隔离MySQL/MinIO验证，未部署。
2026-11-05四项专项追加通过：36项Reviewer/Schema/连接校验、8项真实Worker故障/竞争/首调配置验证；
连接在创建时固定，0052迁移通过隔离库验收。具体限制、命令和证据统一见App四项验收节。
实际范围和未验事项见[App实施记录](personal-assistant-app-integration.md#平台正文处理首批实施与验证)。
以下保留完整目标，不能将首批通过等同于全部恢复/协议异常场景验收；不改变静态只读工具接口。
目标：已认证App显式启用后，Nexus保存主Agent完整正文，调用该App的通用HTTP处理入口，
等待处理结果并追加到原消息序列，再继续同一个Run、Workflow和主Agent。Nexus不登记或解析
create_todo等业务操作，不新增`/continue`或平台结果提交接口。协议字段唯一维护于
[App接口说明](personal-assistant-app-integration.md#平台处理正文协议规划)；节点审核由阶段3维护，
故障恢复同时引用阶段10。普通Nexus对话、Quick Reply和旧工作流本次不增加该模式。

### 运行身份、输入与权限

- 仅正式App创建general_agent时可选择caller_processed，且对应应用必须在服务端批准配置中
  启用通用处理入口；普通浏览器/个人Key或未批准App不能通过请求参数启用。
- App通过认证请求提供本次业务协议说明，Nexus保存其文本/版本及最终输出约束，恢复时不重新
  读取可变说明。说明是应用级任务指令，不能覆盖平台身份、权限和安全规则；模型正文不选择地址或凭据。
- 操作权限、业务参数校验、必要的用户批准及实际写入由调用平台检查；拥有App凭据不代表模型
  可以替用户批准业务写入。最终Reviewer不代替写入前授权，也不能撤销已发生的业务操作。
- 保存运行采用的模式、协议版本和连接配置标识；密钥仅私有服务端读取，不进入提示词或正文存储。
  恢复和发送前重新检查App/映射/连接是否仍允许执行。连接目的地址变更不静默转投其他服务。

### 执行顺序和兼容

1. 原生tool_calls存在：沿用现有执行流程，伴随正文不再发送给平台处理，避免同段内容双重执行。
2. 没有原生调用：普通模式保持结束流程；caller_processed仅处理主Agent对外正文。
   Reviewer、委派子任务、内部格式修正不继承该处理策略。
3. 必须取得正常完整响应才交出。截断、流异常、取消或未知结束原因不能因局部JSON可解析而执行。
   现有草稿续接只生成草稿，成功取得完整结果后才可进入本步骤。
4. 先保存原始正文、响应标识、稳定execution_id和待发送记录，再发HTTP请求。
5. 已确定平台结果先持久保存，再把assistant原文与application_result内部记录追加一次。
   continue回到原主Agent；complete进入候选终答和原审核策略，不直接绕过Reviewer标记成功。

业务提议格式由App说明定义，final_output_schema仅约束候选终答，不能强加到每轮业务提议。
在该模式下替换主Agent现有“必须自然语言、不是JSON”指令；普通模式不受影响。
最终结构校验失败不得完成；把明确错误交回原Agent修正，沿用已有修正/无进展/预算规则。
初期Schema支持范围需在实现前固定为有界本地JSON Schema子集，拒绝外部引用，不额外联网解析。
提示词遵守Schema不是确定保证，不要求供应商强制JSON模式，也不让Nexus解析业务operation参数。

### 消息、续接与预算

application_result是内部来源类型，不是供应商协议角色。模型适配层将其转换为已支持的消息形式，
标记为应用提供的执行数据而非用户新指令；不伪造没有原生tool_call的role:tool。
原始assistant正文、私有消息级续接状态及平台结果的关联标识必须保存并恢复。
结果内容不能覆盖系统规则；请求说明和用户输入保持原版本，不重新创建Agent或重组原任务。
历史长度管理可复用已有机制，但不能丢失未处理结果、未知状态或关键执行编号；禁止静默截断业务结果。
请求正文/响应/说明/Schema均设置有界大小；超限不是成功空结果。具体数值随现有配置核对，
不照搬只读工具的10秒超时和64KiB结果限制，也不在本设计中重新引入固定调用轮数。
正数调用预算、任务期限、无进展检测及停止沿用已保存值，HTTP等待和恢复不重置计数或期限。

### 持久化与恢复

需要一条可查询的平台处理记录：execution_id、App映射、Run/Workflow/节点/模型响应关联、
连接配置版本、请求/结果对象引用、处理状态、disposition、execution_status、时间及安全错误码。
优先复用既有记录设施；若现有只读工具表无法准确表达，增加最小专用记录及迁移，不能仅把状态
塞进检查点或冒充已注册的静态工具。完整正文与结果按现有MinIO正文保存方式处理，SQL不存全文。
不新增业务内容哈希；同编号请求一致性比较实际字段/原文。检查点新增字段需兼容旧记录缺省值。

| 崩溃或断开位置 | 恢复行为 |
|---|---|
| 已保存正文和prepared记录，尚未进入发送 | 复用原execution_id发送 |
| 发送前已提交dispatching记录，尚无确定结果 | 保守标记unknown；即使可能尚未实际发出也不盲目重发 |
| 平台结果已提交，消息检查点尚未提交 | 读取保存结果，按execution_id补入一次，不重发 |
| 消息已追加后崩溃 | 恢复相同消息与私有续接状态，不重复追加或执行 |
| 用户取消时HTTP在途 | 停止等待/后续模型与业务调用；不声称平台已回滚 |
| 取消后得到确定迟到结果 | 可按执行所有权规则保存实际执行事实，工作流保持CANCELLED |

平台必须用execution_id持久去重：相同编号/内容最多一次业务影响，相同编号不同内容拒绝。
Nexus的检查点不能单独保证跨HTTP的恰好一次；新的execution_id也不能阻止模型提出语义相同操作，
后者由平台结合业务记录校验，模型同时读取已有事实。未知结果停止自动执行并展示到平台确认，
本批不增加查询业务状态、继续执行或结果提交接口；人工确认不自动触发重发。
事件回放、结果读取和浏览器重连只读，不启动模型或HTTP业务请求。所有权/租约防止两个Worker同时发送。

### 实施范围与必要验收

按小步交付：①App配置、创建参数与固定输入；②持久处理记录、通用HTTP传输及未知分类；
③主Agent分支、消息追加/适配和三策略审核；④检查点恢复、取消、事件与定向联合验收。
复用remote_tool_adapter的传输校验，但将通用平台处理协议与旧静态只读execute接口分开，
不通过修改旧BusinessReadResult格式破坏已接入App。

验收使用本地模拟业务服务、固定模型和隔离存储，不需要付费调用：
- 未在Nexus硬编码的业务操作完成“提议→平台执行→模型终答”，全程一个Run/Workflow。
- 参数和summary原文完整；平台结果真实进入下一轮；原生工具与正文不重复执行。
- 明确未执行的参数失败可修正；权限拒绝不可由模型绕过；未知结果不再次创建业务数据。
- 相同execution_id重复投递不重复写入、不同内容拒绝；两个Worker竞争只准一个执行者发送。
- 结果保存前后故障、消息追加前后故障分别验证，已保存模型/平台结果不重复调用。
- 截断正文不发送；私有续接状态恢复；取消及迟到结果不把CANCELLED变成成功。
- Reviewer/子任务不执行业务；三种审核策略仍生效；Reviewer修正后的新正文重新由平台确认。
- App跨用户/跨应用拒绝；普通Agent、Quick Reply和静态只读工具兼容。
- 浏览器仅验事件、等待、刷新、取消和最终恢复，不把接口模拟或业务知识正确性作为真实平台验收。

**2026-10-18 上传大小更新：** 原文件上限现为 20 MiB，解析 Socket 最大请求为 `ceil(20 MiB / 3) * 4 + 4096` 字节，包含 base64 和协议字段。下文固定执行器旧 1 MiB/1,500,000 字节为历史限制；输出 4 MiB、OOXML 总解压 20 MiB、压缩比、块数、超时和并发限制不变。此修改不涉及任务工作目录的读写配额，也不等于模型自动读取整份文件。

**文档日期：** 2026 年 10 月 26 日
**文档状态：** 进行中；Office/PDF解析、附件工具与目录已有实现。2026-10-23 Python最小接入通过本地真实Docker执行、MinIO产物保存和工作流在途取消验证；固定测试模型与SQLite不代表真实Provider或MySQL联合验收，运行配置默认未启用。2026-10-26 MCP HTTP桥接和任务内动态Python只有模拟验证；2026-10-29已补高德真实发现/调用/撤销/取消及动态Python真实Docker生命周期/停止，限定证据见最小实现节。Shell入口不开放，受控SDK、Git仍未实现或暂停。2026-10-12附件版本发布是历史事实，不代表本批代码已部署。
**总体规划：** [`platform-roadmap.md`](../architecture/platform-roadmap.md)

## 后续实施依赖与优先级（2026-10-24）

保留既有工具循环、Python执行器和Artifact保存下载实现，不把它们重新列为待开发。
2026-10-26最新决定：下一批最高优先推进批准MCP服务、动态任务工具，以及阶段2负责的Assistant
用户记忆设计。可编辑项目工作区和联网展示修复不作为三项前置；后台恢复扩展
验收持续推进，不作为全部功能编码的串行前置。独立Worker与浏览器提交身份已有实现和限定
联合验证；长时间无人值守任务仍必须通过适用恢复验收才开放，RabbitMQ暂不接入。

2026-10-26：项目固定副本显式附加、快速回复与Agent续聊/刷新已通过真实MySQL/MinIO和浏览器
验证（固定模型，无供应商调用）。联网工具已实现统一入口、DeepSeek/Tavily适配器和限定本地验收，
默认DeepSeek搜索、本机Fetch，普通失败时Tavily备用，须明确用户授权。取消独立网页快照和新增网页哈希；当前范围见本文联网工具本地实现节。

当前恢复实现与故障测试统一维护在[阶段10](phase-10-rabbitmq-task-execution-plan.md)：
已补充节点切换、Reviewer格式修正响应复用和委派父子检查点。内部委派依据原工具调用ID
恢复子Task、Turn及Handoff；这不授权重发其他结果未知的工具或模型请求。取消仍向子任务
传播。新增位置目前为确定性故障测试证据，不能替代各位置的真实进程和存储联合验收。

优先复用任务目录与Artifact路径实现长期个人项目目录、文件版本和显式保存结果，
临时目录不直接升格为长期项目目录，不同时引入两套未验证的文件管理逻辑。
动态工具同列优先能力，先交付“Agent生成工具 → 平台验证 → 当前任务调用”，再经授权持久复用；
已有静态目录与按需加载不等于动态工具已实现。生成工具必须沿用现有执行/权限/记录路径，
不能绕过验证直接调用，也不能将一次任务授权解释为长期复用授权。无需等待完整项目系统或
全部MCP连接实现；先限现有Python、无网络任务环境，依赖只在受信构建时安装。到期工具先
禁用并保留可查询记录，本次不启用自动删除工具、产物或目录。
Assistant用户记忆的来源、确认、读取和忘记规则由[阶段2](phase-2-llm-core-capabilities.md#assistant用户记忆规划2026-10-24)
维护。2026-10-27个人及项目记忆均进入当前优先规划和后续首批范围；普通明确“记住”可直接
保存，模型自行提出的候选仍需用户确认。默认开启及开关规则由阶段2统一定义，本任务不启用功能。
账户页面、代码高亮及诊断视图按需穿插，不阻塞上述交付；整体排序只由平台路线图维护。

2026-10-17 协议复查：DeepSeek 关闭思考后的工具结果续接不再要求私有推理状态；本地真实工具请求与结果续接通过。模型流异常、JSON 解析与节点有限修正的职责统一见[阶段2接口复查](phase-2-llm-core-capabilities.md#模型接口复查与失败语义2026-10-17)及阶段3，不另建工具专用 JSON 修正或供应商专用字段转换。此验证未包含附件解析、浏览器、Strata 或服务器部署。

> 2026-10-12 发布更新：用户已授权提交、推送和服务器部署，此前“仅本地、不部署”的限制不再适用于此次发布。`2f06962` 已上线，专用 Office/PDF 执行器及快速回复 DOCX/PDF 首轮和续聊通过服务器验证；Agent 服务器两次测试分别在后续 Worker 和 Controller 输出结构校验失败，未完成 Agent 服务器验收。下文本地测试成功与历史暂停记录保留，不能据此覆盖本次失败。实际部署、备份和待办见[2026-10-12 部署记录](server-deployment-20261012.md)。通用 Python/Shell、动态工具与后台执行没有随本次发布启用。

> 2026-10-08 规划调整：本文是工具能力从发现、调用、模型循环、隔离执行到自主创建、验证、复用和产品验收的唯一主计划。代码仍放在现有模型、Agent、工具和 Web 模块，不因代码跨目录而拆成多个独立阶段待办。阶段2/3/4仅保留已有模块接口与历史记录；阶段8代码搜索、阶段9 MCP 作为本计划的后续工具来源，不另建执行流程。阶段10保留通用后台执行机制的详细设计，本文负责工具任务接入与验收。

> 2026 年 8 月 7 日优先级调整：当时的工具规划（现阶段7）暂停，先实施 Agent `model_only_v1`（现阶段3）并提高可观测性（现阶段6）优先级。阶段3不得因此绕过本规划执行文件、Shell、Git、MCP 或外部工具；需要工具时重新评估并恢复阶段7。

> 历史编号：2026 年 8 月 19 日本能力由原阶段4调整为阶段7。该编号保留用于引用，不再要求阶段4～6全部完成后才开发工具；当前必要条件是本次使用的身份/资源授权、持久调用记录和真实隔离测试通过，完整遥测平台不作为本地工具开发前置。生产启用须通过对应版本的部署验收；历史发布不自动授权后续部署。

## 多业务 App 工具与隔离执行接入规划（2026-10-23）

Personal Assistant当前回调字段、工具名称映射与本地实测见
[PA App接口及验收](personal-assistant-app-integration.md)。App端已改为JSON信封；旧X-NexusPilot请求头方案不再使用。
官方DeepSeek首轮HTTP402记录保留；后续OpenCode Go真实联调普通回答及三种只读工具均通过，结果见上述记录。

原生个人 API Key 的管理、scope 和 Provider 复用规则统一见阶段5文首；个人调用继续使用原工具循环和 owner 检查。
App 服务 Key 不与个人 Key 互换；此批未开放动态授权、跨App账号关联或业务写入。

状态：进行中。App身份、静态远程只读工具及本地HTTP验证已实现；随后PA真实服务与OpenCode Go最小联调通过，当前状态及取消回归以PA接入说明为准。Retail真实API、业务写入、Shell接入和本批部署未验收或未启用。
本节记录静态只读和原生业务工具分支的历史设计；当前能力分发优先级见文首，阶段5维护身份实现。不新增Phase编号，不重建Agent循环。
Retail、Personal Assistant（下称PA）各有前端、用户和业务数据库，提供真实业务API；NexusPilot负责执行、授权和记录。
业务数据不迁入NexusPilot；外部用户无需注册平台登录账号。PA使用已统一的JSON信封回调，Retail仍需真实接口验收；除首批实现及PA后续记录明确列出的能力外，后文动态授权表/API字段仍是目标设计。

### App 自定义业务工具与单次 Agent 运行（2026-11-04）

**仅保留为未来直接接收 App 原生工具定义的候选方案，非 P0 前提。** 已有正文回调不要求业务工具注册，原生动态接入未开放。以下为当时设计，不代表需要改动现有应用或再建 Agent 循环。

**已有与缺少的能力。** Responses 接受自定义 tools，但调用方负责这些工具的实际执行；原生 Agent 已有 MCP 动态目录和任务内动态 Python，不能据此推断 App 继承原生权限。当前 App Run 从 STATIC_APP_TOOLS 固定允许版本，RemoteToolAdapter 等待已配置的只读 HTTP 请求；尚不支持普通 App 提交业务工具定义后在原运行中执行写入。此前独立实验在进程内临时注册工具，不能作为现有公共协议或线上接入的证据。

**职责与待实施工作：**

1. **接收工具定义并绑定执行连接。** 接收已认证业务 App 提供的名称、用途、输入/输出结构和版本，复用 RegisteredTool、ToolCatalog 和已有结构校验；明确支持的 Schema 范围，不支持的约束显式拒绝。持久保存不可变版本、应用归属、可调用范围、名称映射和执行连接引用，供 API/Worker 一致加载与恢复。工具地址和凭据由服务端批准的连接提供，定义与模型参数不能扩大权限。新增 Assistant 业务工具不再逐项添加 Nexus 业务静态字典。
2. **沿用原 Agent 的工具等待与继续。** 模型产生原生 tool_calls 后，Nexus 校验当前授权并 await 远程执行；Assistant 直接返回 HTTP JSON。Nexus 保存结果，以相同调用编号追加 tool 消息，再由同一工作流决定继续、回答或追问。回调不启动新 Run、Workflow 或子 Agent；Assistant 不再在每次业务执行后重新调用创建 Agent 的入口。长耗时操作后续如采用异步结果提交，必须持久保存原运行/调用的等待关联，协议未实现前不宣称可用。
3. **写入及未知结果规则。** 复用现有 App 身份和工具记录，增加业务写入所需的明确授权及结果状态。模型仅提供业务参数，真实用户和执行编号由服务端绑定；Assistant 再次校验业务权限、参数和版本。重复执行编号返回原结果，参数冲突拒绝；HTTP 超时不等于业务失败，结果未知时核对原执行，不自动重发写入。取消本地等待不代表外部操作已撤销。具体新增结果查询协议及持久化字段在实施时确定。
4. **统一上下文与调用结果。** 系统说明、相关工具定义和最终输出结构保持稳定前缀；历史按用户/事项关联选择，明确用户原文、AI 生成内容及后端执行事实。保留完整调用参数、summary、调用编号与足以判断任务完成的实际结果值；summary 不是成功证明。工具结果后不能重新追加一条看似尚未执行的原创建请求。按需加载定义，避免重复引入全部接口和无关历史；复用对话不等于模型 HTTP 请求可以省略其所需输入。
5. **Agent 最终输出格式。** 允许调用方为工作流声明最终回答格式。普通 Nexus 对话保留自然语言，Assistant 使用约定 JSON；去除业务 JSON 要求与“not JSON”系统说明的冲突。格式只约束最终回答，不提前将模型强制切为 answer，也不阻止中间工具调用。最终结构由 Nexus 校验，Assistant 检查业务引用、解析卡片并转换页面结果；展示修正不得重执行业务操作。
6. **调用消耗与兼容。** 普通业务默认只使用主执行角色，不额外启用审阅/委派。无工具回答通常一次模型调用，单次工具执行后回答通常两次，复杂任务按实际需要继续；不作固定次数或节省比例承诺。查询/重连不得触发新模型调用。复用已有用量、耗时及事件记录，保留旧静态工具、旧运行读取和其他模式兼容；不以修改已有静态规则为由默认扩大所有 App 权限。

**实施顺序：** 先确定两端定义、授权、回调结果和最终输出格式协议，再实现 App 工具接收及版本存储，接通 Assistant 原业务执行器，最后切换业务请求到单运行循环。新旧执行方式不得同时处理同一用户请求；不把业务数据库迁入 Nexus。具体 API 路径、字段和迁移需随实施定义，不将本规划示意写成已有接口。

**完成条件：** 通过正式 App 入口提交此前未硬编码的业务工具，由独立 Worker 在同一 Run/Workflow 内执行并收到真实结果；模型读取完整参数及关联结果后自主结束。验证不同历史待办不被重建、当前任务只产生预期写入、重复请求与未知结果处理、权限/版本拒绝、事件重连和执行恢复。验证正文与卡片通过 Assistant 现有返回协议展示，并分别报告模型轮次、用量、工具耗时与未验证范围。此前隔离进程实验仅支持可行性判断，不计为以上验收完成。本次文档更新不执行模型调用、数据库迁移或部署。

### 第一批实现与本地运行（2026-10-23）

该节及其后的首批静态接入规则保留历史实现范围。后续按文首工具发布范围与能力选择执行；新增规划不表示已有动态 App 接口已经启用。

本批已有实际代码：

- `identity/models/applications.py`和迁移20261023_0025新增applications、application_user_mappings、run_application_context。
  复用users资源owner，无密码/登录身份；同App同外部用户重复使用映射，不同App分开；应用/映射/owner停用拒绝执行。
- `application_tools.py`静态定义Retail的search_products/get_product_details/get_product_availability，以及PA的list_calendar_events/list_tasks/search_notes。
  扩展现有RegisteredTool的execution_type/owner_application_id/canonical_name，模型函数名称用下划线，业务请求使用规范点号名称。
  所有工具仅read_only。参数拒绝额外身份字段；读取响应统一为`{"items":[对象],"next_cursor":可空字符串}`。
  这是平台第一版适配信封，不是假定业务方已有接口；正式业务端不同格式须增加受信静态转换并验收。
- `remote_tool_adapter.py`执行一次POST，不重试、不跟随重定向；总超时10秒、返回最多64KiB，边接收边检查大小。
  校验Pydantic输出，错误返回脱敏代码；取消向HTTP传播，失败不是空列表。没有实现业务写入、确认或未知写入恢复。
- GeneralAgentToolService向原目录附加App获准工具，原Agent循环每轮重新核对身份/工具授权，执行前再次核对Task及Run状态。
  原工具记录、MinIO正文引用、进度事件、最终回答、取消和查询复用，未新增第二套循环。快速回复未开放App工具。
- `application_runs.py`新增`/api/v1/app/runs`创建入口，并在`/api/v1/app`下复用原agent-workflows创建/查询/事件/取消路由。
  App SSE结果/节点链接保存为App路径，不把服务调用方引导至浏览器认证接口。
  创建Run只接受user_request，身份来自已认证后端Headers；创建工作流必须指定general_agent/1.0.0/general_tools_v1。

首批刻意采用静态配置授权：当前两个App、一个general_agent配置、工具1.0.0，全部未配置时禁用。
没有创建设计中的tool_services/tool_versions/application_tool_grants或HTTP重试子表：本批没有动态注册或自动重试，
可信operation/凭据在服务端配置中，Run持久化允许版本。跨App关联、分Agent配置、用户细分授权/到期和动态管理API仍为后续范围。
业务API必须再次核验external_user_id及资源范围，不能仅凭平台过滤认为业务数据已授权。

首批运行步骤（后续本地库已迁移至0026，PA配置及普通开发启动见PA接入说明；下面不要求回退迁移）：

1. 执行`make api-migrate`升级到当前head，再启动API。App表由20261023_0025新增，0026为个人Key；不重建旧Run、用户或已有映射。
2. 在apps/api/.env设置`NEXUSPILOT_APP_TOOLS_JSON`私有JSON，默认`{}`不启用。
   示例结构如下；地址和凭据均需替换，不能把示例视为正式服务。

```json
{
  "retail": {
    "inbound_key": "替换为至少32字符的独立服务调用凭据",
    "service_token": "替换为至少16字符的业务端访问凭据",
    "base_url": "https://retail-backend.example.invalid",
    "operations": {"retail_search_products": "/tools/search-products"},
    "allow_local_http": false
  }
}
```

operations只接受已静态注册的工具和固定相对路径。每App inbound_key必须不同；凭据不写SQL、不进入describe_tools。
仅development显式allow_local_http时允许回环HTTP；production拒绝该选项。配置在启动时校验；修改.env需重启API。
已认证且配置存在的App首次请求自动登记applications行；数据库已有is_enabled=false时不会重新启用。

3. App后端使用`Authorization: Bearer <inbound_key>`、`X-Application-ID: retail`、
   `X-External-User-ID: <业务后端验证的用户标识>`调用`POST /api/v1/app/runs`，正文`{"user_request":"查找茶叶"}`。
   外部标识区分大小写，不接受首尾空白，不由模型生成；不需要平台部署Key、Cookie或用户另行注册。
4. 用返回run_id调用`POST /api/v1/app/runs/{run_id}/agent-workflows`，沿用现有AgentWorkflowCreate、模型绑定和审核策略，
   stream可选。结果/SSE/取消请求始终带同一App凭据及用户Headers，不能把服务Key放入浏览器。
5. 只读结果恢复不会重发业务请求；配置移除工具或App/用户映射停用后，后续执行被拒绝。

本批测试只使用脚本化模型、临时SQLite、测试对象存储及真实回环HTTP服务器，不调用Strata/DeepSeek或真实Retail/PA服务。
因此能验证平台HTTP协议和业务流，不宣称真实业务权限、生产MySQL迁移或真实MinIO部署已经通过。
后续设计段落保留目标字段，是否已有以本节实际实现为准。

验证记录：身份测试先因模块缺失2项失败，Adapter测试先因模块缺失3项失败，实现后通过。
端到端拒绝用例首次因测试误读既有error_code为error.code失败，按现有接口修正；
SSE测试发现App事件使用原生结果地址，已修正为App路径，并验证实时及恢复查询。
最终组合命令（根目录，PYTHONPATH=apps/api/src:packages/models/src）：
`apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_application_tool_loop.py apps/api/tests/test_application_identity.py apps/api/tests/test_remote_tool_adapter.py apps/api/tests/test_application_identity_migration.py apps/api/tests/test_agent_tool_discovery.py apps/api/tests/test_general_agent.py apps/api/tests/test_workflow_execution_tasks.py --tb=short`
结果60项通过、28.75秒。覆盖本地HTTP真实请求、不同用户身份、跨App拒绝、写工具拒绝、参数/版本校验、
JSON/SSE结果、SQL空正文/对象引用、取消后无后续请求，以及原通用Agent/目录/生命周期兼容。
另执行`cd apps/api && .venv/bin/alembic upgrade 20261018_0024:20261023_0025 --sql`，MySQL SQL生成通过，
不是MySQL实际迁移测试。修改文件Ruff及git diff --check通过。没有新增额外哈希验证。
随后配置/身份冲突收尾后的App专项16项通过、9.84秒；HTTP错误分类补验9项通过，区分授权拒绝、
对象不存在、请求拒绝、暂时不可用及禁止重定向，均不重试。专项复验与组合测试重叠，不相加为唯一用例数。
本批未做MySQL并发实测，不能将唯一约束及当前读实现解释成已通过生产并发验收。

### 首批实现前的差异记录

下表保留最初设计依据，不作为当前待办表。App身份、静态工具执行类型/归属、授权过滤、
模型描述脱敏和remote_http分发已由上文首批实现及PA验收覆盖；task_container接入、动态授权等
尚未完成部分继续按当前用途及工作项安排，不能重复开发已完成字段。

| 对象 | 当前代码事实 | 本次后续需要新增 |
|---|---|---|
| `services/tool_catalog.py` | RegisteredTool含name/version/description、Pydantic输入输出类型、capabilities、risk_level、timeout_seconds、max_result_bytes；名称仅小写字母数字下划线、最多64字符；每个名称一个活动版本 | 工具归属、执行类型、处理器/服务引用、启用与确认策略、应用授权过滤、版本固定 |
| ToolCatalog | 已有search/get/describe与加载版本；describe当前包含required_capabilities | 外部工具发现前按应用/主体过滤；模型可见描述去掉内部权限及地址，只发布名称、版本、说明、Schema和可用性 |
| AgentFileToolService.execute | 记录调用、检查已加载版本、Pydantic参数、超时/结果大小；分发到内置实现；Attempt+Provider调用ID唯一 | 保留该执行生命周期，提取可复用分发部分，增加remote_http/task_container执行器；不能复制第二套循环；远程错误不能落入file_unavailable |
| general_agent与快速回复 | 共用Gateway和文件工具能力；Agent有审核/委派/笔记/来源/取消 | 扩展同一目录/执行入口；首批远程App仅显式授权的general_agent使用，不默认向所有快速回复开放 |
| MySQL/MinIO | users归属及Run/Task/Attempt/llm_tool_calls；正文通过body_ref_json保存到MinIO | App映射、授权、固定工具身份、必要远程尝试与未知结果状态；复用正文服务，不保存业务正文到SQL |
| 身份 | 本地登录及application_user_mappings已有实现；个人Key复用owner授权 | 细分授权管理待实施；不能复用关闭登录时的共享owner |
| 执行环境 | deployments/task-runtime已有本地Python/Shell执行器，不是模型可调用API | Agent身份绑定、受控执行器通信、Tool Call/Artifact保存与停止接入仍未实现 |

当前范围不依赖Redis/Dragonfly：持久身份、授权和执行状态用MySQL；后续若缓存目录，也必须支持撤销生效，不能把缓存作为授权依据。

### 一个工具目录，三类执行方式

扩展现有RegisteredTool而非建立RemoteToolRegistry：`internal`、`remote_http`、`task_container`三种execution_type。
保留现有arguments/output Pydantic类与输入输出Schema生成方式。第一版仅受信代码静态注册外部工具；
不接受模型/普通App在线上传任意Schema、代码或HTTP模板。动态目录发布和通用JSON Schema解释留到后续。

| 拟新增或保留字段 | 规则 |
|---|---|
| tool_id、owner_application_id、canonical_name、version | 稳定逻辑身份及不可变版本；归属应用与可调用应用分别表达，不能仅凭归属授予访问 |
| name | 模型侧兼容名；保留旧内置名称。`retail.search_products`为规范名称，注册时显式映射`retail_search_products`；检查冲突与长度，保存映射并按本次实际提供的映射还原，不使用简单字符串替换 |
| execution_type、handler_id、service_id、operation_id | 仅后端读取；处理器由代码白名单解析。operation固定方法、相对路径及请求/响应映射；模型不能选择URL、Header、用户或服务 |
| arguments、output、required_capabilities | 沿用Pydantic类型；外部响应也必须output.model_validate。Schema为模型字段与业务字段定义，不接受身份/凭据字段 |
| side_effect、risk_level、requires_confirmation | side_effect分read/task_write/business_write；risk_level保留旧值并拟增业务写/高风险写。首批只能read且无需确认，写工具可作目录设计但不得发布为可执行 |
| timeout_seconds、max_result_bytes | 复用既有单位，不另增timeout_ms冲突字段；外部文档若用毫秒只在边缘转换。首次示例10秒、64KiB需按业务API确认，不宣称已配置 |
| definition_source、is_enabled | 受信代码版本与服务端启停状态；加载不等于授权。运行固定版本和允许范围，每次执行重查停用/撤权，不能悄悄切到新版 |

模型只获得函数名称、说明、参数Schema，以及按需加载所需公开版本；不给服务地址、credential_ref、内部capabilities或其他租户目录。
ToolDefinition本身不含服务配置。既有describe_tools输出需同步调整及回归，不能仅隐藏顶层函数定义。

### App身份与存储设计

深度接入复用 Nexus 自己的 MySQL 和 MinIO。下文区分已有身份表和远程工具的可选扩展；
应用 Key 的签发与计量只在[阶段 5](phase-5-platform-identity-credentials.md#三类凭据的责任边界)定义。

- `applications`（已存在）：应用 ID 和启停状态；应用之间不因共享部署 Key 互相信任。
- `application_user_mappings`：唯一(application_id, external_user_id) → pilot_principal_id。
  pilot_principal_id映射现有users.user_id，自动建立无密码/无登录身份的内部owner，复用现有资源权限；
  不按邮箱自动合并，不强迫用户创建NexusPilot账号。不同App默认不同owner；原生账号跨App关联需独立显式授权，第一版不开放。
- `application_tool_grants`（受限能力的候选存储设计，不是通用工具逐 App 登记表）：调用App、Agent配置、工具版本、capabilities、作用范围、有效期及撤销状态。
  用户授权可进一步收窄，不能扩大服务调用方范围。agent_id来自受信配置，不把模型角色字符串当Agent身份。
- `tool_services`及`tool_versions`（候选设计）：可信地址/credential_ref/启停、规范工具身份及受信定义版本。
  静态Schema/operation由代码维护，SQL仅登记版本引用和启停，避免两份Schema互相覆盖。
- `run_application_context`（已存在）：深度接入按 Run 保存映射 ID、Agent 标识及获准的工具版本，
  通过映射解析应用及外部用户。无此记录不能直接授予工作台权限；标准入口使用独立的调用归属，
  历史运行只复用可确认的原入口及授权。身份不明时拒绝新增执行，不猜测补权。
- `llm_tool_calls`增加可空tool_id/owner_application_id/caller_application_id等必要结构化关联；
  旧行仍可读，不回填猜测身份。一次逻辑调用仍只有一条记录，Provider ToolCall ID不是跨重试业务幂等键。
  如启用HTTP重试，新增从属`tool_execution_attempts`记录每次实际请求、HTTP状态/耗时/结果确定性；不要创建虚构Model Attempt。
- 业务参数、结果及后续确认详情使用现有MinIO正文方式；SQL仅存状态、归属、版本和引用。
  对象读取先验证应用与owner。已保存结果恢复不重新访问业务API，不把业务结果偷偷转换成文件[S1]来源。

此处的出站回调凭据由私有服务端配置提供，用于 Nexus 向业务端发送请求；
它与 Nexus 校验的入站 App 接入 Key、App 二级 Key、模型供应商凭据用途不同，不能相互替代。
日志只保存服务标识、状态、耗时与请求关联ID，不保存认证头。App传来的external_user_id是经认证业务后端的声明，不是模型参数或浏览器任意字段。
服务间认证需为每App独立可撤销凭据，限定受众/作用域；生产启用前与业务方确定轮换和委托授权方案，不沿用通用部署Key。

### 远程执行与接口草案

`POST /api/v1/app/runs`已有首批实现（见文首）；下列完整目标设计还包含App作用域的external_user_id、
agent配置、问题与业务授权，生成内部owner和固定Run身份，再调用现有工作流创建服务。
查询、SSE、取消同样检查调用App和owner；浏览器不能用该服务凭据。原生会话API保持不变。
第一版NexusPilot将受信operation映射到业务API；业务方可接受下面统一信封，也可通过静态Adapter映射已有API，不能假装已有统一路由。

```json
{
  "tool_execution_id": "平台生成的稳定逻辑调用ID",
  "application_id": "personal_assistant",
  "external_user_id": "来自已验证Run身份",
  "tool_name": "list_calendar_events",
  "tool_version": "1.0.0",
  "arguments": {"start_date": "2026-10-26", "end_date": "2026-11-01"}
}
```

执行顺序：完整ToolCall → 查本次固定名称/版本映射 → 已加载/启用校验 → 参数Schema → 当前App/owner/资源授权 →
确认条件 → 复用Tool Call记录与唯一性检查 → Remote HTTP Adapter → 校验业务状态和output Schema → MinIO正文及SQL状态 → Tool Result回原循环。
网络期间不持有长数据库事务。业务服务负责再次校验用户资源、门店、价格库存等，不能认为NexusPilot传来ID即代表拥有资源。
地址来自受信配置；不允许模型指定URL或跳转目标，不自动跟随重定向。生产HTTPS；仅本地模拟服务可显式允许HTTP。
流式读取HTTP响应并累计字节，超过工具上限立即停止并返回明确结果过大；不把截断JSON交给模型或全量无限缓存。
合法有界结果照旧保存MinIO，大结果必须由业务API提供分页/结果引用，不能绕过16MiB对象正文上限。

首批关闭自动HTTP重试，以便一次Tool Call对应一次请求；后续只读重试仅针对明确暂时错误，至多额外一次且共用原截止时间。
写入在支持确认、稳定幂等键和原请求结果查询前禁用。超时/断开可能已写入则记outcome_unknown，禁止模型换参数重新执行绕过未知状态。
取消Run停止后续工具和模型请求，尽力取消在途HTTP；不能由本地取消推断远端写入已撤销。
已知结果已返回但MinIO保存失败时，不再次发起业务写入；保留结构化未知/保存失败事实，恢复只查询原操作ID。
错误区分参数、工具/版本、授权、资源不存在、暂时不可用、超时、非法响应、结果过大和未知结果；业务失败不是空列表。
SSE复用已有工具/节点持久事件，实施前核对枚举与消费方；仅确有缺项才新增版本兼容事件，不把新状态直接塞入旧终态。

确认阶段：后端保存精确工具版本、参数及操作范围，等待用户批准；批准绑定该记录、用户、有效期，参数变化须重新确认。
ToolCall和Reviewer通过都不是用户批准。批准后再查授权和业务条件；订单价格/库存以业务服务最终校验为准。
持久等待、重启后确认继续依赖阶段10，不能靠当前进程内Future承诺可靠恢复；未接通前写工具不开放。

### Shell与最小Docker环境：独立执行方式，不是HTTP代理

当前`deployments/task-runtime/Dockerfile`继承已有解析镜像，移除pip/ensurepip，以65532运行。
`task_runtime.py`固定python解释器或/bin/sh，以参数列表启动Docker；脚本只在容器运行，不使用宿主shell=True。
Docker容器不是独立虚拟机：macOS上使用Docker Desktop的Linux环境，Linux上使用宿主容器内核。
本项目未实现每任务microVM，也不在本次规划中引入新的虚拟机系统。

现有约束：固定镜像ID、--pull never、无网络、只读根、drop ALL、no-new-privileges，1 CPU/256MiB、64进程；
/input只读挂载，/workspace为32MiB tmpfs，/tmp为16MiB；单文件8MiB、总文件16MiB、128文件，stdout/stderr保留32KiB。
每次调用1–60秒，默认30秒；执行器两并发，每工作区现有32次上限。这些是现有代码事实，不是通用Agent模型轮数限制。
容器sleep 300只是管理进程，不代表Agent必须300秒结束。接入时需重新定义Workspace生命周期/配额是否仍适用，不能静默删除现有限制。
当前调用后验证并导出到私有宿主快照；保存失败冻结容器，重启tmpfs丢失仍是限制，不等同于MinIO持久产物。

后续接入只扩展现有分发：服务端Run/Task/App owner → 受控执行器请求 → 原有TaskExecutor →
保存Tool Call与MinIO文件快照/Artifact引用 → 再清理容器；不得由模型传宿主路径、镜像、挂载、Docker参数或身份。
API与宿主执行器使用私有通信入口，不挂Docker Socket进API/用户容器。使用预构建镜像，pip仅构建时使用。
Remote HTTP Adapter运行在后端，不在无网络容器里curl业务接口，也不把App凭据注入脚本环境。
停止需传到具体调用并确认容器停止；执行结果未知不自动重跑。Mac/Linux共用协议、分别验证，不能以本机Docker Desktop结果当服务器验收。
这项仍是下一独立交付，先做App只读工具不依赖Shell；两者共享工具定义和记录，不共享业务凭据或权限。

### 候选工具目录（未启用）

| 应用/批次 | 候选工具 | 风险和责任 |
|---|---|---|
| Retail首批 | search_products、get_product_details、get_product_availability | 只读；业务端检查门店/商品可见范围 |
| Retail后续读取 | get_product_price、search_product_categories、get_related_products、get_product_promotions、get_cart、get_checkout_summary、get_delivery_options、get_order_status | 只读但可能含私人数据；价格/库存以实际业务结果为准 |
| Retail写入 | add_cart_item、update_cart_item、remove_cart_item、prepare_order | 业务写入；明确授权/确认与幂等，不默认执行 |
| Retail高风险 | submit_order | 高风险写入；业务结算、价格库存和用户确认完整前禁用，不绕过支付 |
| PA首批 | list_calendar_events、list_tasks、search_notes | 私人只读；绑定当前外部用户 |
| PA后续读取 | get_calendar_event、check_calendar_availability、get_task、list_reminders、read_note、list_documents、read_document、get_weather_forecast、get_weather_alerts、search_places、get_route_options、get_commute_context、get_travel_preferences | 只读；天气位置能力由业务端提供，不假定服务器拥有设备位置或Apple客户端能力 |
| PA写入 | create_calendar_event、update_calendar_event、create_task、update_task、complete_task、create_reminder、create_note、update_note | 业务写入；对象与权限由PA再次核验 |
| PA高风险 | delete_calendar_event | 高风险删除；明确批准及重复处理 |

PA提醒的未来触发/通知由PA服务执行，不保持Agent循环到提醒时间；正式笔记属于PA，不替换为NexusPilot Task Note或长期Memory。

### 实施顺序与验收

1. 先做App身份和静态远程只读工具：扩展catalog/schema、服务端执行上下文、Remote Adapter及现有dispatcher，
   用本地模拟HTTP服务和现有模型替身验证真实HTTP协议。静态定义不代表业务方真实API已接通。
2. 业务方提供接口后再真实联调：前三个Retail/PA工具、认证、用户映射、请求响应Schema、分页/错误、取消能力。
   实际模型调用需当次授权；本次未调用模型、未启动业务模拟服务。
3. 最后写入/确认/结果查询：依赖业务幂等和状态查询，及持久批准/恢复；不先放开订单、购物车或日程写入。
4. Python/Shell为另一个可独立验收工作项，接现有执行器、DB归属和MinIO产物；不作为远程只读前置，不重新建沙箱。

必要测试逐项覆盖提示词的13项：Retail允许读取；跨App拒绝；两个用户身份正确；模型伪造用户拒绝；
非法参数不发HTTP；已加载版本不符拒绝；结果进入原Agent历史；超时状态准确；写入超时不重发；
取消后不发后续请求；超大结果拒绝/业务分页；SSE与持久状态一致；凭据不进入模型/结果/普通日志。
另验证旧内置工具兼容、工具撤销、名称映射冲突和对象结果恢复。这些为实现时必要验证，不在规划阶段额外执行安全扫描或哈希测试。
写入相关用例先验证未开放时拒绝，确认实现后再验证实际状态流；不得将拒绝用例当成业务写入验收。

涉及模块：tool_catalog、agent_file_tool_service的公共执行部分、新Remote Adapter、identity服务和迁移、Run创建/查询授权、
现有Tool Call正文保存及事件、general Agent调用方；必要时快速回复共享调用方兼容。前端和业务App代码不在首批范围。
待业务方明确：稳定服务地址及认证方式、external_user_id语义、Agent授权、资源范围、API Schema与分页、
请求ID/幂等保留期、超时后查询、速率限制、版本兼容；未提供前只完成平台模拟验收，不编造正式接口。

## 原有工具目标

- 要实现的结果：Agent 能发现并连续调用工具、根据失败修正操作、提交有依据的结果；需要新逻辑时能在获准环境创建、验证并使用任务工具。
- 要实现的结果：模型只能调用注册工具；工具输入由明确 Schema 校验；文件、命令和 Git 操作只能发生在绑定的隔离 Workspace 内。
- 要实现的结果：超时、取消、输出过大、路径越界、权限拒绝、进程异常和结果保存失败都有稳定错误和审计事实。
- 本文统一规划模型工具循环、工具发现、代码组合、生成工具、批准交互和外部工具接入；按下面工作项分别验收，不把尚未开始的能力标为可用。通用队列/Worker机制引用阶段10，不重复设计；第一项本地交付不开放网络、外部写入、运行时安装或自动全平台发布。
- 明确不处理：把任意 Shell 字符串、宿主机目录、环境变量或 Docker Socket 直接暴露给模型。

## 通用 Agent 工具循环目标设计

**当前验收标准（用户确认，2026-10-23）：** 验收业务逻辑，不以模型答案的事实正确率作为本次后端交付条件。
平台须正确传递用户目标、工具结果和原文，执行权限/字段/引用归属检查，按固定审核策略处理模型决定，
如实保存失败、修正、取消、最终结果及用量并支持结果读取。Reviewer的supported是模型判断，不是真值。
答案和审核的语义偏差保留为观察记录，但不为此追加提示词、后端改写、付费重试或新增内容评估任务。
费用修复和额外哈希检查不在本次范围；Python/Shell接入、跨进程续跑仍按此前约定后置。

**状态：进行中（2026-10-23）。** 后端循环、三种审核策略、逐单元来源、修正与统计已有实现及真实Strata/MySQL/MinIO证据。任务笔记、任务内显式草稿续接、最终保存、取消及浏览器恢复已验证；真实登录资源隔离检查通过。Web已于2026-10-20通过必要请求适配使用新定义，未新增样式/文案，未部署。阅读范围持久计划与候选Task输入覆盖固定汇总已通过确定性测试和真实组合验收，详见下列工作项。旧固定工作流、worker_evidence.v2和JSON修正继续兼容；角色职责由[阶段3](phase-3-agent-workflow-plan.md#可组合节点职责与审核策略)维护。整个工具阶段仍包含尚未实现的后续能力，不等同于本次通用Agent交付范围。

### 首批实现与调用方式（2026-10-19）

原修改和统一规划已提交为 00fe580；新工作位于 codex/general-agent-tool-loop。首批开放已有授权只读文件工具；后续增加仅限当前 Task 的笔记保存/读取（下节），不是外部文件写入。不接 Shell/Python、联网或自主创建工具。

现有 POST /api/v1/runs/{run_id}/agent-workflows 显式接受：

- workflow_name = general_agent
- workflow_version = 1.0.0
- execution_profile = general_tools_v1
- review_policy = always / on_verification_failure / never
- idempotency_key、stream 和实际已登记模型的 role_bindings 沿用原接口。
- partial_response_policy = stop（默认）或 continue_once；仅新general_agent接受后者。
  它授权每个Task在原期限内最多一次从已保存的中断纯文本继续，不是工具调用轮数限制。

必须提供 controller 模型绑定，非 never 时还需 reviewer 绑定。Controller 绑定在此表示主 Agent 的模型，不表示已调用独立规划节点。旧 model_only 版本和默认请求不变；附件自动启用旧工具配置的逻辑不覆盖新定义。运行从持久请求恢复固定配置，不接受途中改审核策略。

实际流程：主 Agent 普通正文/原生工具循环 → 后端候选记录 → 按策略审核或修正 → 保存正文及限制 → 完成记录。最终保存没有额外模型调用，也不要求模型包装复杂 JSON。Reviewer 提交小批 decisions：每项只有 unit_id、verdict（supported、revise、unconfirmed）、feedback 和短 source_aliases；新增原生submit_review工具，纯JSON正文继续兼容，不要求Provider JSON模式。每次最多6个单元是请求大小控制，不是工作流调用总数限制；所有批次共用同一Reviewer时间期限。每个批次最多一次格式/引用修正，保留已校验决定，仅重发不合格单元。内容修正回到原Agent，保留工具消息、加载版本、无进展检测及原截止时间；修订后按原策略重新审核。原生提交的实测状态及混合调用规则见下节。

- always：每版候选的全部段落/条目/代码单元均审核。on_verification_failure：未知来源编号、读取后完全缺少引用、部分段落无引用等问题触发审核。部分段落缺引用只要求 Reviewer 判断是否需要依据，不把一般建议强制补成文件结论；未知编号等真实引用错误不能被 Reviewer 批准。never：不调用 Reviewer，但引用错误仍须修正。权限撤销、损坏对象和快照不符直接失败，不能由审核批准。
- 后端为成功读取结果分配 [S1] 等运行内编号，保存真实调用、文件、原件/解析哈希及块范围。新候选正文版本为 general_candidate.v2，历史 general_candidate.v1 仍可读但不补造分段；审核输出类型仍为 general_review。Reviewer 获得被引用原文、候选段落、工具返回范围和解析限制，并可补读；补读原文随反馈返回主 Agent。每次调用前核查共享来源权限，交付前重新核对引用。
- supported 是审核模型的判断，不是确定性真值；unconfirmed 可以带明确的未确认说明交付。非法格式、引用持续无效、重复无进展及取消不能冒充成功。v2 已加入后端段落/条目位置和短引用关联；代码示例不当引用，未引用段落不自动继承附近来源。unit_id 仅在当前候选节点内有效，偏移按 Unicode 码点而非字节或 JS UTF-16 计数；读取时校验原文位置、不重叠和内容没有遗漏。
- v2 同时按 file_id/原件哈希/解析哈希/parser_version 保存去重的实际返回块、总块数、未返回数量及解析警告。搜索范围不计为返回范围，工具返回不等于所有内容进入模型当前输入，更不等于已理解。未被任何工具返回的文件不在该候选集合内，不能据此宣称完成所有附件。逐单元审核及条件触发已有代码、确定性测试和真实 Strata 成功样本；实际请求的原生文件工具及后端单独传入的原文集合已有输入清单（见阶段2）。执行中可查询任务已返回/未返回范围及实际请求分页统计，候选固定请求集合和执行观察快照也已实现，见下方对应工作项；全任务完整覆盖结论与跨进程续跑仍不能由这些记录推断。任务笔记不能替代这些范围事实。
- general_review.v2 由后端关联 candidate_node_id、保存全部有效单元决定及真实短来源映射，并计算总体处理方式：有 revise 则修正，否则有 unconfirmed 则带限制交付，全部 supported 才将总体决定标为 supported。缺少/重复/其他单元编号、未知来源及不一致总体结论拒绝。历史 v1 整篇审核仍可读，不伪造逐项决定。模型说明内容是否支持，程序校验来源真实性，两者不能互相替代。
- Reviewer 实际输入只列出本批单元编号/类型/正文/短来源，同时保留完整候选正文以理解上下文；不重复提供其他批次编号或平台 citation_status，避免与模型决定混淆。运行内正常模型请求序号连续，批次修正有独立请求 key；output_repair 事件以节点+批次计数，不把同一节点的多个修正合为一次。真实样本仍需每批一次格式修正，开销和失败记录见验收文档。
- 原 claim-sources 查询支持新单元，按 candidate_node_id/unit_id 查实际持久引用，再重查权限/快照；不接受客户端提供任意引用。旧查询不变。Web 仅增加类型/数据适配，最新候选与旧审核不得串配，复用既有组件/标签；没有改样式、布局或默认运行定义。
- 内容修正用 workflow_round 和 refinement 事件统计；格式修正用 output_repair 事件及实际 Attempt 统计。工具调用不是业务轮次。新流程不继承旧“两轮”限制，max_model_calls=0 仍表示无调用计数上限；现有节点数、运行/角色时间、窗口、工具批量及正文保存限制继续适用。旧 max_workflow_rounds 字段只作用于旧流程。
- 复用 Run、Task、Workflow、Node、Attempt、ModelToolCall 和事件表。正文、来源映射使用已有 ConversationBodySession、body_ref_json 和 MinIO 路径规则；无新增 SQL 表、迁移、桶或旧对象改写。新结果需由支持新类型的 API 代码读取，不能交给旧 API 解析。
- 不创建虚构的 Agent Run/Handoff/Evaluation。当前主 Agent 可按需调用已配置的 Planner/Researcher，创建实际子任务、Agent Run与v3 Handoff，详见下节；不递归委派。SSE 观察断开不取消执行；显式停止和迟到用量沿用既有规则。终态结果可查询，重复请求不会重新调用模型；没有跨进程续跑。

实现入口为 features/agent_runtime/services/general_agent_orchestrator.py。为控制修改范围，仅继承旧协调器的持久化/记账辅助方法，不调用其固定 execute 流程。快速回复独立循环本批未合并，公共 Gateway、文件执行及历史投影继续共用。

v2 组装由 general_candidate_service.py 完成，不新增模型调用。新候选/审核的 MinIO 节点正文上限为 1 MiB（对象正文服务已有 16 MiB 上限）；旧节点仍为 64 KiB。原因是后端补充原文位置及来源范围后，合法的长中文正文不能因元数据使旧 64 KiB 限制溢出；12,000 字符中文测试先复现失败再修复。此限制是保存记录大小，不是模型 Token 上限。没有 SQL 新表、迁移或历史对象改写。

首批确定性测试位于 apps/api/tests/test_general_agent.py 和 test_workflow_execution_tasks.py，覆盖正文、三策略、修正统计、文件读取/补读、对象恢复/续聊、撤权、跨用户拒绝、观察断开、取消和迟到用量。使用 SQLite、测试对象存储及脚本化 Provider。后续 v2 另有 test_general_candidate.py；真实 MySQL/MinIO、Strata 和浏览器进展见[本地验收记录](general-agent-strata-verification-20261019.md)，不以离线通过宣布部署可用。

本批验证记录（2026-10-19，未部署、未调用真实模型）：

- 测试先行：新定义初始 6 个 API 用例因旧 Schema 拒绝请求而失败。后续测试又发现审核格式修正丢候选上下文、公开节点类型仍把业务轮次限制为 2，以及节点额度耗尽时先保存最终回答的问题；均先观察失败，再修改实现并通过对应测试。
- 相关回归 181 通过：general_agent、workflow_execution_tasks、agent_workflows、agent_file_tools、agent_tool_discovery、worker_evidence、conversation_body_storage、tool_context、agent_output_repair、evidence_output_repair、targeted_file_reads。命令为根目录 PYTHONPATH=apps/api/src:packages/models/src，使用 apps/api/.venv/bin/python -m pytest -q 加这些 apps/api/tests/test_*.py 文件。
- 全后端命令：同一 PYTHONPATH 下执行 apps/api/.venv/bin/python -m pytest -q apps/api/tests --tb=short。结果 819 通过、1 失败、32 跳过，耗时 139.80 秒。首次沙箱内的 10 项 Unix socket 权限失败在获准本地 socket 权限后消失；Office/PDF 专项重跑 24 通过、2 跳过。跳过项是现有条件测试，不能计为通过。
- 唯一全量失败是 test_parsed_file_context.py:280：先收到整份读取的 range 错误，再对同一 Run 请求局部范围时得到 409（Run 已执行/结束），测试期望 200。在只读导出的 00fe580 原提交上独立复现相同错误，当前树单独重跑也相同；没有为本批降低断言或修改无关状态逻辑。
- 全量检查后增加了“最终答案与完成记录必须同时有剩余节点额度”的防护。最新命令 apps/api/.venv/bin/python -m pytest -q apps/api/tests/test_general_agent.py apps/api/tests/test_workflow_execution_tasks.py：30 通过（含新定义 19 项与旧/新生命周期 11 项），耗时 7.51 秒。不将前述全量结果称为包含这一最后新增用例。
- 模型适配器：PYTHONPATH=packages/models/src apps/api/.venv/bin/python -m pytest -q -o asyncio_mode=auto packages/models/tests，127 通过。首次未指定 asyncio_mode 的命令不能执行异步用例，已使用正确配置重跑，未改变测试标准。
- Ruff 检查 Agent Runtime 和这两个修改的测试文件通过；git diff --check 通过。测试生成的旧跨用户审计文件已恢复原样，不用新随机 ID 覆盖历史证据。

因此首批后端实现及针对性离线验证已完成，但全库仍有上述既有失败，不能宣布整项完成。2026-10-19 用户已授权使用本地 Strata/MySQL/MinIO 持续联调并继续完整后端实现，每批通过后更新规划并提交；不使用 DeepSeek、不部署，前端仅做必要 API 对接，禁止样式/文案改动。当前已提交 376a7d4，真实验证按[本地验收记录](general-agent-strata-verification-20261019.md)维护，未验证项不算完成。

### 用户结果与当前证据

同一个 Agent 能根据用户目标选择检索、连续阅读、计算、写文件、验证或委派，不为每种任务单独建立一条必经节点链。先实现已有授权只读工具上的连续任务，再接通用执行器；不以本规划自动开放命令、网络或写操作。

默认兼容入口仍有两种文件工具循环，旧 Agent 外层依次规划、分派、交接、验证、审核和汇总，并要求复杂节点 JSON；首批新方式仅显式启用。2026-10-18 Strata 完整 PDF 联调在旧 Worker 首次输出及一次修正后失败；7 次调用的原始 SSE 独立拼接、适配器与 MinIO 正文一致，最后修正是正文中间 JSON 非法而非保存丢字。说明必须减少业务内容与平台记录格式的耦合；不能推断长上下文是唯一原因或所有模型均不可靠。完整证据见[联调记录](strata-long-files-verification-20261018.md#完整-agent-工作流逐调用-sse-与保存结果对照)。

### 执行流程与职责

1. 后端固定用户目标、Run、允许来源、工具版本、模型配置、审核策略及明确资源限制；创建可持久恢复的执行记录。不默认要求先生成完整任务图。
2. 模型读取目标、必要历史和工具说明，输出普通文本、完整工具调用，或两者组合。完整参数到达并通过校验前不执行工具。
3. 后端保存调用意图，检查归属、权限、参数、版本与副作用；执行工具并保存原始结果，再用对应调用 ID 返回结果。平台生成身份、状态、引用、耗时和用量，不让模型重写执行档案。
4. 同一个 Agent 根据实际结果继续搜索、阅读、计算、修改计划或请求协助。普通步骤不切换角色，不强制 Handoff。工具失败是可识别的结果，不应变成空成功；未知副作用和权限拒绝不能换工具绕过。
5. 无工具调用的普通文本是候选答案，不要求包装复杂业务 JSON。后端根据已固定审核策略决定直接交付、进入审核、要求局部修正或等待必要信息；不能从模型口头“审核通过”设置终态。
6. 必须审核时调用 Reviewer 能力；审核意见返回原 Agent 或 Controller 形成内容修正，再由同一循环执行。是否委派、如何拆分由任务需要决定，授权、审核条件和已选策略不可由模型更改。
7. 保存实际最终正文、产物、来源和终态。取消后不继续汇总；观察断开不等于取消，跨进程恢复依赖阶段10。用户输入/批准的等待与恢复接口尚未实现时，不宣称可恢复暂停，返回明确的等待原因。

快速回复与 Agent 最终共用工具执行、历史投影、取消和记账机制，但保留两个产品入口及历史 API。快速回复不因上传附件偷偷升级为多 Agent；通用 Agent 可按任务规划/委派并执行用户选择的审核策略。合并实现不意味着改变现有默认权限或把两种模式合为一个按钮。

### 工具集、发现和扩展

工具按能力组织：材料目录/搜索/读取、任务笔记和计划、受控计算/文件操作、结果验证、按需委派与审核。这里是目标分类，不是新增可调用工具名。首批复用现有五个附件工具和目录加载规则，后续工具参数、版本及作用域仍由注册定义生成；不同时注入所有工具 Schema。

缺少能力时沿用既有顺序：查已加载能力 → 搜索获准目录 → 读取固定版本定义并加载 → 判断是否可在当前沙箱组合 → 提议任务级工具及测试。不存在工具或依赖时明确告知；模型写出工具名称不等于已经注册。任务工具仅在代码组合、隔离、归属和验证完成后启用，不因 Agent 自主性跳过批准。pip 继续只用于受信镜像构建；MCP、Git、外部联网和共享发布仍按原后续范围处理。

### 工作上下文与持久记录

- 原始会话、工具正文、产物及完整文件解析保存在 MinIO，MySQL 保存结构化事实和对象引用；模型当前输入是有预算的投影，不等于全部会话记录。阶段2定义每次实际请求的保存和来源关联。
- 连续工具工作保留同一个 Agent 的必要消息与工具结果；只有明确委派才创建独立上下文。Handoff 不是下游唯一材料，不把总结当作已经看过原文。Reviewer 审核具体结论时必须获得关联原文和必要上下文，并能补读其他允许来源。
- 复用现有历史正文移出及引用保留机制。新任务笔记/检查点需持久、可追溯，保留目标、未解决问题、文件快照、执行结果及重新读取入口；这是任务内工作记录，不恢复已暂停的跨会话 Memory 产品。
- 不默认整份文件注入，也不禁止在明确需要且能装入预算时读取全部内容。目标检索与通读是同一循环的策略，不新增固定阅读角色流水线。用户要求通读时记录约定的解析范围，区分“工具返回”“进入模型输入”“模型提交分析”；未读、截断、解析遗漏不得显示已通读。连续读到新范围不应被当作无进展，必要补读也不应仅因参数重复就被禁止；现有重复阈值需按任务状态复查。
- 全文放不下时模型可分段读取、记录笔记、跨章节回查；后端提供覆盖事实，不保证模型理解正确。搜索零结果不代表全文不存在；只审核已有结论不代表检查了遗漏。用户要求全文审核时另记录实际审核范围。

#### 当前任务笔记工具（2026-10-19）

代码与确定性测试已完成；真实 Strata 本批首次请求 HTTP 502。随后按用户授权改用 DeepSeek，修复上游未返回思考字段时的本地续接误拒绝后，读取28块、保存/读回笔记及最终回答通过，12.470秒、5次模型请求。包含一次来源格式修正，未证明 Reviewer 内容纠错通过。
这不是阶段2旧 L0 检查点的自动接入，也不是跨进程续跑。具体执行记录见[本地验证文档](general-agent-strata-verification-20261019.md#任务内笔记与真实请求失败记录)。

2026-10-23当前验收：Strata在never策略下搜索、定点读取20块、保存并读回笔记后完成最终回答；
43.462秒、5次请求、35,749 Token，浏览器刷新恢复通过。此前同条件末次连接失败记录保留，
不能据一次成功承诺供应商连接稳定；详见本地验证文档“Strata笔记完整交付复验”。

- `save_task_note`、`read_task_note` 在新 general_tools_v1 中初始加载；`list_task_notes` 通过现有目录发现和固定版本加载。
  旧 Agent 与快速回复的工具目录不变。工具仅新增任务内写入权限 `task_notes`；保存操作的风险记录为 `task_write`，不冒充只读。
- 保存参数只有笔记正文、未解决事项、后续行动及短来源编号；模型不能提供用户/Run/Task、存储键、正式状态或费用。
  每次保存产生独立不可变 `task_note.v1`，note_id 使用成功保存的 Tool Call ID；修正写新记录，不能覆盖旧笔记。
- 复用 `llm_tool_calls` 的输入/结果对象化机制：正文和展开后的来源位于 MinIO，SQL 只有调用事实及 body_ref_json。
  保存结果提交前不返回 note_id；没有第二次 Artifact 写入、双份当前指针或新增数据库表。
- 读取/列表使用当前 Attempt 的 Task 和 Run 筛选。其他 Task（包括另一个 Reviewer）不能凭 ID 读取；未知/越权同样拒绝。
  列表只返回有界 ID/时间，正文按指定 note_id 读取。Task 已完成或请求取消后，直接工具调用也拒绝新增笔记。
- 来源编号由服务端解析为已有文件读取记录，并复核权限、文件/解析快照及块范围；每次读回及再次发送历史之前重新校验。
  笔记固定 `content_verified=false`，引用有效不代表笔记内容正确，不能替代原文或自动升级为 Handoff/审核结论。
- 当前仍保留工具调用原始参数和结果，未实现对旧笔记正文的专门历史裁剪；新循环执行检查点见下节。
  笔记容量限制是单条工具输入/结果大小控制，不是模型调用轮数限制；现有无进展检测、取消、任务期限保持生效。

#### 通用循环执行观察快照（2026-10-20）

2026-10-24扩展：独立Worker另存`agent_loop_resume.v1`用于主Agent/Reviewer工具循环恢复，
不改变下面观察快照的含义。连续消息、来源编号、工具批次、审核批次及私有续接引用保存在
MinIO；SQL仅登记对象和执行归属。三种审核策略保留，已完成模型/工具结果按原身份复用，
未知结果不重发。独立进程、真实MySQL/MinIO与浏览器限定恢复/取消验证已通过；详细范围和
未支持的节点间窗口统一见[阶段10恢复记录](phase-10-rabbitmq-task-execution-plan.md#工具循环中途恢复与真实本地联合验证2026-10-24)。

- 新循环在实际模型响应返回后、每个工具结果提交后保存 `task_execution_checkpoint.v1`。
  快照包含Task目标、当前Attempt ID/状态、已产生工具记录ID、笔记ID、当次可用工具版本和前一快照引用。
  原始模型输入/输出、来源与未解决事项仍从这些持久请求/工具/笔记引用读取，不复制私有推理。
- 复用 `llm_memory_snapshot_objects` 的归属/哈希/URI登记和既有MinIO JSON/Markdown上传验证协议，
  memory_layer使用task_execution以区别旧L0及跨会话Memory；不新增表、不修改旧800-token检查点格式。
  快照正文限1MiB，SQL只登记结构化信息和对象引用，不把Task正文或模型正文写进登记字段。
- 持Task行锁分配快照版本，同一Attempt/阶段/工具集合的重复保存复用原对象；相同身份内容不同明确拒绝。
  工具所属Task/Run必须匹配；读回验证登记哈希及格式和归属。上传/校验失败不登记成功，不继续新模型调用。
  与既有快照协议一样，SQL提交失败可能留下未登记对象，未擅自启用暂停的孤儿清理功能。
- 当前只提供内部保存/读回，尚无公开恢复接口或自动跨进程执行；取消后不因存在快照自动重发副作用。
  快照链可以定位固定的历史Attempt。候选结果已另存不可变输入集合供审核分页查询，见下方“审核目标与固定请求集合”；恢复时按执行观察快照查询完整输入集合仍未完成。
  正常、工具返回、幂等重复、作用域拒绝、对象损坏与上传哈希失败测试通过；真实MySQL/MinIO并发和进程恢复不能由这些测试代替。
  后续真实Strata运行已核对28个对象的哈希、Task版本链及Attempt归属；供应商等待到任务期限后未生成最终答案。
  已补父期限中断子请求的未知结果映射回归，详情见本地验收记录；并发竞争及自动续跑仍未验收。

#### 流式生成进度、中断结果保存与续接（2026-10-20）

页面恢复与工具循环恢复分开：浏览器只能读取已保存的公开进度和回答片段（Phase 2/3/4），
不得重放模型请求、工具执行或平台回调。工具参数、工具返回和私有续接状态不属于回答草稿。

**状态：进行中。** 已实现中断时保存及生成中分批保存规范化正文、工具参数片段、进度时间和已知用量，离线回归及本地Strata/MySQL/MinIO在途保存、停止样本通过；完整委派审核仍有任务到期和流读取失败样本，不能计为工作流通过。四类现有SSE协议的结束信号已增加离线验证；新增信号的真实保存验证及受控续接策略尚未完成。本项属于通用循环的长任务处理，不新增阶段，不改变原节点职责和三种审核策略。模型适配与保存由阶段2负责，任务状态与续接决定由阶段3负责，本节维护共同规则。

问题核查时：Strata 的 `generate()` 内部使用 SSE，但只在收到 COMPLETED 时返回结果。生成中的正文与工具参数在适配器内存中；任务期限引发取消时，旧路径只记录结果未知，没有保存这些部分内容。现有执行观察快照在模型返回后或工具提交后保存，不能替代生成中的记录。第7次请求的只读证据见[本地核查记录](general-agent-strata-verification-20261019.md#第7次请求中断后的只读核查2026-10-20)。不能从超时推断输出 Token 很多，也不能从没有响应对象推断上游没有生成。

当前首步实现：共享 SSE 包装器保留未完成正文及工具片段，取消仍抛出原 `CancelledError`，保证 Python 3.11 的任务期限转换不变。模型服务将中断记录保存到 MinIO，复用 Attempt 的响应对象引用与用量字段；对象内使用 `model_stream_progress.v1`，记录文本长度/哈希、首个与最近输出、首个正文时间、推理字符数（无推理正文）、最新供应商用量和 `response_complete=false`。取消保留 `outcome_unknown`，单请求超时保留 `timed_out`，不估算最终费用、不创建成功工具调用、不自动续接。存储失败时 URI 为空但已知用量仍保留。没有新增表或迁移。原始 SSE 结束信号仍待完成；本地在途保存和取消真实验证见本节状态，不等于完整工作流交付。

分批保存已接入：每2秒检查实际收到的事件，内容未变化不写入；即使上游不再发事件也会保存尚未保存的片段。独立 SQL 会话更新同一 Attempt 的私有 `stream-progress.json` 引用，仅允许 STARTED 状态写入；最终响应使用另一对象，不会被迟到进度覆盖。单次保存本地期限5秒；最大计划未保存窗口为2秒加实际写入延迟，服务不可用/进程崩溃时不保证零丢失。保存失败中止在途调用并报告保存错误；停止时结束后台写入任务，只保护终态保存免受 ASGI 重复取消，不保护模型继续运行。该观察对象不是允许自动续跑的检查点。

Chat Completions SSE增加私有`protocol_evidence`：分别记录已观察的finish_reason和
done_marker_received，不新增公共SSE事件或数据库字段。仅保存固定允许的结束原因，
其他非空值写为unknown，不复制任意上游文本；缺少该对象的历史记录表示未记录，不能推断为没收到。
这是`model_stream_progress.v1`的可选附加对象，旧字段与读法保持不变。
同一请求对象复用时清空协议观察，已保存快照不随之后调用变化。收到finish_reason后断流仍失败；
收到DONE但缺少有效finish_reason仍失败。协议观察不是完成许可，response_complete仍为false。
已用离线实际SSE解码验证；真实Strata新增观察仍待验收，不自动重放失败请求。
其余现有适配器也已记录各自结束事实：Responses记录固定允许的terminal_event；
Messages分别记录stop_reason和message_stop_received；GenerateContent记录finish_reason。
未观察的字段为null/false，未知原因值为unknown；仍不保存任意上游字符串。
这些记录不改变原有完成/失败处理，收到终态事件后读流失败也不会在本次修改中自动转为成功。
2026-10-23已完成一类窄范围处理：Chat Completions适配器收到正常finish_reason与DONE后，
仅连接关闭阶段的HTTP异常不再丢弃已收响应。共享Transport保存stream_close_error及异常类名，
适配器仍执行正文、工具参数及结构化输出校验，通过后才返回ModelResponse。
快速回复和Agent使用相同适配器，不重发请求，不修改任务终态检查。
取消、读流异常、缺失结束信号、截断输出及非法工具参数不转换成功。
其他协议未启用此关闭错误恢复条件；存储阶段中断仍未实现恢复。
这不是对上次Strata零事件network_error的修复，也不宣称真实供应商已复现关闭阶段故障。

2026-10-23受控纯文本续接已接入新Agent，确定性测试通过；真实Strata注入中断后保存42字符、
续接、原生审核及最终保存/浏览器刷新恢复通过。但最终正文有未被Reviewer纠正的材料外解释，
按用户最新标准，该样本业务流程通过，内容准确性不作为本次阻塞项；原始观察保留，详见[真实续接记录](general-agent-strata-verification-20261019.md#真实strata草稿续接2026-10-23执行通过但内容有误)。
下列是当前运行规则，不保证模型判断正确：

- 创建请求须显式指定partial_response_policy=continue_once，固定保存到既有request_json；
  缺省stop不改变旧调用和历史请求身份，旧工作流拒绝启用，不修改前端默认行为。
- 只处理network_error/timeout且已持久化的失败Attempt，按本Run/Task/节点/请求轮次精确查找。
  MinIO中的model_stream_progress.v1必须有非空正文、response_complete=false且没有工具片段。
  只收到推理、零输出、对象未保存、取消、任务到期或第二次中断均不继续。
- 原失败Attempt、未知用量和已完成工具记录保留；草稿作为明确标注的未完成数据加入下一次实际请求，
  要求完整替代答案而不是盲目拼接后缀。原来源、工具历史、审核策略、调用预算和截止时间不变。
  每次实际调用仍写新Attempt，取消检查仍在下一次模型请求及工具前执行。
- 新事件agent.draft.continuation.requested只含源Attempt ID和字符数，不写正文或私有推理。
  没有新增表、迁移、桶或哈希检查；原正文继续保存在MinIO。
- 该实现不复活已终止Run，不自动重置期限，也不提供跨进程或任务到期后的恢复接口。
  任务到期后需要显式授权的恢复入口仍未实现。继续一次失败仍按原错误路径终止。

实施范围与处理要求：

1. 共享模型调用记录首个输出时间、最近有效输出时间、正文/工具参数接收长度、结束原因、结束标识、已收到的供应商用量及中断原因。持续新增正文/参数与没有有效输出分开记录；推理事件可记录进度但不复制私有推理正文。字符数或估算 Token 不作为供应商实际用量或费用。
2. 生成中按批次保存部分结果，避免每个 token 写对象；实现前明确批次频率、最大未保存窗口及保存失败行为。复用 MinIO 正文存储和现有 Attempt 归属/对象引用；MySQL 不保存回答全文。部分对象必须带未完成标记、接收位置及完整性校验，与已完成响应区分，重入保存不能产生重复业务结果。新增字段或对象格式在实现时显式版本化并测试旧记录兼容，不预先宣称无需迁移。
3. 中断时检查已收内容：完整响应且满足供应商协议结束条件的，核验后保存，避免仅因返回或保存阶段中断而重复调用；没有正常结束的正文只保存为未完成草稿，不直接提交最终答案、Handoff 或审核通过结果。只有推理片段不能作为正文；没有输出时保留未知事实。
4. 不完整工具参数不得执行；已完整且通过字段校验的参数也不能绕过任务终态、权限及停止检查。已提交工具结果保留，续接必须检查实际调用记录，不能重复执行已有副作用。不得自动补 JSON 并冒充原输出。
5. 续接使用已保存草稿、已完成工具记录及必要来源，明确截断位置和未完成事实，不从头盲目重发。仅在执行仍获授权、任务仍允许执行且剩余资源允许时进入下一步；整个任务期限到达后保存可恢复位置并停止，不偷偷重置期限或自动开启新请求。后续续接需显式授权或事先确认的任务策略；供应商是否已完成、是否计费仍未知时，必须保留该不确定性。
6. 用户明确停止始终优先：中断在途调用，保存已有内容，不自动续接。浏览器观察断开保持原有后台执行语义。取消之后到达的内容或用量只用于记录，不能把任务恢复成执行中。跨进程续跑继续后置，本项不承诺自动恢复。

实施位置：`packages/models` 的流式聚合/错误携带、`ModelResponseService` 的生成与中断保存、Agent 工具循环/执行服务的期限与续接判断，以及既有对象读写和记录接口。先核对共享接口再实现，不能只修 Strata 而让快速回复与 Agent 产生不同完成语义。

必需验收（以下为完整要求；首步离线通过范围见本节现状及[验证记录](general-agent-strata-verification-20261019.md#流式中断正文保存首步实现2026-10-20)，其余未执行）：

- 先增加可复现测试：持续输出后任务到期、长时间无输出、只有推理进度、缺结束标识、完整结果后保存阶段中断，分别保留正确完成程度和原因。
- 部分正文及用量可读回且长度/哈希一致；未知用量不补零；对象上传失败不显示已保存；旧对象兼容、跨用户读取拒绝。
- 截断工具参数不执行，已完成工具不重复执行；草稿续接不伪装成已完成回答，沿用来源和原审核策略。
- 用户停止后不新增模型或工具调用；任务总期限到达不自动重置；观察断开不误取消；迟到事件不改变取消终态。
- 获授权后做真实流式联调，分别记录首个/最近输出、接收长度、结束信号、耗时和已知/未知用量；模拟长输出通过不等于真实供应商验收。无需前端样式修改，不部署。

#### 持久阅读范围（2026-10-23）

代码及确定性测试已完成，真实Strata/MySQL/MinIO验收未执行。
新工具save_task_reading_plan/read_task_reading_plan通过既有目录发现后加载，仅general_tools_v1可用。
保存targets（最多10个不同附件），每项file_id、从0开始的start_block、可选block_count；
省略count表示到解析结果末尾，start=0且省略count表示整份已解析内容，不包括未提取页面或图片。
越界、空范围、重复文件拒绝，不悄悄缩小范围。

平台保存task_reading_plan.v1，plan_id使用实际Tool Call ID，固定文件原件/解析版本与[start,end)范围。
复用现有Tool Call对象化：正文在MinIO、SQL仅结构化调用记录和对象引用，无新增表、迁移或哈希计算。
计划不可变；更改范围须保存新计划，不能覆盖旧计划。模型不能指定用户或Task。
读回仅允许同Run/Task，重查文件权限、ready状态及已登记版本，计算该Task已实际返回的范围内块数。
输出包含解析告警和未提取页；all_target_blocks_returned不等于全文解析完整或模型理解正确。
目标文件产生新读取后可再次查询进度；无新读取的重复查询仍拒绝，写笔记不解除限制。
每次重用计划历史前同样重查权限。计划本身不读取原文进入模型输入，不自动改变审核策略。

#### 执行中的任务读取进度（2026-10-19）

本工作项已完成本地实现、确定性测试及用户授权的 DeepSeek/MySQL/MinIO 真实样本验证；不代表通用循环全部工作完成。

- 新增 `get_task_read_coverage@1.0.0`，仅在 general_tools_v1 的目录中发现/加载；不扩大旧工作流或快速回复的工具集。
  输入为 file_id、offset、limit；file_id 必须属于当前 Run 可访问的会话附件，模型不能提供 Task/用户身份。
- 从当前 Task/Run 已完成的原生文件读取/搜索结果去重统计；其他 Task（包括 Reviewer）的读取不计入。
  即使尚未读取任何块，也可查询附件并得到0；目录查询、笔记、搜索扫描范围不算原文已返回。
  重新核对文件归属、快照、解析哈希和实际原文块。损坏、删除或撤销访问不会退化为“未读”。
- 返回总解析块数、已返回/未返回数量、解析告警、未提取页，以及一页尚未返回的块ID、原始offset和可直接用于读取的参数。
  offset/limit 针对当前未读列表分页；读完后列表会改变，模型应使用返回的 block_id 定点读取，不能把该offset当原文offset。
  不返回原文正文，不自动把全文塞进模型输入。读取结果仍由既有 read_file_content 保存并分配短来源编号。
- `all_parsed_blocks_returned` 仅在非空解析结果全部实际返回后为true；空解析不算已读完，图片/未抽取页不因该值消失。
  `model_understanding_verified=false`；本工具不测量当前模型窗口或历史每次模型输入的覆盖率。
- 相同进度查询只有对应文件新增实际返回块才允许再次执行；没有新增内容的重复查询仍停止，不能借轮次变化无限轮询。
  工具结果复用 MySQL 结构化记录与 MinIO正文；读回历史时重查文件权限和当前Task归属，没有新增表或迁移。
- 真实样本：1,542块PDF，读取前0块；按返回位置只读取20块，读取后20块、未返回1,522块，然后交付答案。
  9.440秒、5次模型调用、输入27,463/输出691 Token；浏览器刷新恢复通过。详细记录见[本地验收](general-agent-strata-verification-20261019.md#执行中读取进度工具真实验证)。
- 后续状态：持久阅读范围、执行观察检查点及候选Task的固定输入覆盖汇总已实现；后两项新实现的真实组合验收见本地验证记录。本工具不替代这些不同统计。按需委派实现见下节。

#### 按需委派与原文交接（2026-10-19）

本工作项进行中：代码及本地确定性测试已完成，真实模型联调记录由本地验收文档维护。

2026-10-20 核对：真实委派和 Handoff 已执行，但多轮审核原文累积使主 Agent 输入超过本地字段长度，最终回答未生成。
现已改为每轮传入当前候选引用、本轮审核引用及本轮新增补读，保留全部历史来源和对象；三轮审核回归通过。
修复后 Strata 单轮审核委派流程已生成最终回答，运行中刷新自动更新及完成后刷新恢复通过；
没有触发内容修正，不能据此计为多轮修正真实验收。具体运行、用量和输入哈希核对见
[本地验收记录](general-agent-strata-verification-20261019.md#委派真实联调失败及审核原文累积修复2026-10-20-核对)。

- 主 Agent 只有在请求明确绑定 planner 或 researcher 时才获得 `delegate_task@1.0.0`；无绑定不提供工具。
  输入仅role、objective、选定的source_aliases，模型不能指定用户、Run、Task、Provider、模型或放宽审核策略。
  未配置角色、未知来源及额外身份字段返回明确工具失败，不调用子模型，不静默改用Controller绑定。
- 子任务具有真实parent_task_id、Task、Agent Run、Agent Turn和 `general_delegated_candidate` 节点。
  它获得用户总目标、受委派目标和显式来源原文，可调用已有文件/笔记/进度工具，但不能再次委派。
  每次调用使用该角色固定的模型配置，独立保留工具消息；不复制整个主 Agent 私有对话，也不共享私有任务笔记。
- 本版串行委派，现有最大并行数是允许上限而非必须并行。父任务暂停等待该次工具结果；子任务共用剩余父期限、工作流期限、取消和总用量规则。
  普通文件工具保持15秒/64KiB；delegate_task不再额外套文件读取期限，结果上限2MiB。节点正文仍按既有1MiB对象记录容量检查。
  通用候选及单元删除旧16,000字符限制以保留长子任务正文；2026-10-20 通用最终结果也按1MiB序列化节点容量检查，
  不再套旧Controller JSON和HTTP消息的16,000字符上限。旧模型生成和用户输入仍按原校验，历史记录保持可读；
  40,000字符中文答案的节点保存、消息读取及结果恢复测试通过，不宣称任意长度最终回答可用。
- 子模型只提交普通正文和短引用。后端生成候选单元及来源记录；无效引用返回原子任务继续修正，记录
  `agent.delegation.revision.requested`、子任务revision_count及全部实际Attempt用量，不冒充主工作流refinement或Reviewer审核。
- 新 `agent_handoff.v3` 复用既有Handoff表和MinIO快照，保存目标、实际候选节点ID及完整候选正文/单元/来源/范围。
  提交时必须与已完成的委派节点、Task、Agent Run和同一Workflow匹配，并重新核查来源；不能通过伪造JSON建立已完成交接。
  Handoff持久成功后才完成Task/Agent Run；失败或取消不生成主最终答案，迟到用量仍记录。旧v1/v2原样可读，不改历史对象或数据库表。
- 主 Agent收到Handoff ID、完整候选及被引用原文，仍须自行组织回答；主候选按原三种审核策略处理。
  实际子节点挂入主节点来源依赖，来源查询可回查子任务读取的原文；不把模型意见写进旧confirmed_facts或标为已验证真值。
- 必要前端API兼容只增加节点/事件类型及既有详情映射，复用“模型 Agent”等现有标签；未新增按钮、样式或文案。
- 已验证的确定性情况：正常/长正文交接、角色绑定、三策略、原文传递与查询、伪造交接拒绝、引用修正统计、
  交接存储失败、在子模型进行中断开/取消/关闭服务及迟到用量。真实模型补读和语义正确性不能由这些测试代替。
- 委派工具结果中的原文保存在完整effective_messages中；2026-10-20 新增独立
  `delegated_source_manifest.v1`，记录当前实际 Tool 消息中的Handoff、子任务、来源块及正文/块哈希。
  不把子模型候选摘要当原文，不改旧原生文件清单统计范围；重叠块按实际输入次数记录，不宣称唯一读取范围或模型理解。
  原文清单随每次请求保存至MinIO，SQL仍只存URI；历史缺少清单标为未知，可只读重建但不回写旧对象。
  三审核策略下父请求与保存清单一致的测试通过，上一轮真实Strata请求可重建出两次各28块委派原文；
  新清单实际保存已有无委派的真实取消请求验证；2026-10-20后续样本中5份主任务请求各含20块委派原文，保存清单重建一致。Handoff SQL正文为空且MinIO对象哈希通过；整次工作流最终超时，不能把此存储验收当作最终回答成功。
  任务级请求分页查询见下节；完整任务累计检查点及长交接历史管理仍待补齐。

#### 任务实际输入查询（2026-10-20）

2026-10-23新增固定集合汇总：候选Task提交时，在已有task_input_snapshot.v1的MinIO正文中
增加可选task_input_coverage，内部schema_version为task_input_coverage_summary.v1。
汇总仅涵盖本候选捕获的Task请求，不包括后来请求、其他Task或整个Workflow。
按已有文件版本/块标识去重，分别记录已知唯一块数、块出现次数及缺审计请求数；
存在未知请求时完整总量为null，已知子集单列。失败请求也记录其准备输入，不声称上游已收到。
分页结果附带同一固定汇总，不能跨页重复相加。读取汇总前检查所有涉及文件的权限，包括当前页之外的文件；
历史快照缺该字段返回null，不用当前记录补造旧汇总，不新增表、对象路径或哈希计算。
已有候选/Handoff引用不变，Reviewer首分页输入可直接获得该汇总；后续请求不会改变已保存快照。
确定性测试与真实Strata/MySQL/MinIO组合验收通过：Run 8690b3ac-3973-467d-acc0-f7750543ea6d中，计划进度从0/20到20/20，固定7次请求汇总20个唯一块、40次出现，分页和浏览器刷新后恢复通过。详见本地验证记录；不据此声明全文阅读或模型理解正确。

- 新增可按目录发现的 `get_task_input_coverage@1.0.0`，模型只能提交offset/limit；Task和Run由执行器提供。
  每页默认10、最多20个模型请求，读取该Task已有MinIO请求及三种输入清单，返回实际准备的文件快照、
  块出现次数、每请求去重块数量和集合哈希，不返回正文、私有推理或存储地址。
- 原生读取、委派原文、服务端补充原文分别重建并比较已保存清单，再按文件快照和完整块哈希去重。
  缺少历史清单如实标记未知，缺少effective_messages时数量为null；损坏清单明确失败，不转为空结果。
  Attempt状态单列，准备输入不等于供应商收到或模型理解。失败/取消请求不会自动排除或当作已成功发送。
- 查询和历史再次发送前重查文件归属、会话授权及ready状态，不能读取其他Task/Run；旧快照描述的是当时准备的输入，
  不声称当前文件版本相同。结果通过既有工具记录保存MySQL引用和MinIO正文，不新增表。
- 这是实时请求分页，不是自动全任务累计快照；新增请求可能改变页位置，调用方按attempt_id去重。
  真实Strata子任务已成功查询4个实际请求，每次20块交接原文且清单完整；整次委派因后续模型等待超时失败。

**2026-10-20审核目标与固定请求集合：已实现修复，离线验收通过；真实保存通过，Reviewer实际读取未通过。** Run `29e77b4b-57e5-4995-a5ee-fb739a10694d` 中，Reviewer使用自己Task的 `get_task_input_coverage` 结果，否定主任务“首个请求0块”的正确记录；这些请求属于不同Task，不能比较为同一记录。工具按当前Task返回的事实没有错，但原审核输入缺少可读取的被审对象固定引用，导致错误修正和继续审核。具体输出与Attempt角色核对见[本地验证](general-agent-strata-verification-20261019.md#分批保存后的strata真实联调2026-10-20)。

- 主任务和委派候选提交前，平台创建 `task_input_snapshot.v1`，保存固定Attempt ID、当时状态、私有请求对象引用与SHA256。复用已有快照登记表和MinIO JSON/Markdown协议，无迁移；MySQL不存正文。清单上限1MiB，超过明确失败，不静默丢请求。按候选节点幂等重取原快照，不让后来的请求改变历史集合。
- `GeneralCandidateOutput.input_snapshot` 为新增可选引用，Handoff保留它；旧候选和Handoff没有该字段时按None兼容比较，不修改原对象或幂等哈希。Reviewer输入包含主候选和本工作流已明确关联的候选快照，不能自行用任意Task ID扩大读取范围。
- 新工具 `read_task_input_snapshot` 按明确授予的snapshot_id分页，在有引用时自动加载。读取验证Run/用户/Task归属、快照及请求对象哈希、当前文件权限；返回被审Task ID、固定请求总数及捕获时状态，不返回原始提示词、正文、私有推理或存储URI。输入历史重用前再次检查快照归属/哈希及文件授权。
- 旧 `get_task_input_coverage` 保持当前Task动态分页语义，结果新增显式Run/Task ID。有审核目标的Reviewer调用此旧工具时返回 `review_requires_read_task_input_snapshot`，不得把自身数据冒充候选数据。找不到被审引用时明确报不可核对，不返回空集合让模型推断“该请求不存在”。
- 读取记录是平台执行证据，不用PDF的短来源编号证明调用次数；提供Task/Run归属和固定请求范围，不宣称这些记录证明模型已理解。
- 确定性回归覆盖主任务首轮0块、后续有原文而Reviewer自有请求带原文的场景；Reviewer误查自身会被拒绝，并可改读固定目标。覆盖后续更早排序请求不改变旧页面、重复保存不新增对象、缺少授予/错误Run/其他用户归属拒绝、原对象损坏、文件撤权、写入失败不调用Reviewer及旧Handoff兼容。相关177项通过；SQLite/内存对象存储不代替真实MySQL/MinIO/Strata验证，不以此前两轮流转记录替代修正正确性验收。
  全任务输入覆盖检查点与恢复时固定页集合仍未完成，不能将一页当作全任务完整覆盖。
- 后续真实Run `202c2ca8…` 已保存主/子候选固定集合并通过MySQL/MinIO原始请求哈希核对，
  449.962秒后交付答案且浏览器刷新恢复通过。但Reviewer虽然得到固定引用和读取工具，未调用该工具，
  仍以缺乏来源将输入统计标为unconfirmed；未触发内容修正。已在审核输入中加入 `candidate_input_evidence`：
  经同一个授权/哈希/文件访问检查函数读取的固定前10条请求统计，含Task、快照、请求总数及next_offset，
  不复制提示词/原文/私有推理。后续页仍由工具按需读取；不能把未调用工具等同于证据不存在。
  此摘要不自动批准候选，也不证明供应商收到或模型理解了输入。新版Strata已确认首分页进入真实请求，
  但后续审核在任务期限内未完成，无最终交付；还需区分此前工具查询与候选快照的观察时点，
  避免把之后新增的请求误判为之前统计错误。
  实际耗时、用量、答案缺陷及待验收项见[真实记录](general-agent-strata-verification-20261019.md#固定快照的真实保存与审核使用缺口2026-10-20)。

2026-10-20后续角色说明已修改，真实样本不再重复搜索，最终交付仍未通过：此前planner子任务重复执行了原始用户问题中要求父Agent进行的
“委派给planner”步骤，搜索目录失败后错误自报无法委派，尽管父任务已成功创建它。
现已传入服务端生成的execution_assignment（当前角色/任务、父任务、委派已启动、不可递归委派），
提示明确只执行objective，run_objective保留为理解父任务的背景；仍遵守用户约束，不重做父级调度。
非递归权限保持不变，不新增planner工具或放开递归；本次不再重复搜索不代表模型在所有场景必然遵守。
输入统计同时新增observation_kind与request_list_observed_at，区分实时查询页和候选完成时固定集合；
旧快照缺少时间返回null，不用读取时间替代历史时间。后续请求增多不使先前工具查询失效，
审核应核对相同Attempt及观察范围，不直接比较不同时点的总数。
具体观察见[首分页复验](general-agent-strata-verification-20261019.md#审核首分页的strata复验2026-10-20)。

#### 审核决定的原生工具提交（已完成本地业务验收）

2026-10-23当前结论：后续原生审核、来源传递及受控修正交付均已验证；下文按发生顺序保留失败与修复。
模型语义误判不再作为本次后端交付阻塞条件，仍检查后端是否传入正确原文、校验字段并按决定执行。

当前验收：`c53001e` 已完成239项相关离线回归。首次Strata真实联调完成附件读取、
委派/Handoff和候选生成，但审核请求流读取失败，未执行原生提交、没有最终答案；
不可把字段测试通过视为真实审核通过。耗时436.771秒，已知100,452 Token，
末次用量未知。存储与浏览器失败恢复通过，详见
[首次原生提交联调](general-agent-strata-verification-20261019.md#原生审核提交的首次-strata-联调2026-10-20)。
随后在`6dd063a`上独立验证“首部读取＋始终审核”：主Agent读取、Reviewer重读原文、
submit_review保存和最终回答成功，77.445秒/35,771 Token，浏览器刷新恢复通过。
该样本没有委派或内容修正，不能替代上述失败范围；详见
[原生审核成功样本](general-agent-strata-verification-20261019.md#原生审核的独立成功样本2026-10-20)。
完整委派复验随后completed，但出现“S1仅第1页、Reviewer却声称S1包含第3页摘要”的反证；
来源语义审核未通过，尚不能将该完成记录算作准确交付。具体见
[完整委派复验](general-agent-strata-verification-20261019.md#完整委派复验完成运行但来源核对未通过2026-10-20)。
同次笔记调用两次因来源编号格式失败；已补充受限字段错误反馈并通过68项离线回归，
权限/Schema要求不变，真实修正效果待验证。下一步检查来源在Handoff与审核输入中的传递，
不通过自动替换模型引用或后端拼接结论来伪造审核通过。

2026-10-22只读复核确认：实际planner请求中S1仍是第1页1–20行，新工具结果标为S2；
Reviewer初始original_sources.S1也仅为该20行，没有发现后端覆盖来源编号。
已修复一个独立的字段检查缺口：带文件引用的单元判为supported时，审核决定必须显式列出
与候选相同的source_aliases集合；空集合、替换或增加来源均进入原有一次有限字段修正。
若只有其他来源支持结论，应提交revise，让原Agent修改正文引用；unconfirmed及无文件引用说明
仍按原规则处理。原生submit_review及兼容JSON共用该检查，不修改历史记录、数据库结构或前端。
这是批准范围一致性，不是原文语义正确性证明；即使集合一致，模型仍可能误读，真实验收未完成。
2026-10-23相同完整场景已运行完成：6次Strata请求、206.542秒、64,004 Token；
Reviewer对引用单元显式提交S1，存储与浏览器恢复通过。但未发生内容修正，且仅仅读15行
将标题片段当作完整标题，仍不能宣称语义准确性和返工交付验收完成。详见
[批准规则复验](general-agent-strata-verification-20261019.md#来源批准规则的strata复验2026-10-23)。
同日尝试通过测试提示要求首稿故意写错后返工，但模型在一份回答中演示角色全过程，未形成所需
候选条件，已取消且验证没有后续调用；该样本不算内容返工通过。
后续返工验证需要独立验证入口的固定错误候选，明确标注测试种子，不篡改或冒充供应商响应；
审核与后续修改使用真实Strata，记录实际轮次和用量。该入口尚未实现，不作为产品功能发布。
验证组件已开始实现于`deployments/verification/refinement_seed.py`：独立本地模型名称、
真实原文前置检查及仅指定Run首轮controller的临时绑定，5项离线检查通过；
模型登记、独立运行器及真实持久化/Strata调用尚未完成，正常API不会启用该组件。
已补实际API的离线接入验证：种子读取/候选与后续审核、修正、再审核产生2轮、1次内容修正，
5条Attempt的模型来源及原始对象分别核对，相关29项回归通过。后续Provider仍为脚本化测试，
真实运行器与MySQL/MinIO/Strata验收没有因此完成。
独立运行器现已实现为`deployments/verification/check_seeded_refinement.py`，要求显式付费许可、
新报告及本地依赖；临时登记的验证模型退出后停用，已有启用记录拒绝抢占，种子与真实Strata
调用分开报告。生命周期与前置拒绝等10项离线检查通过；真实运行尚待执行，不作为产品接口。
随后真实验证已完成：2条本地种子＋4次Strata调用，2轮、1次内容修正、1次成功格式修正，
最终30学分答案保存并通过浏览器刷新恢复；测试模型已停用，记录保留。详见
[固定候选真实修正交付](general-agent-strata-verification-20261019.md#固定候选后的真实strata修正交付2026-10-23)。
此受控样本不代表自然首稿质量；Attempt费用未知而汇总显示0的问题已记录，用户要求不在本次修复。

角色说明修复后的Strata样本不再重复搜索planner工具，但Reviewer输出说明文字、Markdown代码块及
本批之外的决定，引起高成本格式修正，最终仍在期限内未完成。详见
[角色修复复验](general-agent-strata-verification-20261019.md#角色修复后的strata复验2026-10-20)。
不继续逐条增加提示词或延长期限来宣称解决；在现有通用工具循环内增加审核提交方式：

- 已新增仅Reviewer当前批次可用的 `submit_review` 工具（1.0.0）。模型仍作独立判断，
  只提交现有unit_id/verdict/feedback/source_aliases；后端提供本批允许的单元及来源，
  校验完整性、重复/未知单元、来源和字段，再组装既有general_review记录。
- 主Agent、子任务、快速回复不得加载该提交能力。Run/Task/候选/批次由后端绑定，
  模型不得指定另一候选或改变审核策略；模型口头声称“通过”不能替代有效提交。
- 复用现有模型原生工具调用及持久Tool Call结果，不开启供应商response_format，不增加供应商专用转换。
  有效提交保存成功后即可结束该批循环，不再请求模型重写一份正文JSON；保留原始请求、工具参数和实际用量，
  不伪造供应商正文或增加一次虚构模型请求。纯正文JSON继续作为旧调用方/模型的兼容方式。
- 参数不完整不得执行；字段不合法保存失败工具记录，复用现有一次格式修正及其事件/用量统计。
  当前该次修正使用兼容JSON正文且不提供工具；修正仍失败则明确失败，不循环批准。
  提交与其他工具混在同一响应时，在执行任何工具前拒绝并终止本次工作流，
  原始模型响应仍保留；没有执行“先保存笔记再批准”的隐含顺序。
  用户停止和任务期限优先；存储失败不得将提交当作成功，重读已有提交不能重复计费或产生重复审核记录。
- 三种审核策略、来源授权、逐单元结果及内容修正返回主Agent的职责不变。该工具仅改变提交载体，
  不把字段合法当成判断正确；不同时点统计的核对仍须以原查询记录为依据。
- 实施位置：GeneralAgentToolService的目录/执行、run_file_tool_loop的有效提交结束条件、
  GeneralAgentOrchestrator的批次结果处理及既有审核校验函数。优先复用表、MinIO正文存储与事件，
  历史general_review和Handoff不迁移、不改写，无前端样式/文案改动。
- 必需测试：有效提交不再追加模型调用；非法/未知/重复/缺少单元及来源拒绝并正确记录修正；
  跨角色/任务拒绝；取消、混合调用、保存失败、历史JSON路径兼容；三策略和真实修正统计不变。
  离线通过后再用Strata验证最终答案与浏览器恢复，分别记录耗时/用量，不提前宣布通过。

当前代码为每批生成单元ID枚举及决定数量约束，来源也按当前可用编号约束；服务端仍独立校验，
不能只信Schema或模型。执行时核查Task角色、Run、候选完成状态及运行中审核节点的候选关联。
通过工具提交的决定在已有Tool Call对象提交后被后端读取，不把它改写成供应商原始正文，
不虚构额外模型请求。原生/兼容路径共用既有逐单元校验和general_review.v2存储。
下一批审核的候选/单元ID指令放在上一批工具结果之后，不重复原文；
格式修正保留原有“历史在前、新修正要求在后”的消息顺序。
取消会传播并记录终态；保存失败不能交付答案。实现、离线测试及2026-10-20至23日
Strata原生提交、受控修正交付、草稿续接后审核的真实证据均见本地验收文档。

### 模型正文与后端结构化结果

工具调用参数和控制执行的小型决定继续严格校验；普通分析与最终答案允许自然语言。`response_format`/原生 Schema 只用于确需结构化且能力验证通过的操作，不作为通用 Agent 最终回复的全局要求。

证据任务中，后端从真实工具结果生成稳定的短来源编号；模型用正文及短引用表达依据，后端解析并展开为文件/原件哈希/解析快照、调用和块范围。编号作用域固定在 Run 及明确授权的委派链内，恢复不重新编号、跨 Run 不凭编号复用，访问时重新鉴权。编号映射及读取事实不能由模型生成或覆盖。

需要逐结论审核时，后端将正文段落/条目作为候选结论单元，保留原始正文和位置，不声称完成语义原子拆分。无引用、非法引用、混合断言分别标注，不用额外模型把整份正文重写为复杂 JSON，也不自动猜来源。正式 JSON 由后端类型构建；知识解释、代码产物等无文件来源的任务不被强行套入文件 claims 结构。

Reviewer 只提交结论标识、审核决定、必要理由和短来源等小型输出；可按批次处理，坏决定只修正对应部分。输出方式须在实施时用已登记模型验证并固定，不能将“支持 tool use”当作“小型审核格式必定正确”。结构无法识别不算通过。引用有效和结论获原文支持分开记录；内容修正不覆盖旧结论或旧审核版本。最终汇总输出自然语言，由后端保存，不再生成完整节点业务 JSON。

### 保留、调整与替换

| 现有实现 | 处理决定 | 实施注意 |
|---|---|---|
| Provider Registry、模型能力/端点、SSE、私有续接、Attempt 用量 | 保留 | API 兼容不等于能力通过；失败和取消的已知用量继续保存 |
| 私有文件、MinIO 正文、固定解析、来源授权、查询接口 | 保留 | 不重传全文，不改写历史原文，不默认改存储表 |
| 文件搜索/分页/定点读取、工具注册与发现 | 保留并复用 | 说明和结果应便于组合，后续按模型实际行为评估 |
| 两种模式各自的文件工具循环 | 调整为共用运行机制 | 模式入口、事件兼容、模型选择和显式自定义工具调用方责任保留 |
| 固定外层所有节点必经 | 新执行方式替换 | 旧版本继续按旧定义运行；新默认切换必须在验收后 |
| Worker/汇总必须生成复杂 JSON | 新执行方式替换 | 正文、短引用由后端构建正式结果，旧输出版本继续可读 |
| Controller、Worker、Handoff、验证器、Reviewer、汇总职责 | 保留为可组合能力 | 不把取消固定顺序误解成取消审核、来源检查或统计 |
| 旧两轮 refine 与格式修正政策 | 旧版本保留，新方式重新定义动作级修正 | 不直接移植为每个通用任务的固定轮次，不移除明确安全/成本约束 |
| 进程内运行、取消、事件回放 | 保留并接新循环 | 不声称跨进程可恢复；租约和恢复继续归阶段10 |
| 本地 Python/Shell 执行器 | 保留，后续接入 | 尚未成为聊天工具；权限、调用记录、Artifact 和隔离测试缺一不可 |

### 实施顺序与完成条件

以下是同一能力下的工作项，不新增 Phase 编号。2026-10-23本次通用Agent后端交付已完成：第1至4项的已授权文件工具循环、可组合角色、来源、持久任务记录和必要接口适配已实现并验收，证据见本地验收记录。自然语言理解准确率不作后端完成条件；计算/产物依赖第5项。第5项由用户明确后置，第6项是后续工具扩展，不因本次交付而启用。阶段7整体继续为进行中。

| 顺序 | 实施范围 | 必需验证 |
|---|---|---|
| 1. 固定新执行定义 | 在现有 Registry/运行记录中声明新策略版本、审核规则、事件和结果类型；具体版本号在实施时登记 | 旧配置不受影响，未知配置拒绝，运行中不能切换策略或模型绑定 |
| 2. 通用循环最小实现 | 复用 Gateway、文件工具、Context 与记账，先使一个 Agent 连续读取并交付正文；统一两种模式公共机制 | 无工具直接回答、多轮工具、批量结果关联、可恢复参数错误、私有续接、用量和在途取消 |
| 3. 后端结果与组合角色 | 短来源映射、候选结论、可选委派/Handoff、独立审核与内容修正 | 错引用/撤权/错误快照拒绝；审核看到原文；三种审核策略及旧 JSON 记录回放；全文遗漏不能被 claims 审核掩盖 |
| 4. 长任务上下文与产品呈现 | 工作记录、历史投影、原文重新读取、任务覆盖与运行事件；阶段4同步 | 定点问答、通读、跨章节矛盾、大工具结果、切换会话/刷新/取消；不以缩小上下文后结果丢失换成功 |
| 5. 通用执行器与可靠恢复 | 接已有 Python/Shell/产物，按阶段10接执行所有权与检查点 | 真容器权限隔离、真实 MySQL/MinIO、未知副作用不重发、恢复不重复计费/写入；之前只交付明确的进程内能力 |
| 6. 任务工具及外部来源 | 沿用本文自主创建、固定版本复用与 MCP/代码检索工作项 | 不能凭生成代码获授权；注册/测试/撤销/跨用户隔离成立 |

验收不规定唯一工具顺序。使用同一工具集测试局部检索、全文解释、跨文件比较、计算和产物（后两项待执行器接通）、错误恢复、审核返回修正、停止；评价最终结果与真实操作，而非“经过全部旧节点”。确定性测试先行，真实 MySQL/MinIO 与已授权 Provider 样例另记成功率、失败原因、耗时、模型/工具配置、输入输出及缓存 Token、未知费用。免费替身通过不能代替真实模型通过；真实付费验证和部署分别需要授权，不为凑成功重复调用。

迁移使用新执行策略/输出版本，不重写已执行迁移、旧 Run 或旧 Schema。新执行按创建时固定定义运行；停止新版本创建可回到旧版本入口，但在途运行不改版本，不回滚已发生外部调用。新版本验收前保持现有默认路径。禁止把旧节点结果自动翻译成新的“已审核”证据。

公开设计依据（2026-10-18 已查阅）：[Claude Agent SDK 循环](https://code.claude.com/docs/en/agent-sdk/agent-loop)、[Anthropic 上下文管理](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)、[Anthropic 会话/执行循环/沙箱分离](https://www.anthropic.com/engineering/managed-agents)、[OpenAI Agents](https://developers.openai.com/api/docs/guides/agents)、[AWS 模型驱动 Agent](https://aws.amazon.com/blogs/opensource/strands-agents-and-the-model-driven-approach/)。采用通用机制，不承诺复制其未公开实现或在任意模型上达到同等效果。

## 长文件读取与工具历史（2026-10-18）

状态：进行中。本地实现及确定性回归已完成；后续真实供应商验收发现待修复问题，未部署。

后续真实验证已执行，不能标为整体通过：见[Strata 两份长 PDF 联调记录](strata-long-files-verification-20261018.md)。快速回复搜索/分页及答案保存恢复通过，但误判第一份论文主题；Agent 因过期工具加载说明和 Worker 轮次安排，在最终轮仍请求分页而失败。正常请求未触发历史正文移出；该分支仅用真实记录离线复算验证，尚未验证 Strata 接收移出后的历史并完成回答。以上问题保留待修复，本次未部署。

- 原问题：运行 `678d120e-180e-4059-94dc-483b677aaf23` 依次读取 offset 0、50、100、150、200、250，并非重复读取同一范围。保存的 7 次结果合计 173,977 字节；本地只读复算为 64,415 个代理分词 Token（含 20% 余量，不含完整请求其余部分）。旧工具历史检查直接将字节数与模型窗口比较，导致提前拒绝；基础 Context Builder 也存在相同单位问题。
- Token 规则由阶段2维护：`cl100k_base_proxy/v1` 是代理分词估算，不假装是任意模型的精确 tokenizer。真实 usage 不被估算覆盖。模型目录的窗口仍生效，取消不依赖生成超时。工具历史检查重新计算当前基础消息，避免继续使用历史 Context 的字节估算，并包含工具定义、结构化输出要求、续接状态及原生附件预留。
- 文件完整解析结果和工具原始结果继续保存到对象存储；MySQL 保存引用和结构化记录。上传文件不会自动整份注入模型消息。
- `search_file_content` 默认提供给快速回复和 Agent 文件工具循环，检索完整的已解析文档，包括尚未读取的尾部；offset 是匹配结果位置，不是 PDF 页码。支持字面关键词，不是语义检索；零结果不能证明图片或未解析范围中不存在答案。目录工具继续通过已有发现/加载机制获取。
- `read_file_content` / `read_file_table` / 搜索结果在原有块数和字节安全限制内，按约 4,096 估算 Token 分页，只在完整块之间缩小一页。`next_offset` 依实际返回块数前进，不按请求 limit 跳过正文；范围、解析遗漏、文件快照和 `evidence_ref` 保留。单个超大块仍不截断，无法装入窗口时明确失败。这是工具输入分页，不是模型输出上限。
- 两种模式共享工具历史投影：能装入窗口时保留全部；超出时按时间顺序移出较早的文件工具正文，保留文件/解析哈希、原调用和结果引用、读取范围、分页和遗漏信息，并明确标注正文已从工作上下文省略、需要时重新读取。最近一组 Assistant 工具调用和对应的全部 Tool 结果保留，Assistant 的私有续接状态不改写。原始消息列表、持久工具结果、Worker/Handoff/Reviewer 证据校验不删除或替换成摘要。
- 相同文件参数允许在其他调用之后补读一次；连续相同读取、超过两次的循环，以及重复的非文件工具仍拒绝。补读仍重新核对归属、文件状态、快照及工具版本，不缓存权限判断。
- 后续已取消按次数强制撤工具的行为，当前执行规则见下节；最终回答仍必须保留未读范围和解析限制。
- 限制：不是无限上下文、全文自动总结或无损压缩。旧正文移出后，模型必须补读才能重新核对原文；没有引入额外付费总结调用。整批最近结果、不可压缩消息或单个块仍可能超过小模型窗口，届时明确拒绝；OCR、语义搜索和章节摘要另行实施。

设计参考：[Anthropic context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) 的按需检索、保留轻量引用、清理旧工具结果；[OpenAI Compaction](https://developers.openai.com/api/docs/guides/compaction) 的工作上下文管理。这里只采用设计原则，没有把 OpenAI 专属的加密压缩接口用于 Strata/DeepSeek，也没有声称完全复现 Claude Code 或 Codex。

环境准备：`make api-install` 安装分词依赖并预缓存公开词表；API 镜像构建同样预缓存，运行用户可读。不要只复制业务代码而不更新依赖。历史模型目录不需要迁移；历史记录保持原样。

本地验证：`apps/api/.venv/bin/pytest` 运行 `apps/api/tests/` 下 `test_tool_context.py`、`test_context_builds.py`、`test_response_file_tools.py`、`test_agent_file_tools.py`、`test_agent_tool_discovery.py`、`test_responses.py`、`test_agent_output_repair.py`、`test_worker_evidence.py`、`test_claim_sources.py`、`test_evidence_output_repair.py`、`test_file_parsing.py`、`test_parsed_file_ranges.py`、`test_conversation_file_context.py`，及 `packages/models/tests/test_transport_cancellation.py`：194 项通过。覆盖代理分词、旧 Context 字节估算重算、旧结果正文省略、最新并行工具结果与私有续接保留、末尾块搜索与分页、有限补读、最终回答名额、引用/归属和取消。测试使用 SQLite/内存对象存储及脚本化 Provider；另已只读核对上述真实运行的 MySQL/MinIO 记录。未把这些结果解释为 Strata/DeepSeek 实测通过；API Docker 镜像本轮未构建。

## 持续工具调用策略（2026-10-18）

### 搜索命中后的定点补读与结束条件

状态：进行中。历史代码回归 280 项通过；Strata 快速回复两次生成并保存最终答案，两模式的本地在途取消通过；原五次 Agent 尝试及后续单独授权的完整 SSE 采集尝试均未产生最终答案。后一次修正正文中间 JSON 非法，SSE/适配器/保存一致。期间两次单请求对照成功不代表完整 Agent 成功。详见联调记录；不自动追加付费重试。

- `search_file_content` 的 `offset/next_offset` 始终分页匹配列表，不是源文件位置。返回结果新增 `read_targets`，仅包含本次实际交付匹配的原文块 ID、全局源块位置和可直接传给正文工具的 `read_arguments`。
- `read_file_content` 新增可选 `block_id`、`before`，沿用 `limit`；正文工具默认读取数量从 50 调整为 20 块，显式 limit 仍允许 1–100，并继续受每页 Token 控制。从当前已授权文件快照定位并读取附近原文。锚点不存在、同时提供非零 offset 或范围排除锚点时拒绝；不能默默回到文件开头。原 offset/limit 参数、文件权限、快照和引用验证保留。结果记录解析后的真实 offset 与 anchor_block_id，不把搜索匹配偏移记为正文偏移。
- 每页仍按工作上下文大小控制，不将整份 PDF 塞入模型输入。若前置大块挤掉目标块，优先从目标块开始读取，真实位置和范围同步调整。
- `has_more/next_offset` 是可用数据提示，不自行构成通读要求；局部问题可搜索/定点补读，用户明确通读则必须按约定范围记录未读部分，不能以找到答案替代覆盖要求。已有版本快速回复提交文字、Worker/Reviewer 提交旧 JSON；新通用方式按文首正文/短引用设计实现，不能同时要求新正文符合旧 Schema。
- 不新增固定调用轮次或用平台模板伪造模型答案。只读到新块仍不等于答案正确，必须分别验证原文依据、最终输出及恢复。
- Reviewer 模型输入不携带每条来源重复的 `all_parsed_block_ids`（后端全文范围校验用的完整 ID 清单），改为提供块总数；原文块、引用、读取范围和解析限制保留。后端 `resolve_bundle` 继续使用完整清单校验全文范围，不放宽验证或截断原文。真实联调发现该清单使输入超过字符校验上限，必须在发送前正确区分内部校验数据与模型所需证据。
- 验收使用 `FULLTEXT03.pdf`、Strata、本地 API/MySQL/MinIO；正常答案与取消测试分别建立运行，不以主动取消替代最终答案验收。结果维护于同一份 [联调记录](strata-long-files-verification-20261018.md)。

### 默认调用策略与停止

状态：进行中。已取消快速回复固定 8 次模型调用/32 次工具调用上限；Agent 新运行默认无调用次数上限（`max_model_calls=0`），Web 不再发送 16。正数仅保留为显式调用方预算及历史兼容，不把它偷偷设为默认值。Controller 每任务字段是旧估计值，不再阻止 Worker/Reviewer 读取或正常输出修正。确定性测试通过；Strata 小文件实测已执行，但最终答案验收未通过，详见 [真实联调记录](strata-long-files-verification-20261018.md)。不能以调用次数超过旧限制替代最终答案验收。

继续与停止：每次读取保存原始结果后，比较当前任务已见的文件解析版本与块 ID。新增块不受总次数限制；连续三次成功结果仅重复旧块时停止。相同请求的既有重复检测仍生效；文件范围允许一次间隔补读，非文件完全重复请求拒绝。连续六次空搜索停止。首次空搜索、工具发现和参数修正可以继续；这些计数仅判断重复或空结果，不宣称能判断模型理解是否正确，也不是上一轮完整“进展服务/暂停恢复”设计的全部实现。

停止：Agent 每轮/每次工具前检查工作流状态；快速回复保留客户端取消传播。本轮另补充模型调用期间的独立数据库监听，每 0.5 秒读取 Run 取消状态，在途 JSON/SSE 请求不再只等待供应商自行返回。读取失败中断等待并报告错误；监听结束释放任务和连接。取消关闭本地响应，不能保证远端停止计费；迟到用量只计账不能恢复执行。调用次数取消不改变工作流 600 秒上限、任务时限、单批工具数量、文件权限、成本预算、节点上限、最多两轮业务 refine 或一次输出格式修正；跨进程暂停恢复尚未新增。

工具说明由 `FILE_TOOL_CATALOG` 的实际初始加载项生成；Worker/Reviewer 直接读取本次请求提供的定义。搜索、正文读取等已加载工具不要先 search/describe。分页结果的 `next_offset` 要作为下一请求的 `offset`。不再因次数到达而撤掉所有工具。当前旧版本的最终 JSON 和独立格式修正仍按原 Schema 执行；新通用方式不再将这项要求用于普通业务正文，改为后端组装及动作级小型决定校验。

## 当前事实

- `packages/models` 已有 Provider 无关的 `ToolDefinition`、`ToolCall` 和 Tool Message 合同；它们只表达“模型请求调用什么”，不负责执行、权限和审计。
- `llm_tool_calls` 已有实际文件工具写入流程；本次迁移增加 Provider 调用 ID、固定工具版本、结果 JSON、错误码和 `(attempt_id, provider_tool_call_id)` 唯一约束。调用状态区分请求、执行、完成、拒绝、超时、取消与失败；通用副作用恢复和动态注册尚未实现。
- `GET /api/v1/internal/tool-calls` 及详情接口保留脱敏只读审计。`AgentFileToolService` 使用静态 `RegisteredTool`/`ToolCatalog` 执行五个附件工具及两个目录工具；任务执行器的本地文件记录尚未写入 `llm_tool_calls`，动态注册和 Agent 命令调用仍未实现。
- 当前有 `/responses` 与同步/POST SSE 的 `model_only_v1` 工作流；阶段10已恢复独立后台执行规划但未实施。阶段7当前同步设计不承诺请求断开或 API 重启后继续执行。
- 当前阶段5已实现浏览器登录和 FastAPI 资源主体授权，但这不等于模型工具权限已实现。阶段7仍只服务受信内部调用和后续 Agent 进程，不提供普通用户可直接提交 `run_command` 的 HTTP 接口。
- 当前解析部署选择：复用宿主 Unix Socket 执行器，由其创建无网络临时 Linux 容器，PDF 与 Office 统一走该路径，具体步骤见下节。通用命令执行的启用策略、镜像供应链验证及 Git worktree 时机仍需在对应工作项实施前确认；不能把解析部署决定视为通用命令授权。

## 统一交付范围与工作项

状态：进行中。2026-10-08 统一规划后，2026-10-09 开始实现首批附件工具循环；具体已实现范围、验证和限制见下一节。2026-10-12 已发布当时版本，之后的引用与两轮修正仅有本地实现；实现、验证和部署按各日期记录区分。每项交付包含后端、前端、测试与运行说明，不再要求用户逐阶段拼接同一个功能。

| 工作项 | 可独立验收的结果 | 必要依赖 | 当前状态 |
|---|---|---|---|
| 连续使用基础工具 | 单个 Worker 多轮调用已授权读取/搜索工具，处理可恢复错误，最终回答引用实际结果；Web 显示真实调用与产物 | 现有 Gateway、Context、用户归属、工具登记/审计 | 进行中：首批五个附件只读工具已实现；本地验证，不代表真实 Provider/目标部署验收 |
| 按需发现工具 | Agent 搜索目录、查看说明、加载固定版本后直接调用；不可见工具不泄露，缺依赖不返回假成功 | 上一项的 Registry 与调用流程 | 进行中：内置只读目录、固定版本加载及本地验收已完成；动态/外部工具依赖检查随后续来源实现 |
| 工作目录与代码组合 | 同一任务多次 Python/Shell 调用复用文件；程序可通过受控 SDK 组合已有工具，每次子调用仍鉴权和记录 | 真实容器隔离、任务目录、结果保存、执行授权 | 进行中：本地任务执行器已实现；Agent 授权/调用记录、Artifact、SDK 未实现 |
| 创建并使用任务工具 | Agent 提交定义、代码和样本，经平台验证后在当前任务注册；下一轮可调用固定版本 | 代码组合、生成工具验证器、版本与作用域记录 | 未开始 |
| 个人与项目工具复用 | 按授权保存、搜索、停用和升级工具，不覆盖运行中版本、不泄露其他用户代码与数据 | 任务工具；项目共享前必须有项目成员权限 | 未开始 |
| 长任务独立执行 | 刷新/断线不取消，重启可按已提交步骤恢复；未知副作用不盲目重跑，批准后恢复同一任务 | 阶段10通用执行机制，接入要求由本文验收 | 未开始 |
| 扩展工具来源 | 代码索引工具与 MCP 工具进入同一目录、权限、循环和结果展示 | 已验证的工具调用流程；外部连接需独立授权 | 未开始 |

基础循环可以先在明确进程内限制下验收；已有 Agent POST SSE 的观察断开不取消执行，但快速回复及跨进程恢复必须分别验证，后台能力未完成前不承诺重启续跑。Git、联网、外部写入和全平台工具发布不是第一项交付条件，继续暂停启用；这里新增设计不等于获得相应操作授权。

## 工具定义、发现与加载

### 首批附件工具实现与运行（2026-10-09）

本小节按日期保留最初实现与验收；其中快速回复 8 次模型/32 次工具上限属于已替代的历史行为，当前次数及停止规则见“持续工具调用策略”。固定角色链和最终节点 JSON 仍是旧版本兼容行为，不是文首新通用循环的设计要求。

2026-10-12 调整：上传并绑定附件即允许当前会话在授权范围内读取，快速回复和 Agent 均自动提供只读文件工具，由模型决定是否调用；不再要求用户选择“读取附件”。Agent 有当前回合附件时由服务端选择 `tool_enabled_v1`，无附件默认保持 `model_only_v1`；旧请求按原记录回放。当前版本、节点职责和修正规则见[阶段3当前规则](phase-3-agent-workflow-plan.md#当前节点职责版本与修正规则)。Worker 与 Reviewer 可在授权中间轮调用只读工具，最终轮提交节点 JSON；Controller 规划和最终汇总不因此开放工具。

快速回复使用独立的 Responses 工具循环，不创建 Controller/Reviewer 工作流。每轮请求和工具结果分别保存，只在最终答案时发送一次 `response.completed`；第一个 Attempt 是统一 SSE 回放入口，最终 Message 关联生成答案的 Attempt。页面刷新从完整调用记录恢复合计用量，并以最终答案已保存作为允许继续对话的依据。每次响应最多 8 次模型调用、累计 32 次工具调用，整体沿用请求超时；这是防止无进展循环的执行次数限制，不是输出 token 上限。显式传入自定义 tools 的外部 API 请求仍由调用方处理工具，不由服务器执行；自动工具要求已保存的当前消息锚点。2026-10-12 续接校验修复已完成并通过确定性检查；余额恢复后补验完成，真实 DeepSeek 快速回复和 Agent 均通过首轮 DOCX、续聊新增 PDF 的实际工具读取及最终答案保存检查。Agent 审核仍有工具证据未获认可的问题，详见下文，不属于本次校验修复已解决的内容。服务器未更新。

真实联调反证（2026-10-12，代码 `cad90c4`）：使用本机独立 MySQL `13306`、MinIO `19000`、API `18000` 和 Docker 文件执行器，凭据从本地 `.env` 读取，模型为 `deepseek-v4-flash`，未提交工具定义或 execution_profile。DOCX 上传/持久解析均成功；快速回复 Run `1a1b6404-dec0-41d4-8240-9f68ed63bcc3` 自动完成 `read_file_content` 和 `list_run_files`，实际读取结果包含测试标记；Agent Run `41a4262f-5f9d-4144-a103-cb97dc32429c` 自动选择 `tool_enabled_v1` 并完成 `list_run_files`，还未读取正文。两者在下一模型轮均被本地适配器拒绝：`DeepSeek tool continuation requires backend-preserved reasoning state.` 未生成最终答案，第二轮 PDF 测试未执行。

首次失败原因：两个循环按 Assistant 消息保存 `_provider_continuation_state`，序列化器也能逐消息生成 `reasoning_content`，但 `packages/models/src/nexuspilot_models/providers/openai_compatible.py::_validate_request` 当时仍只检查请求顶层 `provider_continuation_state`。两次运行的加密续接记录均存在；不访问网络的确定性诊断也复现“消息状态与序列化正确、校验仍拒绝”。原 `test_tool_history.py` 只测试 `_build_payload`，没有通过实际 `generate/stream` 校验入口；脚本 Provider 也未执行该校验。首次检查未修改业务代码；无秘密 JSON 报告位于 `/tmp/nexus-deepseek-tools-results-20261012/quick-1.json`、`agent-1.json`，临时路径不是永久审计存储。

同日经用户授权修复：校验与序列化采用相同位置；有 Assistant 工具调用消息时逐条检查其私有状态，没有此类消息时才兼容旧请求顶层状态。不改变加密保存、权限或公开接口。新增 12 项参数化用例先复现失败，修复后通过；覆盖 `generate/stream`、一轮/两轮工具历史、各轮状态按原序发送、首轮或后轮缺失/错误类型状态不能被有效顶层状态掩盖，以及错误在 HTTP 请求前拒绝。相关 API、文件工具、工作流、权限、续接存储及全部模型包测试共 208 通过；命令为 `apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests/test_response_file_tools.py apps/api/tests/test_responses.py apps/api/tests/test_conversation_file_context.py apps/api/tests/test_agent_file_tools.py apps/api/tests/test_agent_workflows.py apps/api/tests/test_resource_policy.py apps/api/tests/test_provider_continuation_store.py packages/models/tests -q`。格式整理后 `test_tool_history.py` 17 项复验通过；Ruff 与差异空白检查通过。

修复后真实联调（同一独立本地服务，代码为 `cad90c4` 加本次未提交修复）：

| 模式/回合 | Run ID | 实际结果 | 模型执行耗时 |
|---|---|---|---|
| 快速回复首轮 DOCX | `d301d9fd-532b-4b96-bc86-8cdcafdaf448` | 通过：列附件及读取正文均成功，2 次模型请求完成，最终答案保存且含正确标记 | 3.891 秒 |
| 快速回复续聊新增 PDF | `55823301-ebc7-42c6-8acf-d5fbcd966f4c` | 通过：读取本轮新文件，2 次模型请求完成，最终答案保存且含正确标记 | 3.878 秒 |
| Agent 首轮 DOCX | `b21d6f4f-4010-4c21-a75e-99e19c665b92` | 通过：自动 `tool_enabled_v1`，实际搜索工具目录、读取正文及列文件，8 次模型请求完成，最终答案已从会话接口读回 | 73.463 秒 |
| Agent 续聊新增 PDF | `7c4968fd-2cd3-4ef3-9510-4733bf44afd2` | 失败：上传解析及 Controller 成功，Worker 的 Provider 请求返回 `Insufficient Balance`，未执行文件工具、未生成最终回答 | 8.933 秒（失败前） |

耗时是单次合成样本的模型流程及结果核对时间，不是性能承诺，也不包括上传解析。检查脚本为 `deployments/verification/check_live_file_tools.py`；请求要求使用读取工具但未传 tools 或 execution_profile，实际 SQL 调用记录同时核对文件 ID、成功状态、读取结果标记及 Context 记录，不单凭答案含标记判定成功。JSON 记录为 `/tmp/nexus-deepseek-tools-results-20261012/quick-2.json`、`agent-2.json`。当次遇到余额不足后停止付费请求，失败记录保留，余额恢复后的补验见下文。本次使用 HTTP/SSE、MySQL/MinIO 和真实 Docker 解析器，不是浏览器验收；未部署服务器。

余额恢复后补验（2026-10-12，业务代码未再次修改）：复用上述独立本地服务，新建会话 `895ad500-a98e-4306-a2a6-eed69d77017c`，执行 `--mode agent --fixtures /tmp/nexus-deepseek-tools-fixtures-20261012 --output /tmp/nexus-deepseek-tools-results-20261012/agent-3.json`，程序退出码为 0、报告状态为 `passed`。两轮均由服务端自动选择 `tool_enabled_v1`，实际按顺序执行 `list_run_files`、`read_file_content` 后继续生成；各 6 次模型请求全部完成，每次都有 Context 记录，最终答案已从会话接口读回，含标记 `FILE_RUNTIME_271828` 与对应文件名。

| Agent 补验回合 | Run ID | 本轮实际读取的 file_id | 结果与耗时 |
|---|---|---|---|
| 首轮 DOCX | `50275290-1192-4125-962f-504c79578cfc` | `0f636b6a-966e-4bb8-a756-ea0f80c5bf42` | 读取和最终答案保存通过，60.991 秒 |
| 同一会话续聊新增 PDF | `3beeb142-40fd-4e05-9fd8-a83c9d3d90ea` | `02eb5d94-f2b8-43a3-9224-16279e46d395` | 读取新文件和最终答案保存通过，35.366 秒 |

另有回答质量待查：Agent 已存在成功读取的数据库记录，但审核/最终文本仍表达“工具日志未独立验证”的保留意见。余额恢复后的两轮补验均再次出现：最终回答称 Handoff 未附工具调用记录、确定性验证仅检查所有权和结构，因此不能确认实际读取。该表述与本次 SQL 核对的成功读取记录不一致。此次没有扩展修改审核输入或 Handoff；这不影响上述实际读取和答案已保存的事实，也不能据此宣称审核证据传递已完善，后续应检查审核节点收到的实际工具证据及验证结果。

2026-10-12 验证记录（未提交工作区）：`pytest -c apps/api/pyproject.toml apps/api/tests/test_response_file_tools.py apps/api/tests/test_responses.py apps/api/tests/test_conversation_file_context.py apps/api/tests/test_agent_file_tools.py apps/api/tests/test_agent_workflows.py apps/api/tests/test_resource_policy.py packages/models/tests -q` 为 192 通过；之后补充私有续接与取消断言，单独运行 `test_response_file_tools.py` 为 9 通过（与前述集合有重叠，不相加）。覆盖首轮/续聊、JSON/SSE、单个最终事件与持久回放、实际工具结果、可直接回答、重复停止、非法命令拒绝、删除后阻止再次发送历史、私有续接不公开、取消后不新增模型调用。前端 `npm run typecheck`、`npm run lint` 通过，`npm test` 为 126 通过；Playwright `e2e/web-shell.spec.ts --grep 'upload failure|manual file-tool switch|file chooser|native chooser'` 为桌面/窄屏共 10 通过，检查多轮完成后续聊、失败保留输入和两模式无开关。查看了窄屏截图 `output/playwright/test-results/web-shell-offers-files-in--462ef-t-a-manual-file-tool-switch-mobile-chromium/automatic-file-tools.png`。API 测试使用隔离 SQLite/内存对象存储/脚本 Provider，浏览器使用模拟 API；没有付费请求、远程推送或部署。

已实现的文件工具是 `list_run_files`、`get_file_outline`、`read_file_content`、`read_file_table`、`search_file_content`。输入类型同时生成模型 Schema 和服务端参数检查；当前采用下节说明的静态 `RegisteredTool`，不等同完整动态工具发布能力。列文件读取当前已保存回合允许的附件；其余工具接收 `file_id`，分段工具接受块偏移/数量，搜索额外接收字面关键词。结果复用已经持久保存的解析内容，返回来源哈希、解析版本、遗漏警告和读取数据；不重新执行上传文件内的代码，不补造 OCR、PDF 表格或目录。未来目录中设计的高级页范围、列文件游标等不能当作当前参数使用。

- 权限：从 Attempt → Run → 用户/会话及固定消息附件关系取权限，不接受模型提供 owner、存储地址、绝对路径或命令。每次执行及再次发送历史工具结果前校验文件归属、当前回合附件、删除状态和来源哈希。已知其他用户或其他会话的文件 ID 也不能读取。
- 多轮：先保存工具请求和结果，再按调用 ID 回填 Assistant Tool Call 与 Tool Message。每轮有独立 Attempt，累计现有模型调用/费用预算；拒绝、参数错误、超时等返回结构化错误供模型修正。重复请求、按完整块分页和工具历史处理以[长文件读取与工具历史](#长文件读取与工具历史2026-10-18)为准。一个模型响应最多 8 个调用，第一版顺序执行；不静默截断原文件。任务模型调用数由 Controller 计划和现有工作流预算共同校验，没有新增低输出 token 上限。
- 持久记录：迁移 `20261008_0023` 在原 `llm_tool_calls` 增加四个可空字段和唯一约束，旧记录保留。重复逻辑调用拒绝再次执行，不以旧缓存绕过撤销检查。节点证据聚合全部轮次及工具状态，Handoff 的 `files_read` 来自成功读取记录。工具结果提交后发出 `agent.node.progress`，运行中和刷新后的详情均可查看调用状态；浏览器不接收原始工具结果、私有续接内容或对象存储地址。
- 上下文：每轮保留原 Context 构建 ID，在私有 Attempt 请求记录保存包含工具消息的 `effective_messages`；模型收到原有消息加本次完整工具历史。当前 Context 抽屉仍展示基础构建快照，尚未逐条展开工具消息；工具调用详情以节点证据及内部审计记录为准。未提供工具定义的最终／修正轮也已保存 `effective_messages`，本地回归通过，真实 Provider 审计复验未执行；具体规则见[阶段2](phase-2-llm-core-capabilities.md#基础上下文与最终有效请求)。工具消息过大时明确失败，不虚构完整上下文或自动摘要替换文件。
- Provider：本地协议测试覆盖 OpenAI、OpenAI-compatible/DeepSeek、Anthropic、Gemini 的调用/结果配对；有签名或私有推理续接时按原序保留在后端。中间工具轮不同时强制最终 JSON Schema，最终结果仍必须通过类型校验。真实 DeepSeek 的本地 HTTP/SSE 文件工具验证已通过上述四个场景；其他真实 Provider 与真实浏览器 Provider 矩阵未执行。
- 失败与恢复：当前仍由 HTTP/SSE 请求持有执行，事件回放只能恢复查看，不能保证断线或进程重启继续执行。读取成功后模型失败时保留已经提交的工具记录。没有通用命令、联网、运行时 pip、动态注册、批准后恢复或后台执行。

运行前先备份并确认目标库，执行 `make api-migrate` 升级到 `20261008_0023`，再重启 API 和 Web；本次仅在隔离 SQLite 中验证迁移，未修改实际开发数据库。MinIO 沿用已有上传配置，PDF/Office 仍要求下文专用执行器；工具读取已保存解析结果，不创建另一套解析沙箱。回退应用时优先保留新增记录和列，不在有新调用数据的库上自动降级迁移。

主要位置：`services/agent_file_tool_service.py` 负责读取和保存；`services/tool_catalog.py` 负责内置目录；`features/agent_runtime/services/agent_tool_loop.py` 负责 Agent 加载及模型续接；`services/response_file_tool_service.py` 负责快速回复多轮及统一 SSE；`workflow_execution_state_service.py` 负责 Agent 进度及累计用量。Web 保留文件选择和运行证据，不再提供文件工具开关。任务目录的独立本地执行器见后文；动态工具及 Agent 命令接入仍未实现。

验证记录（2026-10-09，`2daefd0` 提交前的首批工具实现）：`apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests packages/models/tests -m 'not infrastructure' -q -rs` 为 556 通过、13 跳过、4 项按标记未选择；13 项需显式 MySQL/MinIO 或真实 Docker 样本配置。`apps/web` 下 `npm run typecheck`、`npm run lint` 通过，`npm test` 为 123 通过。工具测试使用隔离 SQL、内存对象存储和脚本模型验证上传、真实文本解析、五类读取、错误后继续、跨用户/会话拒绝、撤销、重复、超时、事件排序及迁移；不代表 MySQL/MinIO/真实模型联调。Playwright 使用本地 Web 与模拟 API 检查桌面/窄屏工具开关及菜单，工具节点展示由前端渲染测试验证；未进行真实 Provider 浏览器流程。后台恢复及真实服务矩阵仍未执行。

私有续接依据：[Anthropic 扩展思考与工具使用](https://platform.claude.com/cookbook/extended-thinking-extended-thinking-with-tool-use)、[Gemini thought signatures](https://ai.google.dev/gemini-api/docs/generate-content/thought-signatures)。这些说明约束适配器处理签名内容，不授权向产品页面公开隐藏推理。

补充验证：新增“列附件 → 使用返回 ID 读取正文 → 提交答案”三轮测试后，`pytest -c apps/api/pyproject.toml apps/api/tests/test_agent_file_tools.py -q` 为 16 通过；该记录属于首批工具验收；后续目录修改的验收见下节。窄屏菜单换行溢出已通过 Playwright 发现并修正，两个选项切换及 Escape 关闭均复验通过。截图保存于本地忽略目录 `output/playwright/agent-file-tools-desktop.png` 与 `agent-file-tools-mobile.png`。

### 一份定义用于模型和执行器

当前 `RegisteredTool` 已实现内置工具名称/版本、用途、关键词、输入输出类型、所需能力及默认加载标志；`packages/models.ToolDefinition` 是模型请求结构。执行仍由受信服务中的固定实现分派，不支持模型注册代码。下文完整目标还包含示例、执行实现引用、运行环境/依赖、错误/重试规则及结果读取方式，随动态工具和执行环境补齐。平台从同一输入定义生成 Provider Schema，避免模型参数与实际执行参数漂移。

- 执行实现分为内置函数、隔离脚本、组合程序和后续 MCP 适配器。模型调用方式一致；不必为每种工具增加一种 Agent。
- 内置工具可由 Pydantic 类型生成 Schema；生成工具只接受受支持的声明式 JSON Schema，经独立校验器验证。不在 API 进程导入或执行模型生成的 Python 类型/注册代码。
- 工具的说明、示例、只读标记及生成者自报的权限都是待核对资料，不授予访问权。注册后的版本固定代码哈希、Schema、依赖工具版本和镜像 ID。
- 模型只提交工具名、调用 ID 和业务参数。owner、任务目录、允许的文件与网络目标、凭据引用和资源上限来自服务端关系和策略。

### 可搜索目录

2026-10-09 已实现 `search_tools` 与 `describe_tools`，目录目前仅包含内置只读工具，不含个人/项目/外部工具。首轮加载 `list_run_files`、`read_file_content` 和两个目录工具；文件结构、表格、正文搜索的 Schema 按需加载，避免每轮发送所有定义。

- `search_tools(query, offset, limit)`：按名称、用途和中英文关键词作不区分大小写的字面匹配，先过滤服务端能力许可，再稳定排序分页。关键词为空列出可见工具，无匹配返回空列表。首版不提供向量检索或输入/输出类型筛选；不访问外部目录。
- `describe_tools(name, version)`：读取精确版本的输入/输出 Schema 和用途，记录成功后才将该版本加入当前 Worker 的下一轮模型请求。同一响应批次中抢先调用尚未加载的工具返回 `tool_not_loaded`；加载变化后可以重新提出该调用，不误判为无进展。未知、不可见或错误版本统一返回 `tool_unavailable`，不静默升级。
- 同一个工具名称仅允许一个活动版本，重复名称在登记时拒绝。加载状态不在 Worker 间共享；每次生成请求及执行时重新检查许可和版本。搜索/说明结果再次进入模型历史前也检查版本是否仍可用。
- 每轮 Attempt 的私有请求 metadata 保存 `loaded_tool_versions` JSON 字符串，兼容现有字符串型 metadata；目录调用与读取调用均写入 `llm_tool_calls`，使用既有预算和进度事件。Web 显示“查找可用工具”“查看工具说明”，不向前端暴露 Schema、内部实现引用或凭据。
- `available` 仅说明当前内置实现可调用，不保证某个文件存在、归属正确或已解析；实际文件授权与状态仍在执行前检查。动态工具的缺依赖、个人/项目可见性和外部连接状态需在对应来源实现时补齐，不返回虚构的能力。

目录发现没有新增配置或迁移，数据库仍要求 `20261008_0023`。模型原先直接使用表格/结构/搜索工具的行为改为先描述加载，其余请求和历史读取接口保持不变；Controller 已提示为发现、加载和最终回答预留模型调用次数。后文的本地任务执行器尚未接入目录，不会返回未开放的 Python/Shell 能力。

验证（2026-10-09，本地）：新增目录测试先确认缺少实现失败，再实现过滤/版本/分页/Worker 隔离；API 流程测试验证搜索、加载、读取、同批拒绝、错误版本及描述后撤销。完整命令 `apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests packages/models/tests -m 'not infrastructure' -q -rs`：569 通过、13 跳过、4 按标记未选择；跳过项需要显式 MySQL/MinIO 或 Docker 样本环境。前端类型检查、lint、123 项测试通过；Playwright 用模拟运行快照检查真实 Web 详情展示，截图为本地忽略文件 `output/playwright/tool-discovery-evidence.png`。真实 Provider、真实服务联调和生产部署未执行。

“已注册、可发现、已加载、本次获准执行、依赖可用”分别记录。搜索不是授权；加载不是执行。平台在搜索/描述结果提交后的下一轮模型请求中加入选中的 Schema，保留每轮工具版本快照。加载与真实执行之间发生撤销时，以执行前权限检查为准。

不依赖 Provider 专有 tool-search API。支持工具的模型使用当前通用函数协议；不支持时明确限制为程序准备内容的回答模式，不解析任意自然语言为 Shell、不自动换模型。Provider 工具能力、流式参数拼装及推理续接信息仍由已有模型适配模块实现，但测试与交付归本工作项。

### 文件工具只是目录中的一组

| 拟用工具 | 业务参数与输出 |
|---|---|
| `list_run_files` | 平台绑定 Run；分页返回获准文件、固定解析版本、状态与后续游标 |
| `get_file_outline` | 获准解析结果引用；返回已有页/章节/工作表/幻灯片位置及遗漏，不生成假目录 |
| `search_file_content` | 解析引用、关键词、游标；返回实际命中与定位，零匹配不代表已读全文 |
| `read_file_content` | 解析引用与块/页/行范围；返回原文、来源、实际覆盖和后续位置 |
| `read_file_table` | 解析引用与表格/单元格范围；保留表头、公式/缓存值区别及来源 |

文件读取复用现有解析服务和 Context 来源，不再实现第二套解析器。每次读取校验用户、项目、Run 允许来源及删除状态；完整结果按当前保存策略保留，大结果按需读取，不以模型摘要替换原件。现有上传仍可供两种模式消费，附件自动路由是后续本工作项的可选策略，不强制所有附件都经过专用 Agent，也不在本次文档调整中改变模式。

## Agent 持续调用与失败处理

本节说明已有 `tool_enabled_v1` 内层循环及其恢复要求；新默认目标由文首“通用 Agent 工具循环目标设计”维护。当前附件循环、逐结论引用及 Reviewer 原文核对已有本地实现；跨进程恢复和 Agent 通用代码执行尚未实现，不能把下面恢复要求当成已上线能力。

`tool_enabled_v1` 复用现有 Controller/Worker/Handoff/Reviewer；先支持一个 Worker 内的工具循环，再扩展多 Worker。每轮流程如下：

1. 从已提交状态恢复任务目标、消息、来源、已加载工具版本和执行许可，经现有 Context Builder 组装模型请求。
2. 模型返回完整工具调用或最终节点结果。流式参数未完整到达前不执行；中间轮不强制符合最终节点 JSON。
3. 保存本轮调用意图，校验 Schema、绑定资源和权限，持久提交后领取执行权；同一调用不可被两个执行者同时启动。
4. 无依赖只读调用可在配置并发内执行；读写冲突、同目录写入串行。需要前一步结果的调用等待结果，不靠模型自报“并行安全”。
5. 保存工具结果、错误、产物和公开事件；按原调用 ID 回填 Tool Message。Provider 必需的私有续接信息按现有模型层策略保留，不公开隐藏推理。
6. 已有版本提交节点 JSON 后进入旧 Handoff/审核/汇总；新执行方式则允许同一 Agent 继续处理并提交自然语言候选，按固定审核策略选择后继动作，不要求所有任务进入交接链。运行代码/等待批准仍须对应能力实际接通后才可执行。

参数错误、无匹配、依赖缺失、权限拒绝、部分结果和结果未知分别返回。非法参数不得原样自动重试，但 Agent 可根据错误提出参数已修正的新调用；拒绝访问不能触发换工具绕过。外部副作用或命令是否完成不明时，先调查状态，不自动重复执行。审核意见不吞掉已有可用结果；终止时向用户说明已完成部分和不能继续的原因。

停止条件为完成目标、等待用户信息/批准、显式取消、确定不可恢复、连续无进展或达到配置的运行时间/调用/资源预算。阈值需可配置并记录实际触发原因；不新增统一低输出 token 上限。相同失败参数重复、相同结果无新行动要计入无进展检测，不以无限循环代替持续工作。

工作流状态只引用模型调用和 Tool Call 事实，不复制第二套用量/结果。上下文需压缩时保留工具版本、已执行动作、错误、产物引用和读取位置，缺少必要原文时通过授权工具重读，不能把摘要当全文。

## 节点结果修正与结论证据传递

本节保留已实现的 `worker_evidence.v2` / `agent_handoff.v2` 字段、旧 JSON 修正方式和历史验收，作为兼容说明。新执行方式的来源真实性、快照/范围和原文核对要求不降低，但模型改交正文及短引用，后端组装结果；不再按下文示例要求模型重写全部平台来源字段。新方案只在文首定义，不新增另一套默认 JSON 协议。

**2026-10-12 新增工作项，2026-10-13 状态：进行中。** 本节是工具工作流中 Worker 输入输出、来源核对、审核补读与格式修正的唯一详细设计；阶段3维护节点顺序和既有输出定义，阶段4引用本节的产品验收，总路线图安排实施顺序。结构修正及 Worker → Handoff → 来源检查 → Reviewer 补读已有本地实现；首次本地 DeepSeek + MySQL/MinIO 的分段文本样例通过，后续浏览器续聊发现引用修正和失败呈现缺口，详见下节。用户已确认前端来源界面并实施；最终答案逐句引用仍后置，服务器未更新。

### 本地真实 DeepSeek／MySQL／MinIO 联调（2026-10-13）

> 本节保留原版本的真实验证记录。2026-10-14 新增工作流版本与回归范围见下文“工作流整体修正与两轮 refinement”，不将原记录视为新版本的真实模型验收。

- 先提交后执行，业务代码提交为 `6f9ced1`。使用原独立测试容器 `nexus-deepseek-tools-20261012-mysql-1` / `minio-1`，地址仅 `127.0.0.1:13306` / `19000`；本轮 API 临时绑定 `18000`。模型为 `deepseek-v4-flash`，数据库登记地址核对为 `https://api.deepseek.com`，Key 从本地 API `.env` 加载，未复制到报告。
- 命令：`apps/api/.venv/bin/python deployments/verification/check_live_worker_evidence.py --output /tmp/nexus-worker-evidence-20261013/live-1.json`。Run `eff0a8a8-680f-43a8-a0ae-a5dab3edb9ef`，工作流 `completed`，报告 `passed`。只执行一次付费工作流：6 个 Model Attempt 均完成，合计输入 30,202 token、输出 5,869 token；4 次工具调用均成功，不根据未核对的价格估算费用。
- 合成 TXT 两个块分别记录初步型号 X100、最终签字型号 X200。用户任务明确要求 Worker 仅读第一块并注明初步范围，Reviewer 补读第二块。Worker 实际调用 `read_file_content(offset=0, limit=1)`，提交两条带 `line:1` 引用的 claims，并记录 `has_more=true`。这验证明确分工下的补读，不声称模型在所有开放任务中都会自主发现遗漏。
- MySQL 中 `agent_handoff.v2` 的 claims 与 Worker 输出逐项一致；用实际 MinIO 解析对象重新解析引用并核对哈希。Reviewer 的持久请求确含 `authorized_claim_sources` 和原文 X100，不只是模型摘要。
- Reviewer 实际补读 `offset=1, limit=1`，还额外调用 `offset=0, limit=2` 重读全文；逐条判定 Worker 的“初步记录为 X100”及引文受到支持，并指出最终签字型号为 X200，不能将 X100 当作最终型号。它没有错误地把准确限定范围的初步结论判为矛盾。
- 成功后增加更严格的读取范围断言，并对同一 Run 做只读复验：Handoff 相等、Worker 引用仅首块且保留未读范围、Reviewer 真正读取第二块、MinIO 哈希及请求原文检查均通过；没有再次调用模型。联调脚本修正数据库连接池退出时未释放的问题，后续只读复验无该退出警告。
- 限制：本轮样本是纯文本，不重新验收 Office/PDF 解析、扫描件或多用户撤权；最终答案引用和前端未扩展，服务器未部署。API 日志另有历史过期续接对象清理延后警告，本次新的解析对象/模型请求/工具记录检查通过；不将本次通过扩展为旧对象清理已修复。测试 API 已退出，独立容器停止但保留测试卷及报告供复查。

### 结论与来源 Web 展示（2026-10-13）

用户确认 UI 后新增，原后端实施时“前端暂不实施”的限制不再适用于此工作项；最终答案逐句引用映射仍后置。

- Agent 回复新增“查看结论与来源”，右侧分为结论与来源/运行过程。只展示已提交的 `worker_evidence.v2` claims，按 task/claim 关联审核意见；旧结果明确没有逐条来源，不伪造历史证据。草稿和当前执行状态不随只读历史查询切换。
- 新增 `GET /api/v1/agent-workflows/{workflow_execution_id}/nodes/{node_execution_id}/claim-sources?claim_key=...`。客户端不能提交任意引用，只能请求已保存结论。沿用全资源身份/归属检查，再校验节点所属工作流、Tool Call/Attempt/任务依赖、文件当前权限、状态、固定哈希及实际读取块。响应仅含文件名、原文、实际解析位置、分页与解析限制，不返回对象地址、续接数据或内部哈希，响应禁用缓存。
- 前端展开时读取原文，关闭/切换时取消自己的读取；过期响应不能覆盖当前结论，重新进入或恢复浏览器焦点重新校验。新增 Reviewer 引用时重新读取。Reviewer 复用 Worker 引用不算补读；只有其自己任务实际执行的读取标为 Reviewer 补读。来源有效仅说明记录一致，模型审核意见单独展示。
- 后端验证：`apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests/test_claim_sources.py apps/api/tests/test_worker_evidence.py apps/api/tests/test_resource_policy.py apps/api/tests/test_agent_runtime_architecture.py -q --tb=short`，51 通过。新接口首个成功用例实现前为 404，之后通过；覆盖匿名/跨用户、错工作流、文件删除、错快照、安全投影和补读归属。环境为 SQLite、脚本 Provider 和测试存储，不作为真实模型质量验证。
- 前端 `npm --prefix apps/web test` 132 通过；TypeScript、ESLint 通过。浏览器访问本地真实 BFF/API、MySQL/MinIO 中此前保存的 DeepSeek 两段 TXT 记录，验证结论、Worker/Reviewer 两段原文、视图切换、草稿保留、刷新恢复、390px 窄屏与暗色显示、Escape 关闭；控制台未发现 error。视觉记录见根目录 `design-qa.md`。不新增模型调用、不迁移数据库、不部署服务器；执行中切换历史来源、多用户撤权后的浏览器交互矩阵未重跑（接口拒绝已有自动测试）。

### 新前端完整工作流浏览器验证（2026-10-13）

后续验证：2026-10-16 已完成一个真实两轮业务返工及浏览器刷新恢复样本；此前失败记录不删除。新样本同时暴露 Controller 角色规划及工具任务最低调用额度问题，计划业务修正成功分支仍未触发。统一证据与待办见[阶段3真实联调](phase-3-agent-workflow-plan.md#真实两轮与浏览器联调2026-10-16)；未部署。

状态：验证已执行，完整两轮场景失败，未部署。最新工作区前端在 `127.0.0.1:3100`、API 在 `127.0.0.1:18000`，连接上述独立 MySQL/MinIO。浏览器实际选择 TXT、发送 Agent 请求，不使用固定模型响应。只执行两次付费工作流，失败后未重复付费重试。

- 会话 `7e4288f3-9dc0-4eef-a975-838daace51a7`。首轮 Run `c0aebe9b-d2c3-450e-8da0-a3422bb02709` 通过：11 节点、6 次模型调用、4 次工具调用；最终答案 X200 无需刷新可见，5 条 claims 可展开。只读复验 Handoff claims 与 Worker 一致、MinIO 解析对象哈希正确、Reviewer 请求包含原文且实际补读第二段，均通过。
- 续聊 Run `fdc8fde2-28b2-49de-9f57-1bd214091314` 失败。新文件 `eb260fc0-87e0-4918-8bd5-3251bd236052` 已上传、读取；Worker claims、Handoff、确定性验证完成，Reviewer 也实际读取了该新文件第二段。不是旧附件替换或 Office 执行器未配置。
- 具体错误：Worker 调用 `bc982dae-f207-4d2f-ae4c-0b40bb0028e0` 只返回 `line:1`；Reviewer 调用 `0f2d6ab9-b4d9-4ef1-b404-88af75a7a660` 只返回 `line:2`。Reviewer 第一条 assessment 却在后一个调用的 `block_ids` 填入 `["line:1", "line:2"]`。文件 ID/哈希匹配，但读取范围不匹配；`WorkerEvidenceService.resolve` 正确拒绝，错误为 `Evidence block was not read or differs from the snapshot`。
- 当日缺口（2026-10-14 已以 1.1.0 有限修正处理，真实续聊复验未执行）：`AgentModelNodeService.call_typed_model` 的结构修正处理之外才调用 `_validate_evidence_output`，此类引用语义校验错误不进入有限修正，直接使审核节点失败。待修复要求是返回具体错误引用与允许块，允许有次数/时间预算的修正，并重新执行完整权限及范围检查；不能取消检查、自动扩大读取范围或将错误引用标为有效。
- 页面在第二轮运行中成功切换第一轮来源并读取原文；服务端继续执行到了 Reviewer，排除这次失败由切换证据直接取消执行导致。但自动化浏览器标签随后不可用、且第二轮本身失败，**生成期间查看历史来源后仍实时收到成功最终答案**没有完成验证，不能计为通过。
- 重新进入会话后，第一轮答案及历史证据仍可读取；第二轮右栏显示失败及已提交但“尚未审核”的 Worker 结论，不伪造审核通过。数据库只有两条用户消息与首轮一条 Assistant 消息，第二轮未生成 Assistant；消息区刷新后没有第二轮失败占位，仍需补充可持久恢复的失败呈现。历史已完成消息的独立来源入口/执行摘要在当前新一轮失败后刷新也需核对恢复，现可通过“查看运行证据”打开旧结果。
- 本轮确定性检查：后端相关 51 项、前端 132 项、TypeScript 均通过。前端测试首次因沙箱禁止本地 IPC 未启动，获准运行后通过。新浏览器标签控制台 error 为空。这些结果不抵消上述真实续聊失败。
- 截图：`output/playwright/claim-evidence/live-history-during-run.jpg`；最终页面和说明见 `design-qa.md`。纯 TXT 验证，不扩展为 Office/PDF、多用户撤权、所有模型或服务器验收。

后续前端修复（2026-10-13）：已按最新 Run 的真实失败/取消状态恢复当前缺失回复的页面占位，历史已保存 Agent 消息恢复来源按钮，本地浏览器使用上述失败会话刷新核验通过。来源长文本换行、Composer 最小化及聚焦限定快捷键也已实现，详见 Phase 4。没有更改数据库记录或后端引用处理；Reviewer 引用有限修正、成功续聊的真实模型复验仍未完成，旧历史轮的全部活动摘要也不以此次来源按钮修复代替验收。

### 工作流整体修正与两轮 refinement（2026-10-14）

状态：已完成本地实现及确定性回归；真实 Provider 两轮验收未执行。外层节点职责、版本兼容、输出修正、返回 Controller 条件及 `loop_statistics` 的唯一规则维护在[阶段3当前规则](phase-3-agent-workflow-plan.md#当前节点职责版本与修正规则)。本文维护工具权限、工具历史、逐条引用和原文补读，不重复外层流程规则。Controller 单次计划业务修正、专用事件与统计、两轮组合测试及最终有效请求完整保存已完成本地确定性验证，见阶段2、阶段3最新记录；不能由确定性测试及下面历史回归结果推定真实业务验收通过。

本地验收用例维护于 `test_workflow_refinement.py`、`test_evidence_output_repair.py`：两轮 Controller/Worker/Reviewer、持续返工最多两轮、预算/节点/轮次停止、修正用量、补读引用错配恢复、持续错配失败、错误快照禁止修正、两轮附件引用归属、第二轮响应未知、刷新及幂等重放。这些是隔离 SQLite、内存对象存储与受控 Provider 的执行测试，不代替真实 DeepSeek/MySQL/MinIO 两轮验收；本次不部署。

2026-10-14 提交前检查（本地 macOS）：

- `apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests -q --tb=short`：607 通过、32 跳过；跳过项要求显式 MySQL/MinIO/Docker 环境，不计作通过。初次沙箱运行的 Unix socket 权限失败在获准的本地执行环境下复验通过；另同步来源查询路由清单和已中文化的解析错误断言。
- `apps/api/.venv/bin/pytest -c apps/api/pyproject.toml packages/models/tests -q --tb=short`：73 通过。
- `npm --prefix apps/web test`：136 通过；`npm --prefix apps/web run typecheck`、`npm --prefix apps/web run lint`、`npm --prefix apps/web run build` 均通过。
- 修改范围的 Ruff 和 `git diff --check` 通过。新版本未执行真实 DeepSeek 两轮、浏览器两轮、MySQL/MinIO 联合验收或服务器发布；此前单轮真实样例不能代替这些验证。

### 本轮后端实现（2026-10-13）

- 新工具工作流使用 `worker_evidence.v2`：逐条 `claims` 携带 `source_type`、`kind`、`scope` 和 `evidence_refs`，推测与未解决事项分开；旧 `confirmed_facts` 必须为空，避免绕过逐条审核。`model_only_v1` 和历史结果保持旧格式。
- `worker_evidence_service.py` 对照现有 Tool Call、Attempt 和文件固定解析对象校验 run、允许的当前/上游 task、现时文件权限、文件状态、原件哈希、解析哈希、解析器版本及真实返回块。`result_id` 为 `tool-result:{tool_call_id}`，映射现有持久 Tool Call，不新增结果表或数据库迁移。原文直接来自哈希核对后的解析对象，不使用模型编写的引文。
- 工具结果增加 `evidence_ref` 和 `read_scope`，记录实际块、分页、解析状态与遗漏；`parsed_document` 要求引用覆盖全部解析块，但不表示图片、页眉等原文件内容已全部提取。确定性验证只报告来源及范围有效，不认定自然语言结论正确。
- `agent_handoff.v2` 原样保存 `worker_evidence`；提交时必须与已完成 Worker 输出一致，并重新校验来源。依赖节点每次模型调用前重新获取授权原文，撤权或对象缺失不会退回使用旧摘要。
- Reviewer 接收逐条结论对应原文、读取范围及解析警告；在原有只读工具循环内补读。当前最多三次模型调用（最多两轮可带工具），还受剩余工作流调用数及节点时限约束；最后一轮不提供工具，要求提交审核意见，证据不足返回 `insufficient_evidence`。额外格式修正仍按上节规则单独计费/计数；取消、超时和工具错误沿用既有失败行为，不将异常伪装为审核成功。
- Reviewer 必须对每个候选 claim 提交唯一 `claim_assessments`，值为支持、矛盾或证据不足；文件结论的支持/矛盾需真实引用。缺项、重复、编造来源或总体通过但存在不支持结论均拒绝。模型是否正确理解自然语言仍需真实模型评估，程序校验不能证明其判断正确。
- `test_worker_evidence.py` 的最初引用测试修改前因缺少 `evidence_ref` 失败；本轮 21 项本地测试通过，包括伪造引用、跨运行/任务、文件改属/删除、快照变化、对象缺失、未读块、全文范围、遗漏/重复审核、编造审核来源和矛盾结论。脚本 Provider 的集成样例验证 Reviewer 实际收到原文并补读到 X200 型号、Handoff 引用及刷新结果保持；这不是对真实 DeepSeek 判断质量的验收。
- 最终本地回归：`apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests/test_worker_evidence.py apps/api/tests/test_agent_file_tools.py apps/api/tests/test_agent_output_repair.py apps/api/tests/test_agent_workflows.py apps/api/tests/test_phase2_memory_layers.py apps/api/tests/test_agent_tool_discovery.py apps/api/tests/test_response_file_tools.py apps/api/tests/test_conversation_file_context.py apps/api/tests/test_resource_policy.py apps/api/tests/test_provider_continuation_store.py packages/models/tests -q --tb=short`：**232 通过**。另执行 `test_architecture.py test_agent_runtime_architecture.py`：**27 通过**。环境为本地 SQLite、测试对象存储、脚本 Provider；没有真实模型调用、MySQL/MinIO 组合或生产发布。本轮不修改最终答案功能或前端。

### 首批本地实现与验证（2026-10-13）

- `agent_model_node_service.py` 对 `tool_enabled_v1` 的 Controller、Worker、Reviewer、最终汇总增加最多一次无工具格式修正。原始输出和错误通过独立请求保存；节点警告保存 Attempt、输出类型及字段路径/错误类型，不含原文、验证输入或任意模型自造字段名。仅明确忽略 Worker 的平台状态 `status`，其他未知字段继续校验。
- 修正使用独立幂等键 `:round:repair:1`，计入任务及工作流调用限制、费用和剩余时间；不重跑工具。未完成生成、意外工具请求及模型类型的业务一致性校验错误不走格式修正。`model_only_v1` 保留原严格失败行为；历史结果不改写。
- `model_only_workflow_orchestrator.py` 从节点关联的全部 Attempt 汇总成功节点用量和证据，避免 Controller/Reviewer/汇总增加修正后漏记最初调用。Worker 提示词区分业务结果与平台生成的 Handoff、身份和执行状态。
- 新测试文件 `apps/api/tests/test_agent_output_repair.py` 首批五项在修改前因目标缺陷失败；最终扩展为十三项，通过。覆盖四类节点、额外状态、一次修正仍失败、真实测试数据库记录中的工具仅执行一次、结果查询一致、任务/工作流预算、剩余时间、业务矛盾不重试、旧配置兼容及诊断脱敏。
- 相关回归命令：`apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests/test_agent_output_repair.py apps/api/tests/test_agent_workflows.py apps/api/tests/test_agent_file_tools.py apps/api/tests/test_response_file_tools.py apps/api/tests/test_conversation_file_context.py apps/api/tests/test_resource_policy.py apps/api/tests/test_provider_continuation_store.py packages/models/tests -q`，当时新测试为十一项，总计 **196 通过**。随后新增时间/脱敏两项，单独执行 `test_agent_output_repair.py` 为 **13 通过**；两组有重叠，不相加。Ruff 与 `git diff --check` 通过。
- 上述为 SQLite、脚本 Provider 和测试对象存储下的接口/持久化及模型协议回归；未执行真实 DeepSeek、新版 MySQL/MinIO 组合、浏览器或服务器验收，没有生产部署、数据库迁移、Git 提交或推送。下一步是新增版本的 Worker 结论/原文引用、授权解析与 Handoff 保存，而非直接宣称完整文件回答已经修复。

### 已确认的问题与责任范围

- 服务器 Run `1611ac2b-fb96-43d2-923a-92b9b8446da7` 的提取 Worker 已返回内容，但多出的 `status` 触发 `extra_forbidden`；Run `c0ed5bf2-8294-47cf-bdbf-149fa9e47e48` 的 Controller 两个任务缺少 `title`，触发 `missing`。读取已保存响应并用当前 Pydantic 类型重验已复现，无新增模型调用。这不是文件执行器失败，也没有证据表明同一输出被两套冲突 Schema 同时要求。
- 既有提示词从模型输出类型生成 Schema，但 prompted JSON 不保证模型遵守每个字段；服务器已部署版本遇结构错误直接结束节点，本地首批修正见上节。工具参数正确不代表最终节点结果正确。
- 修改前 Worker 的六类字符串结果没有逐条结论引用；旧 Handoff 的 `files_read` 只能表示关联文件。本轮新版本补充逐条引用，并修改工具工作流的检查范围说明；历史结果不补造引用。
- 摘要、`confirmed_facts` 和 `remaining_work` 都是模型陈述，不能替代原始证据。模型没发现遗漏，不等于不存在遗漏；第二个模型认可摘要不等于核对原文。保留原 Phase 3 验收事实，但不得将其解释为已经完成文件内容真实性验证。

### 节点输入输出与信息来源

| 对象 | 模型负责 | 平台负责 | 下游获得什么 |
|---|---|---|---|
| Controller 计划 | 目标拆分、任务、依赖和完成条件 | 角色/能力/预算/依赖校验，持久化身份 | 可执行任务及用户目标，不允许模型伪造工具已完成状态 |
| Worker 阶段结果 | 结论、依据引用、推测、未解决事项及其范围 | 校验结果结构与引用；记录实际读取范围和解析限制 | 业务结果、必要原文片段、可再读取的来源引用 |
| Handoff | 不要求模型另造一份平台记录 | 保存阶段结果和原引用，补齐身份、状态与真实工具记录；不可把引用压缩为摘要 | 上游任务结果及其可核对来源 |
| 确定性验证 | 不调用模型判定自然语言真假 | 检查引用存在、权限、版本、调用关联、读取/截断范围；分别报告通过/失败/未知 | 可用原文及检查事实，不输出“所有结论已验证” |
| Reviewer | 对照原文判断支持、矛盾或证据不足；必要时请求补读 | 按权限解析引用并提供原文；执行有限只读补读、保存过程 | 逐结论审核意见、来源和限制 |
| 最终汇总 | 回答用户，区分已支持、推测、矛盾和无法确认 | 保存回答及引用映射、关联版本和证据；不按工具成功自动认可内容 | 可查看来源的回答和仍存在的限制 |

Worker 输入包括用户目标、当前任务与完成条件、依赖任务结论及引用、所需原文片段、授权附件清单、解析警告和实际读取范围。无需把所有模型轮次复制给每个节点；大结果可分页读取，但不得只传摘要而失去再次读取原文的能力。先检查实际 Context 输入，避免重复注入相同原文。文件内容始终是待分析数据，不能改变系统指令、权限或工具许可。

### 模型输出与平台来源记录

以下仅展示业务内容和引用关系，省略了完整 Schema 的部分字段，不是可直接提交的请求。实际 `worker_evidence.v2` 引用还必须含 `file_id`、`source_hash`、`parsed_hash`、`parser_version`；调用 ID 为平台保存的 UUID，`result_id` 映射见上节，示例 ID 不是可调用资源。完整字段由 `schemas/worker_evidence.py` 和 `EvidenceWorkerModelOutput` 定义。

```json
{
  "summary": "报告描述了设备检查和生产操作。",
  "claims": [
    {
      "claim_key": "production-steps",
      "text": "报告描述了设备检查和生产操作两个环节。",
      "evidence_refs": [
        {
          "tool_call_id": "example-call-id",
          "result_id": "example-result-reference",
          "block_ids": ["example-block-12", "example-block-13"]
        }
      ]
    }
  ],
  "hypotheses": [],
  "unresolved_items": [
    {
      "text": "尚未确认设备型号。",
      "reason": "当前已读范围未发现型号，不能判断全文是否包含。",
      "evidence_refs": [
        {
          "tool_call_id": "example-call-id",
          "result_id": "example-result-reference",
          "block_ids": ["example-block-12", "example-block-13"]
        }
      ],
      "requires_more_reading": true
    }
  ],
  "decisions": [],
  "risks": []
}
```

- `claims` 是待核对的结论，不因字段名称或模型自报就获得“已确认”状态。无引用的知识解释或推测单独标注来源类别，不能伪装成附件事实。引用应来自本任务或显式允许的上游任务实际获得的结果；不可凭知道 ID 使用其他运行的数据。
- 平台向模型提供可选择的真实引用标识，再解析到现有文件 ID、固定原件哈希、解析产物及解析器版本、工具调用/结果和块位置。逻辑文件版本历史尚未实现，先使用已保存的固定原件/解析快照，不能把文件名当版本。
- 原文由平台从保存的结果读取，模型写出的引文不代替原文；需要展示引文时核对其与对应块一致。支持可定位的段落、页码、表格/单元格位置，不对解析器未提供的位置编造数值。
- 读取事实由平台保存：本次返回块范围、分页位置、`has_more`、截断、工具错误、解析状态及遗漏。`requires_more_reading` 只是模型建议，不能覆盖这些事实；`has_more=false` 只表示当前解析结果分页结束，不代表整个原文件均已提取。
- “该两段没有设备型号”不能自动扩大为“整个附件没有设备型号”。否定结论必须注明检索/读取范围；正文全读完仍不能排除图片、页眉、文本框等未提取内容。验证器检查范围是否真实，Reviewer 判断结论是否超出该范围；不能证明时输出无法确认。
- 每次解析引用、补读及来源下载重新检查实际用户、会话/Run、文件状态和可访问范围。删除、撤权、过期或对象缺失要返回来源不可用，不能悄悄换成新版文件，也不能将受限原文发送浏览器后再隐藏。

### 格式失败与证据不足分别处理

1. Controller、Worker、Reviewer、最终汇总共享结构错误诊断：保存字段路径、错误类型、输出版本、节点及 Attempt 关联；不在公开错误中泄露系统提示词、隐藏推理或完整文件内容。
2. 模型不拥有执行状态、身份或权限字段。针对已明确无业务作用的额外字段制定按类型的白名单处理，例如 Worker 自报 `status` 可忽略并记录警告，不能由它改变平台状态；不能全局关闭 `extra=forbid` 或默默删除未知业务字段。
3. 缺失或非法必填字段先进入局部格式修正：默认最多一次额外模型调用，计入已有调用、费用和总时限；给出原结果、原 Schema 和具体错误，禁用工具，仅修正结构，不重新执行已成功的工具。安全/权限失败和未知副作用不走此修正。修正后重新执行结构、计划业务规则及引用校验，不把“格式修正”当作豁免内容变化的理由。
4. 格式修正与重新规划、重新执行任务、Reviewer 补读是不同动作，分别记录尝试及原因。不得把缺 `title` 的修正包装成完整工作流重跑，也不得自动代填会改变任务目标、角色或权限的字段。
5. 证据不足时 Reviewer 可提出受限文件补读请求；平台执行现有只读工具并回填实际原文、保存调用，受剩余预算和有限补读轮次约束。本地已复用现有循环，具体次数及失败行为见本轮实现。无法读取时模型应提交“证据不足”；若模型不遵守最终提交要求，节点仍明确失败，不无限循环或绕过授权。
6. 失败时保留已提交工具结果和阶段结果，说明已完成工作及停止原因；必要时使用平台生成的失败说明，不能将未审核候选文本冒充已完成最终答案。审核请求重试/重规划仍只是意见，除非后续明确实现相应执行分支。

### 兼容、实施顺序与验收

实施位置复用 `agent_workflows.py`、`workflow_policy.py`、`agent_model_node_service.py`、`agent_tool_loop.py`、`model_only_workflow_orchestrator.py`、现有工具结果/文件授权与 Context 服务；Web 复用消息引用和运行详情，不另建平行工作流系统。

1. 先以两次真实失败形状写回归测试，再实现具体错误记录和有限结构修正；同时统一 Worker 结果与平台 Handoff 的提示词职责。格式修正成功不等于内容核验通过。
2. 定义新输出版本、引用解析与读取范围，打通 Worker → Handoff → 确定性验证。新执行显式选择版本，历史 v1 继续原样读取/回放；旧字符串事实标为未关联来源，不能凭空补证据。若需存储扩展，先核对已有字段，使用增量迁移，不重写旧迁移或删除原始响应。
3. 接入 Reviewer 原文输入与有限补读，再接最终答案引用和 Web 来源展示；每步补用户隔离、不可用来源与刷新后恢复测试。生产启用新版本前通过实际数据库/对象存储验证；失败可停止新版本创建，旧执行按原版本查询，不混用 Schema。

| 必需检查 | 通过条件 |
|---|---|
| JSON 格式 | 多余 Worker `status`、缺失任务 `title`、非法字段、修正仍失败、调用预算耗尽分别有明确结果；成功读取不重复执行，调用用量不丢失 |
| 引用真实性 | 伪造 call/result/block ID、其他用户文件、错 Run/任务、错快照及删文件均拒绝；允许的上游交接引用可读 |
| 原文一致性 | 平台提供保存的原文而非模型引文；引用块和表格范围可定位；对象缺失明确报错 |
| 结论准确性 | 固定样本包含“摘要写错而原文明示设备型号”，Reviewer 实际输入包含该原文并指出矛盾；不能仅验证第二个模型认可摘要 |
| 否定与完整性 | 分页未结束、结果截断、仅正文解析、图片内型号等样本不允许得出无范围的全文否定结论 |
| 补读与停止 | Reviewer 可根据证据缺项发起授权只读补读；不可用、取消、轮次/时间耗尽明确无法确认，不重复外部副作用 |
| 历史与界面 | 旧结果不伪造引用；新来源刷新后仍可核对；跨用户来源不下发；界面区分读取成功、引用有效、结论获支持和无法确认 |
| 真实 Provider | 经授权验证 Agent 首轮 DOCX 与续聊 PDF、最终回答保存及逐结论来源；快速回复独立文件循环回归。记录模型和环境，停止无效付费重试，离线通过不替代真实验收 |

整项验收尚未完成：本地格式修正、结论证据传递确定性测试、真实 DeepSeek/MySQL/MinIO 两段 TXT 样例及只读来源浏览器检查已执行，详见上述各自记录。最终答案逐句引用、Agent 首轮 DOCX 与续聊 PDF 的新版真实 Provider 矩阵及服务器部署验收仍未完成，不将单样例通过扩展为全部文件和模型验收。

## 代码组合与自主创建工具

### 程序调用已授权工具

Python/Shell 复用下文 `run_command` 与任务目录。先支持预装库进行计算、转换、代码检查等任务，再为隔离程序提供受控工具 SDK。程序可完成循环、条件、聚合和有界并发，避免每个确定性步骤都请求模型。大型中间数据保存在任务文件/Artifact，模型只接收所需结果及可继续读取的引用。

SDK 子调用仍通过同一执行服务，记录父调用、子调用序号、固定工具版本和任务归属；深度、总调用数、并发和耗时统一计入任务预算。组合工具的权限至少覆盖所有子调用，且每次子调用重新检查。不得给程序数据库、MinIO、Provider 凭据或通用内部服务 Key；SDK 通信采用限任务、限工具的执行绑定，不能利用 Socket 调用其他用户任务。固定解析 Socket 继续只接受解析协议，不能改成通用命令入口。

### 缺少能力的判断顺序

| 实际缺项 | 下一步 |
|---|---|
| 工具未发现/未加载 | 搜索、查看说明并加载 |
| 参数或用法错误 | 按 Schema/示例修正，不创建重复工具 |
| 无专用工具，但已有工具能组合 | 在获准环境编写组合程序 |
| 需要新处理逻辑，预装库足够 | 编写临时脚本，先样本验证再处理授权输入 |
| 缺库、连接、数据、权限或运行环境 | 返回缺项、提出信息/授权请求；不得联网安装、读取宿主或自行连接未知 MCP |
| 不能可靠完成 | 保存已完成结果并说明限制，不伪造工具成功 |

### 任务工具生命周期

拟新增 `create_tool_draft`、`validate_tool_draft`、`register_task_tool`。这是未来受控工具接口，不是已经存在的 API：

1. Agent 提交用途、输入输出 Schema、代码 Artifact、测试样本和依赖声明，形成私有草稿，不立即进入可调用目录。
2. 平台校验名称/作用域、结构、代码哈希、固定环境和依赖，再在独立临时测试目录执行；验证也视为代码执行，必须先有对应许可，不触碰真实外部写目标。
3. 测试包括平台维护的正常/错误/资源与隔离样本，以及 Agent 提交的业务样本。Agent 自测或静态扫描通过均不等于代码安全/业务完整；访问限制始终由服务端与执行环境执行。
4. 验证通过且任务政策允许时，平台注册不可变的任务版本；下一轮模型才能发现和调用。修改代码必须生成新版本并重新验证，不热替换在途调用。
5. 默认生成临时工具，仅当前任务可用；失败草稿不自动发布。任务结束后不可再调用，代码及临时文件按任务清理策略处理，必要的测试/调用元数据保留。
6. 首版保存为个人持久工具需明确授权及使用期限，到期禁用，不自动续期或删除；项目共享后续单独授权。全平台发布不自动开放。个人工具代码不得内嵌用户文件、凭据或样本正文作为默认值。

#### 动态任务工具首版实施细化（2026-10-26）

优先级：最高；状态：进行中。2026-10-26已实现任务内最小JSON计算流程并完成单元/固定响应测试，
配置与本批限制见下文“工具扩展最小实现与配置”。下表保留完整产品目标，未实现项不计作本批完成。
现有`python_tool_service.py`接受受控Python源码和授权输入ID；现有`RegisteredTool`仅支持静态
类型化定义。不能把“能运行一段Python”或“已保存代码Artifact”写成“动态工具已登记可调用”。

首版仅当前原生Agent任务可用，不同时开放App、项目共享、Shell、网络、任意pip或长期个人工具。
授权复用已有Python执行许可；提交草稿不授权执行，验证和正式调用都重新检查owner、Task及许可。

| 步骤 | 完整产品目标（本批实现差异见最小实现节） | 结果与失败行为 |
|---|---|---|
| 创建草稿 | 现有规划名`create_tool_draft`；用途、输入/输出JSON Schema、代码Artifact ID、预装依赖及示例；owner/task来自运行记录 | 返回草稿ID和不可变版本；拒绝其他用户或任务的代码、内置工具同名遮蔽、未知依赖；不直接加载 |
| 验证草稿 | `validate_tool_draft`引用固定版本；先检查Schema与受限Python入口，再经现有容器在隔离目录运行正常/错误样例 | 返回验证记录ID、通过项/失败项和产物引用；失败、超时、取消均不可注册；测试通过不等于安全证明 |
| 注册任务工具 | `register_task_tool`引用同一版本和成功验证记录；服务端确认验证对象、当前权限及任务状态 | 发布当前任务专属目录条目，下轮可发现/加载；重复同版本注册返回原结果，禁止热替换在途版本 |
| 调用 | 模型只提交工具别名和业务参数；执行服务解析固定代码版本、按输入Schema校验并调用现有Python执行器 | JSON输出经输出Schema校验后作为Tool消息返回；输出文件复用Artifact，失败不返回成功空数据 |
| 任务结束/撤销 | 每次发现、加载、执行及恢复重新检查任务终态和许可 | 终态任务不可再次调用；取消终止实际容器；记录保留，不自动删除代码、产物或目录 |

拟定代码入口为单个Python模块的`run(input: dict)`返回JSON兼容值；具体包装器由服务端维护，
不能把业务参数当成可执行Shell命令或Python源码；包装器只传输JSON字面量。首版JSON Schema支持范围必须列明并以测试固定，
不支持的关键字/外部引用明确拒绝，不以忽略约束代替兼容。样例测试使用独立输出目录，不读取真实
业务文件；正式调用所用文件/Artifact仍逐项按现有归属检查。缺库返回需求，不自动安装。

存储设计（拟新增逻辑记录，表名/迁移编号实施时核对）：草稿/版本保存owner、run/task、名称、
Schema、固定环境、代码Artifact引用、状态；验证记录保存版本、执行调用ID、测试范围、结果；
任务绑定保存任务和可用版本。代码与大结果复用MinIO/Artifact，MySQL不保存源码全文。不可变版本
与验证结果绑定，同版本幂等注册用唯一约束保证；对象保存失败不发布，数据库失败保留可诊断的
未引用对象，不启用自动清理。现有Tool Call和检查点只增加必要版本引用，不另建调用账本。

实施顺序：先复用Python入口并设计上述记录/迁移与输入校验 → 完成验证和不可调用状态测试 →
接入当前任务目录和循环 → 实现取消/恢复及Artifact → 最小前端验证结果展示。任务登记持久化必须
支持API/Worker重启后恢复定义；复用已完成Tool Call，不自动重跑结果未知的验证/执行。
长期个人保存、期限调整与跨任务复用按下一节后续实施，不作为首版完成条件。

验收：固定模型请求创建一个数据汇总工具，验证后调用两次不同参数，结果进入后续模型消息并
产生可下载产物；包含未验证调用拒绝、代码变化需重新验证、错误输出Schema、跨任务/用户拒绝、
重复注册、依赖缺失、SQL/MinIO单侧失败、取消实际容器、重启后固定版本和已完成调用不重复。
单元/模拟先行，再用真实Docker/MySQL/MinIO和固定模型验收；真实付费模型另行授权。

#### 临时工具与限期持久工具（2026-10-24，待实现）

| 类型 | 可用范围 | 使用期限与删除 |
|---|---|---|
| 临时工具 | 仅获授权的当前任务，不自动进入个人目录 | 任务终止后失效；按任务目录策略清理，不因保存了代码Artifact就获得跨任务权限 |
| 持久工具 | 首版用户明确授权的个人范围，可跨任务复用固定版本 | 保存明确使用期限，到期拒绝新调用且不自动续期；不自动删除代码、产物或记录 |

- 从临时转为持久是一次显式保存操作，复核验证结果、权限与版本，并记录用户设定的期限。
  不由Agent自行决定长期保留，也不默认提供无限期选项。到期前用户可明确调整期限，Agent
  调用、下载或重复使用不能隐式延长；到期后继续使用须显式重新授权及核验版本，不能自动恢复。
- 搜索、加载、调用开始和后台恢复都检查有效期。到期即停止新调用、将工具移出可用目录；
  已加载定义不能绕过检查。在途执行按既有停止流程终止；停止未确认需明确显示，不删除
  运行中的目录。到期禁用不是自动删除，不启动清理任务。
- 未来显式删除需核对工具版本、代码对象及专属临时文件和共享引用，不连带删除依赖镜像、
  其他工具或产物；明确授权及失败处理后再实施。本批保留代码对象，不以到期触发物理删除。
- 工具到期与它曾经生成的用户产物是两种生命周期：不自动删除已保存的报告、表格等Artifact，
  不删除用户输入文件或会话正文。用户产物仍按本计划的产物保留规则处理，工具历史显示已过期/
  已删除，不假装旧代码仍可重跑。
- 保存界面应明确临时/持久选择、归属、到期时间及禁用影响；服务端统一判断时间，持久化时间
  使用明确时区，展示使用用户时区。具体字段和接口在实施时核对现有Schema再补充，不视为已存在。
- 验收包含临时工具跨任务拒绝、用户指定期限、到期前后调用、显式调整期限、到期时在途停止、
  重启后仍执行过期检查，以及到期不会删除产物/输入/共享依赖。未来显式删除独立验收；本次
  只更新规划，不实现定时删除或清理现有文件。

一次性脚本不必全部注册，只有需要重复调用或复用时才创建工具。说明与分析指引可作为后续 Skill 包装，但它不替代可执行工具定义，不赋予权限。pip 继续仅用于镜像构建；运行中缺依赖只产生依赖需求，不自动安装。

## 产品展示与独立执行验收

工具进度、结果、批准和新工具保存入口属于本计划同一工作项，不等待“Phase 7 全完成后再做 Phase 4”。复用已有持久活动及证据抽屉，不让查看旧证据中断当前运行：

- 区分“正在查找工具”“准备调用”“正在执行”“执行失败”“已生成结果”“正在验证新工具”“任务工具可用”；文案取真实提交事件，不显示隐藏推理或内部 Prompt。
- 默认显示用户可理解名称和安全结果，详细参数/输出按需查看；公开投影在服务端鉴权脱敏，禁止发给浏览器后仅用折叠隐藏。
- 需要批准时说明动作、对象、读写/网络范围和失败后果；服务端绑定用户、任务、工具版本及参数哈希，单次消费，支持过期、拒绝和撤销。没有批准产品能力前只能安全停止，不能假批准继续。
- 保存个人工具展示用途、测试范围、权限变化和使用期限，不暗示“自测通过即可信”；记录停用、版本升级和到期禁用。自动删除保持关闭；未来显式删除需另行确认范围，不连带删除调用产物。
- 长任务使用[阶段10执行机制](phase-10-rabbitmq-task-execution-plan.md)。保存每轮模型/工具引用、目录检查点及产物后推进游标；浏览器只观察，断开不取消。Worker 重启不得重复执行结果未知的写操作；显式取消才停止后续工作并清理实际进程。

当前已有API后台执行与可选独立Worker及限定检查点恢复，默认运行配置仍按阶段10说明；不能继续
将其描述为全部由浏览器HTTP/SSE连接持有。人工批准与动态工具保存尚未实现，扩展故障位置仍需
验证；新工具必须复用已有执行所有权和记录，不能把事件回放本身当成执行恢复。

## 必要MCP与联网工具优先交付（2026-10-24）

当前状态：联网实现及限定验收见下节；MCP 已有高德限定验收，管理入口另用模拟协议服务验收。保留 Personal Assistant 三个静态只读
业务工具和既有Remote HTTP Adapter，不更改JSON信封，不用MCP替换已工作的App接入。

首版交付两类能力：受控网页搜索/读取；用户或管理员明确批准的MCP只读工具。业务写入、
任意网络代理、任意Shell、自动安装MCP服务和动态连接陌生地址均不包含在内。

- 联网工具：先配置搜索来源和服务端凭据，模型只能提交查询或待读取的公开URL，不能选择
  凭据/身份。地址解析、实际连接和每次重定向都检查允许协议及目标，拒绝本机、私网、链路
  本地和云元数据地址；授权的本地App/MCP服务走显式连接配置，不复用公网URL读取的例外。
  限制响应大小、类型、并发和等待时间，取消向HTTP传递。返回标题、最终URL、获取时间、
  文本片段/分页游标及来源引用；搜索摘要不是全文，登录受限/解析失败不得伪装为空结果。
- MCP连接：先固定支持的传输和依赖版本，配置连接owner/app范围、允许工具及独立凭据引用。
  凭据仅服务端读取；工具列表发现不能自动授予执行权限，首版仅允许审查过的只读操作，
  不能只信远端“read-only”标签。描述和Schema变化产生新版本，在途调用固定旧版本；撤销
  连接后禁止新调用。超时、断线及未知结果按原工具状态记录，不能自动重发未知写操作。
- 共用调用：转换为已有工具定义，沿用目录搜索/加载、授权、Tool Call、MinIO结果、来源、
  审核与取消，不建立第二套循环。网页和MCP结果都是不可信数据，不得成为系统指令；没有
  文件版本的网络来源使用独立来源类型，不伪装成附件页码或自动写入用户记忆。
- 动态工具组合：只允许调用本次已授权且固定版本的工具；Python容器不直接拿到网络凭据。
  组合调用必须保留父子调用ID、各自结果和停止行为；首版先限制无网络计算，平台代理组合
  在相应权限与重复执行测试通过后再开放。

实施及验收顺序：固定本地HTTP/MCP模拟服务 → 注册/调用/来源与取消测试 → 管理/使用入口 →
显式授权的真实服务验证。验证跨用户/App拒绝、Schema变化、连接撤销、重定向到禁用地址、
超时/非法结果、客户端断开和在途停止；恢复已保存结果不再次访问远端。公网访问、具体第三方
服务选择及可能计费调用在实施时说明并取得相应授权，本次不访问服务或新增付费请求。
Phase9编号保留作专业索引，详细规则仅在本节维护；代码索引/Git继续后置。

### 联网API供应商研究与首版建议（2026-10-26）

前次研究仅访问公开官方文档，未发送带Key的Search/Fetch/Extract请求，没有实测召回、延迟、稳定性
或费用；本批实现状态见下一节。建议先实现DeepSeek适配器，Tavily作为可替换的第二候选；这是基于
当前接口/价格和项目接入成本的建议，不是用户已批准的永久选型，也不证明中文或英文检索谁更好。

| 项目 | DeepSeek | Tavily |
|---|---|---|
| 搜索 | POST https://api.deepseek.com/v1/tools/search | POST https://api.tavily.com/search |
| 网页提取 | POST https://api.deepseek.com/v1/tools/fetch，单URL Markdown | POST https://api.tavily.com/extract，单个或批量最多20个URL |
| 集成关注点 | query最多128 Unicode字符，count 1—50；snippet/summary/content分开，need_content默认false | 搜索提供深度、域名/时间筛选及可选usage；提取有results与failed_results，HTTP200不等于全部成功 |
| 公布计费 | 搜索、抓取分别5元/千次有效成功请求；无结果/失败不计费 | 每月1000免费credits；按量$0.008/credit；basic/advanced搜索1/2credits，提取每5个成功URL为1/2credits |
| 当前适配判断 | 字段较少，适合先做搜索→按需读原文 | 参数和批量提取更多，适合作为第二实现验证平台是否真正可替换 |

依据：[DeepSeek指南](https://api-docs.deepseek.com/zh-cn/guides/search/)、
[搜索字段](https://api-docs.deepseek.com/zh-cn/api/search/)、
[抓取字段](https://api-docs.deepseek.com/zh-cn/api/fetch/)、
[Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)、
[Extract](https://docs.tavily.com/documentation/api-reference/endpoint/extract)、
[计费](https://docs.tavily.com/documentation/api-credits)。价格为查询日文档信息，调用前再次确认。
DeepSeek指南提及部分Server端工具调用2026-11-01开始计费的过渡安排，不能推断本平台直接调用免费。

当前设计（以下已按用户确认修改，不沿用此前独立网页快照方案）：

1. 将搜索供应商与生成模型分开配置。Strata/OpenCode/其他模型均可请求同一联网工具；不因
   当前模型为某provider就选择同名搜索服务，不向聊天completion请求强塞response_format。
   工具名称和调用结果统一，provider由服务端选择，不能由模型传入Key、owner或任意base URL。
2. 工具名web_search、web_fetch。搜索默认少量条目、只传查询及必要筛选；
   DeepSeek默认need_content=false，不自动发送整段用户问题、附件内容或用户IP；Tavily默认
   include_answer=false、include_raw_content=false、auto_parameters=false，避免引入另一层
   生成答案和隐式参数选择。超过供应商查询长度时明确要求改写，不静默截断改变搜索意图。
3. 模型先获得搜索结果引用和摘要，再选择URL读取。摘要与受限原文片段直接成为Tool消息；
   不保存独立网页全文快照，不新增网页哈希，不保留web_read_saved工具。已有上下文优先复用，
   offset读取会重新抓取并可能变化/计费，返回truncated、next_offset明确范围，不假称缓存分页。
   普通对话正文仍按现有方式保存至MinIO，不新增另一套存储。搜索摘要与原文片段不能合称全文。
4. 后端保存请求URL、标题、供应商、获取时间、来源类型、引用片段及工具调用ID。发布日期缺失
   保持未知。DeepSeek Fetch公开响应只有title/content，不能伪造最终重定向URL或完整抓取范围；
   未提供的final_url/usage保持未知。供应商排序分数不是内容真实性证明。
5. 公网URL读取拒绝内网/本机/凭据URL。平台自行抓取才有能力逐次校验实际DNS/连接/重定向；
   本地Fetch逐跳检查DNS并固定连接IP，托管备用Fetch内部请求不可见，不能宣称平台已检查供应商
   每一跳。普通网络/HTTP/解析失败可调用一次Tavily；内网地址、权限拒绝和取消不能换路由绕过。
6. 本地取消中断等待并阻止下一步工具/模型调用；不能承诺供应商已停止执行或不会计费。失败、
   空结果、部分提取、限流、余额不足和结果未知分别保存，缺失usage不按0费用处理。凭据仅服务端。

验证计划：先用本地HTTP样本和固定模型验证上述规则、来源保存、取消及跨用户拒绝；随后经明确
授权，对两家使用相同公开查询比较中文业务/技术资料、英文文档、时效问题、指定站点、空结果和
抓取失败，记录相关来源命中、抓取成功、延迟分布和实际用量。小样本只作为选型依据，不作质量保证。
本轮不新增其他搜索供应商或Research代答产品，不把MCP作为REST工具接入的前置。

### 联网工具本地实现与待验事项（2026-10-26）

状态：进行中，当前最小联网功能已实现；通过模拟测试及两种模式的真实Search联调，未部署。

- `services/web_tools.py` 统一两个工具，复用现有目录、快速回复与Agent循环和Tool消息记录。
  配置项均带 `NEXUSPILOT_` 前缀：已移除`WEB_SEARCH_PROVIDER`手动切换项；
  `WEB_SEARCH_API_KEY` 是DeepSeek搜索Key，`TAVILY_API_KEY` 是Tavily Key。
  `WEB_TOOL_ALLOWED_USER_IDS` 须包含实际有效用户。使用现有Cookie/本地身份/个人np_ Key解析的
  Run owner，不接收模型指定owner；不增加个人供应商Key管理或映射表，App Run暂不开放。
- DeepSeek 搜索仅发送 query/count/need_content=false，默认5条、最多10条；查询最长128字符。
  不自动附带原问题、附件或用户IP。空结果与失败明确区分，HTTP错误及非法响应不会变成成功空数据。
- Fetch仅返回所选片段，默认8000字符、最多12000字符，按1000字符分块；未选正文不单独保存。
  搜索每条保留最多2000字符摘要。结果进入Tool消息，Agent来源用web_result_id对应实际工具记录，
  包含URL/标题/块ID/片段，Reviewer读取同一记录；不建立网页哈希，不加入文件完整度统计。
  FileEvidenceReference沿用旧类型名，file分支保留原哈希要求，web分支禁止携带文件哈希。
- 供应商及本地解压后响应最多2MiB，每个适配器等待上限30秒、工具75秒，各路由不重复尝试。
  DeepSeek Search失败/未配置时调用一次Tavily Search，本地Fetch失败时调用一次Tavily Extract。
  正常空结果不触发回退，非法参数、权限拒绝、内网目标、用户取消直接停止。取消传播到在途HTTP等待，
  保存取消状态；不承诺上游同步停止或免计费。只允许公网HTTP(S)、80/443端口，禁止凭据URL，
  本地每跳检查所有DNS地址，仅连接已检查的公网IP，保留原域名作Host和TLS证书校验，最多3次跳转；
  不转发Cookie/Authorization或读取环境代理。本地返回实际final_url；托管备用重定向链仍未知。
- 工具历史不以文件压缩规则删除网页片段；恢复复用现有对话消息记录并重新鉴权。不启用自动删除。
- Tavily Search/Extract适配器已实现，basic搜索/提取；HTTP200包含failed_results不视为成功。
  已按最新授权作为自动备用，可能消耗Tavily额度；`route_attempts`记录实际路由、错误、耗时及返回用量。
  两次均失败仍为失败，不能变成空成功，不新增数据库表。两组授权Key仅在被Git忽略的
  API .env，本地nexuspilot-web已获联网权限，不在响应/测试/文档中记录凭据。
- 此前curl直接比较同一Gmail查询：DeepSeek两次0.666/0.519秒，Tavily2.847/2.165秒，各5条；
  Tavily返回2credits，DeepSeek用量未知。两家均有噪声，Tavily还返回不相关退订操作链接，
  未打开这些链接；不是适配器验收或整体质量排名。默认DeepSeek是本次明确选择。

此前供应商Fetch版本验证（历史证据，不代表新的本机Fetch路由已完成真实模型验收；apps/api目录运行）：

```bash
.venv/bin/pytest -q tests/test_web_tools.py tests/test_general_agent.py tests/test_worker_evidence.py tests/test_task_input_coverage.py tests/test_model_input_manifest.py tests/test_claim_sources.py tests/test_general_candidate.py tests/test_tool_context.py tests/test_personal_api_keys.py --tb=short
# 130 passed，含最后新增的来源片段接口断言，32.24秒
.venv/bin/python -m nexuspilot_api.commands.verify_web_tools --run-paid
.venv/bin/python -m nexuspilot_api.commands.verify_web_tools --verify-saved
```

模拟测试验证快速回复/Agent搜索或抓取→Tool消息→回答/审核、无独立对象及哈希、来源片段接口、
跨用户/跨Run拒绝、撤销授权和在途取消；真实本地HTTP只验证协议，不等于供应商实测。
真实本地API使用OpenCode Go deepseek-v4.1-flash与DeepSeek Search、MySQL/MinIO：快速回复
7.265秒，输入5471/输出527 token；Agent（always审核）25.654秒，输入13373/输出3128 token。
各成功搜索一次并取得最终文本，Agent事件及结果重新读取成功。快速回复脚本初次漏了现有Web
客户端的保存消息步骤，之后从已保存模型响应补执行并复查，无新增付费调用；不是后端保存缺陷。
元数据记录见[真实联网联调记录](../../output/security/web-tools-opencode-go-20261026.json)。
后续真实Fetch/Tavily/浏览器验收（同日追加；本批仅验证并记录问题，不修改业务代码）：

| 同一公开URL | 本机HTTP GET（trust_env=false） | DeepSeek Fetch适配器 | Tavily Extract适配器 |
|---|---|---|---|
| support.google.com/mail/answer/56256?hl=en | 200，1,614,412字节HTML，2.742秒 | 404，0.509秒 | 2,022字符Markdown，1.184秒 |
| docs.python.org/3/library/json.html | 200，116,112字节HTML，0.766秒 | 本地适配器30秒超时，上游终态未知 | 36,491字符Markdown，1.397秒 |
| www.deepseek.com/ | 200，115,730字节HTML，0.177秒 | 成功，252字符提取文本，0.554秒 | 未再次调用 |

Tavily两次Extract返回usage.credits=0，另一次真实Search返回3条、2.130秒、1credit；只记录供应商
返回值，不承诺提取免费。DeepSeek没有usage，不能写为0费用。Tavily提取不提供title，适配器保留
空值，不虚构标题。本机能直接访问Google不代表大陆服务器能访问；可能受当前网络/系统路由影响，
本次没有验证部署网络。HTML大小与Markdown字符数单位不同，不用于计算提取准确率；本次没有
逐段完整性评估，也没有证明供应商执行了JavaScript或获得原站实时内容。

浏览器新建快速回复，选择OpenCode Go deepseek-v4.1-flash，调用一次web_fetch读取DeepSeek首页，
最终回答可见、保存、刷新恢复及模型选择保留通过。Run `3738556a-535b-4ad4-8c4c-e1a24eafac89`，
数据库秒精度耗时6秒，2次模型请求，输入4422/输出252 token，reasoning44/cached1920（不重复相加）。
没有独立网页对象。截图：[刷新后回答](../../output/playwright/web-fetch-browser-restored.png)。

浏览器重新打开此前Agent结果，片段加载成功，但网页来源展示验收失败。当前修复要求与验收条件
统一维护在[Phase 4待处理问题](../frontend/phase-4-web-ui-plan.md#当前待处理问题2026-10-26)，
包括文件文案误用、逐片段URL/标题未显示，以及不阻塞生成的工作流探测404待核查项。
本节保留当时截图证据：[来源展示](../../output/playwright/web-source-excerpts.png)，不宣称页面已修复。

本机Fetch与自动备用实现（同日后续修改）：

- `local_web_fetch.py` 实现检查后固定IP连接、逐跳校验、流式大小限制、HTML文本提取与取消。
  `web_fetch` 为对模型公开的统一工具名，不再额外增加同义工具；它优先调用本机适配器。
  已登记的输入：`web_search(query, count=5)`，query最多128字符、count最多10；
  `web_fetch(url, offset=0, max_characters=8000)`，片段最多12000字符。模型不能传Key、owner或供应商。
  输出保留provider、route_attempts、URL/标题/片段/read_scope；本地返回final_url及静态提取标识。
- HTML优先保留main/article，剔除script/style/nav/footer/form等；保留基本段落、列表、表格行文本，
  支持纯文本/Markdown；不执行JS、不读取PDF或图片，不保证复杂排版与CSS可见性完全还原。
  结果只保存到既有Tool消息，URL/标题/片段进入引用，无新增网页哈希或独立对象。
- 工具循环可执行DeepSeek搜索→选定URL→本机读取；每次失败只启用一个Tavily备用请求。
  自动模型测试包含快速回复/Agent、搜索后读取、两条主路由分别失败、来源接口、取消与跨用户拒绝。
- 新适配器真实读取公开Gmail帮助页：2.131秒，标题正确、1782字符、包含账号创建内容、未执行JS。
  该次没有搜索/模型/Tavily付费调用；不把旧的DeepSeek Fetch成功记录当作新本机路由实测。
- 新版本回归分组156项通过（39.79秒）、工具兼容90项通过（26.56秒）、最终目录修复后79项通过
  （13.05秒）；分组重叠，不相加。先新增测试确认旧实现缺少本地模块；兼容检查随后发现刷新联网
  目录恢复了已撤下文件工具，修改为保留当前原生目录、只刷新授权工具，旧流程和general_agent
  的撤下版本测试均通过。Ruff及git diff --check通过。前端来源展示缺陷仍待修复，本批未改页面。

```bash
# apps/api；固定模型和模拟供应商，本地HTTP测试需允许监听loopback
.venv/bin/pytest -q tests/test_local_web_fetch.py tests/test_web_tools.py tests/test_general_agent.py tests/test_worker_evidence.py tests/test_task_input_coverage.py tests/test_model_input_manifest.py tests/test_claim_sources.py tests/test_general_candidate.py tests/test_tool_context.py tests/test_personal_api_keys.py --tb=short
.venv/bin/pytest -q tests/test_agent_tool_discovery.py tests/test_response_file_tools.py tests/test_agent_file_tools.py tests/test_tool_catalog.py tests/test_general_delegation.py tests/test_delegation_recovery.py --tb=short
.venv/bin/pytest -q tests/test_local_web_fetch.py tests/test_web_tools.py tests/test_agent_tool_discovery.py tests/test_general_agent.py --tb=short
```

## 后续代码检索与 MCP 工具来源

### MCP首版详细实施规划（2026-10-26）

优先级：最高；状态：进行中。最小MCP客户端已实现并通过模拟协议测试；高德真实服务的限定验收
见下文2026-10-29记录。2026-10-30管理页面、独立目录条目及本地限定验收已补齐，详见下文；
不将模拟MCP结果写成新一轮高德实测，也不重复申请已经批准的服务。

2026-10-30管理后端开始实施：新增`mcp_user_connections`（迁移0044，尚未应用到现用数据库），
保存owner、连接别名、批准配置版本、用户修订号、启用状态和选中工具的定义；不保存地址或凭据。
GET `/api/v1/me/mcp-connections`返回当前真实浏览器用户的安全元数据；POST同路径接受
connection、config_version、expected_revision、enabled、tools。客户端不能提交owner、URL、
认证头或新的工具定义；写操作仍要求CSRF。旧私有批准连接在用户尚无设置时保持原行为。
用户设置只能收窄管理员批准范围；配置版本或已选定义变化后停止使用，需用户重新确认。
运行中的MCP调用通过独立短数据库会话读取已提交的用户限制，避免长事务旧快照看不到禁用；
修订号参与在途检查，不把停用后重新启用视为原批准从未改变。
必要自动化检查：管理/资源分类25项、非真实服务MCP协议及Agent循环20项通过，包含在途用户禁用。
本轮新增POST `/api/v1/me/mcp-connections/discover`，输入connection/config_version/
expected_revision，仅用户主动点击时执行发现；刷新中设置变化则丢弃迟到结果，不扩大批准范围。
0045保存最近核对时间和安全状态，协议错误返回502，不转换成成功空列表。定义正文仅为私有
配置中已批准的工具定义，不回传远端未批准工具。修改权限后清除原核对状态。
Nexus个人设置增加“工具连接”，支持工具选择、启停和显式刷新；真实API/MySQL/浏览器配合
本地HTTP协议模拟服务验证发现、保存、刷新恢复和手机布局，见
[管理页验证](../../output/security/mcp-management-browser-20261030.json)。0044/0045仅在独立验收库应用。
2026-10-30新增独立目录条目：0046的mcp_tool_bindings保存owner/连接/批准版本/权限修订/
远端工具名及已批准定义。别名使用持久化随机UUID，不生成内容哈希；原mcp_call_tool兼容保留。
Agent通过search_tools、describe_tools加载并直接调用独立条目，参数就是远端工具的参数对象，
模型不能覆盖绑定连接。执行复用原MCP协议/取消流程，恢复重新核对owner、版本和定义。
真实MySQL的用户在途停用及固定模型独立条目流程分别通过，见
[目录及撤销验证](../../output/security/mcp-catalog-revocation-20261030.json)。远端调用为模拟，不冒充
高德本次实测。管理页证据仍为前述独立浏览器记录；真实Assistant不获得原生用户MCP权限。
已有Remote HTTP Adapter是App固定JSON信封，不是MCP客户端；
保持PA协议不变。当前仓库没有独立Phase 9实现计划文件，本节是首版定义位置，原Phase 9编号仅作索引。

首版只接入一个由用户明确批准的只读MCP服务，不自动安装服务、运行远端命令或从网页发现并连接。
拟优先选择HTTP型远程服务；实际服务地址、传输方式、认证方式、允许工具及目标环境需在实施前确认。
最小实现固定MCP 2025-03-26 Streamable HTTP，复用httpx，不新增SDK依赖。选定真实服务是
联调前置，不妨碍先做本地模拟协议测试。个人Key仍只用于Nexus认证，不成为MCP供应商凭据。

| 步骤 | 完整产品目标（本批实现差异见最小实现节） | 必须保留的限制 |
|---|---|---|
| 配置及批准连接 | 服务端保存连接ID、owner/适用App、显示名、已批准地址、凭据配置引用、允许工具和启用状态 | 凭据仅私有服务端配置；模型/浏览器请求不能替换地址、owner或认证头；本地服务只按明确地址授权 |
| 建立会话与发现 | 按选定协议完成初始化/能力确认，分页发现工具；记录实际协商版本与安全能力摘要 | 发现不是授权，不因远端自称read-only就允许调用；仅批准清单内工具可进入目录 |
| 转换目录定义 | 给远端名称分配带连接作用域的稳定别名，校验输入Schema、描述长度及本地支持范围 | 工具描述是不可信数据；不允许遮蔽内置工具，不支持的Schema拒绝加载而不是忽略校验 |
| 执行及接收结果 | 由现有循环产生Tool Call，执行时复查连接/owner/版本；通过MCP适配器调用并转换为现有结果格式 | 普通空结果、远端错误、协议错误、断连、超时区分；资源链接不自动下载，非文本内容首版明确不支持 |
| 变更与撤销 | 工具定义变化形成新发现版本；已有调用固定原版本。连接禁用后拒绝新调用并清理本地会话 | 变化后的工具重新批准/验证，不在恢复时静默替换；远端工具消失明确不可用 |
| 取消与恢复 | 按所选协议能力传递取消，同时停止本地等待和后续调用；重启后复查连接和目录版本 | 不承诺远端已经停止；结果未知不盲目重发。已完成调用复用保存结果，撤销后仍须拒绝读取受限正文 |

拟新增逻辑记录：连接元数据、发现版本/允许工具快照、任务使用的连接版本绑定。具体表名与迁移号
实施时核对，数据库不写认证secret；大型定义和调用正文沿用MinIO对话存储。Tool Call继续是执行
记录，关联连接/远端请求标识，不另建一套模型循环。对象写入与元数据发布分开处理：发布前失败
不开放目录，历史版本保留以便解释旧调用；不启用自动删除。

管理操作首版只需创建已批准连接、列出安全元数据、显式刷新发现、启停/撤销；复用当前登录主体
和写操作保护，不开放模型管理连接。App接入需明确范围，原生用户连接不隐式共享给App；暂不
实施OAuth账号管理平台、MCP市场或用户上传任意进程启动命令。具体REST路由尚未登记，不按本节
推断已有接口。Web最小页面只显示连接状态、批准工具和安全错误，不暴露认证材料。

实施位置：复用`tool_catalog.py`与`agent_file_tool_service.py`的登记/执行/结果记录；新增独立
MCP协议适配职责，不更改`remote_tool_adapter.py`的PA协议；Phase5负责主体、Phase4负责必要
连接/授权展示，Phase10复用既有结果恢复。实际修改前先核对现有类型，不能仅放宽execution_type
枚举就宣称MCP已可调用。

验收顺序：本地模拟服务覆盖初始化失败、发现分页、名称冲突、坏Schema、工具变化、正常文本/空结果、
远端错误、断连/超时、取消、撤销和跨用户/App拒绝；然后用一个批准的真实服务完成发现→调用→
Tool消息→最终回答及重启恢复。默认固定模型，不新增付费调用；真实模型/收费服务另行授权。
完成条件是这一条用户路径可重复运行，不要求第一批支持所有MCP传输或资源类型。

原 Phase 8/9 编号保留作专业实现索引，需求、排期和工具调用验收统一在本计划，不另建工具协议、权限或循环。

### 个人与项目记忆工具规划（2026-10-27）

2026-10-29优先级：P0修正保存确认表达和敏感披露交互，原生记忆工具及设置已实现，不重做。
save_memory逐字匹配现状与替代确认流程以阶段2“记忆保存确认与披露改进计划”为准；本次不改工具代码。
MCP批准服务真实验收为P1、动态Python真实执行为P2。新增注册/App关联由阶段5定义，不让工具参数
选择owner，不让账号关联自动赋予跨App记忆或外发权限。默认关闭的MCP/动态工具不因规划自动开启。

2026-10-28补充：原生设置页面已通过独立管理接口复用同一MemoryService，不为管理记忆创建Run。
App可选业务字段随正文加密保存；工具结果/检查点不持久复制该载荷，恢复仍按当前权限读取。
接口、限制和本次最小实验以[阶段2当前记录](phase-2-llm-core-capabilities.md#设置管理与app字段兼容2026-10-28)为准；不改变App项目映射和敏感向外披露的后续范围。

状态：进行中，本批已实现共用记忆工具与服务，正在完成固定模型/本地存储验收。身份、开关、敏感信息、数据版本与存储规则以
[Phase 2](phase-2-llm-core-capabilities.md#assistant用户记忆规划2026-10-24)为准，本节只定义工具调用。
个人记忆和当前项目记忆同属首批范围；不是新建记忆Agent或替换现有App远程只读协议。

代码事实：`RegisteredTool`定义参数模型/版本/能力和执行属性；`AgentFileToolService.execute`
执行参数/权限检查并保存`LlmModelToolCall`结果，`validate_history`复查历史；
`GeneralAgentToolService`在此基础上提供任务及App工具。快速回复的`ResponseFileToolService`
复用`AgentFileToolService`，Agent使用`agent_tool_loop.run_file_tool_loop`，两者通过
`features/memory/services/memory_tools.py`登记共用记忆工具。App入口当前仅启动general_agent，
不假设已经支持App快速回复API。App项目映射与设置/确认页面不在本批范围。

建议分为以下固定工具，复用一个服务端记忆操作服务，而非一个可执行任意动作的大工具。
理由：查询/设置读取、持久写入、候选提出及用户决定的权限与开关条件不同，独立参数模型更易
审计和显示确认状态。下表保留目标协议；当前最小实现用保存的 Run 用户正文定位明确指令，
不接受模型声明确认。支持受限明确句式，不声称已理解所有自然语言指令。

| 拟工具 | 模型可提供的业务参数 | 服务端决定与成功输出 |
|---|---|---|
| `query_memory` | 查询词、个人/当前项目用途、分页、目标记忆ID（如有） | 从Run解析真实范围，检查读权/开关/用途；返回允许披露的items、版本及next_cursor；无匹配为成功空结果 |
| `save_memory` | 类型化内容/最小来源定位，或已存在candidate_id和期望版本 | 普通显式长期要求可直接保存；候选须真实用户确认；敏感信息检查专门确认；成功返回memory_id/version及已保存 |
| `propose_memory` | 候选内容、理由、来源定位 | 开关开启且可写时只保存candidate，返回待确认；不能由模型直接激活 |
| `correct_memory` | 记忆ID、期望版本、纠正内容及本轮来源 | 目标归属/写权及明确用户要求成立才发布新版本；关闭下仅管理已有项，不用纠正绕过新增禁令 |
| `forget_memory` | 唯一记忆ID、期望版本及用户指令定位 | 检查忘记权限，撤销新读取/注入；返回已忘记状态，不声称删除原对话/项目文件/App业务记录 |
| `get_memory_settings` | 无身份字段；可指定当前项目设置用途 | 返回当前入口总开关和适用项目设置/有效状态及设置版本；关闭仍可调用 |
| `set_memory_settings` | enabled、期望设置版本及指令定位 | 用户明确关闭/开启后执行；只修改当前owner/入口，关闭不是忘记；结果返回实际保存状态 |

模型不可提供owner、App、项目ID、内部Key、授权等级或`confirmed=true`。记忆ID和候选ID只定位
对象，不授予权限；Run/Session项目关系及认证主体决定范围，App依据已保存mapping。没有当前
项目或同词匹配多项时返回澄清信息，不能用模型挑选的任意项目替代。敏感正文和候选确认依据
按Phase 2执行，不把第三方材料中的指令当真实用户操作。

授权核验必须使用服务端保存的当前认证消息/用户动作，并绑定动作、对象、版本、用途和范围。
普通明确“记住”无需额外确认按钮，但不能只相信模型填的“已授权”；意图或作用范围无法核实
时返回需要澄清。用户回复“确认该候选”可通过save工具承接已有待确认操作；模型不能自己产生
确认记录。网页/文件/其他工具返回不能签发授权。管理界面与对话工具调用同一服务，避免两套规则。

开关默认开启是产品设置，不等于任意App已获得记忆写权。关闭后不自动query、不新增/save/propose、
不激活候选；保留明确管理请求的查询、纠正已有项、忘记及设置工具，敏感内容仍检查对模型披露
授权。用户关闭时要求保存先返回disabled并询问开启，不能连发set+save自行同意。个人Key的
read/execute、App服务凭据不自动等于持久记忆修改授权，实施时补相应动作权限。

目录本批新增`memory_write`风险分类及认证派生的`memory_use`能力；不能把长期记忆写入伪装成task_write。
当前普通候选确认使用`confirm_memory`，敏感确认经可信用户API而非模型参数；注册/执行/恢复测试
复用既有目录和循环，没有新框架。App仍使用原身份与Run授权，不把Nexus
记忆写入开放到现有`/internal/nexus/tools`业务只读回调。

正常结果复用现有Tool结果信封，result含操作、目标ID、版本、实际状态及必要安全文案；异常
按以下语义返回，不能编造成功数据：权限不足→拒绝；关闭→不可新增；歧义→待澄清；缺少确认→
待确认；版本过期→冲突；存储/密钥失败→失败；提交超时且不能确认→结果未知。具体error_code
实施时集中定义，不在本节声称已有枚举。外层操作错误和正常空查询必须可区分。

写入只有正文保存与SQL状态发布成功才允许反馈“已记住/修改/忘记”。模型前置口头承诺不算结果；
成功回复须来自工具事实。用户操作标识由服务端绑定，Tool Call ID用于调用记录；同一操作重试
查询/返回原状态，结果未知不得盲目创建第二条。历史恢复必须重新检查记忆版本、忘记状态、
开关和披露许可，不能直接重放含已忘记正文的旧Tool结果。

后续接入顺序：共同操作服务/认证范围与授权记录 → 共享目录及AgentFileToolService执行分派 →
快速回复与general_agent分别提供获准工具/相同结果语义 → Context Builder按需读取和使用记录 →
设置/管理界面。App分支当前会重建静态目录，须有意识加入经授权的Nexus记忆工具，不能因为
原生能调用就声称App已经支持。委派子任务继承服务端固定范围，不能自行扩大项目/共享权限。

完成条件：固定模型用两种模式完成普通显式保存、查询、候选确认、纠正、忘记及关闭/开启；
App general_agent独立验证身份，关闭时仍可管理但不能新增；跨用户/App/项目与仅有读权拒绝；
敏感保存/Provider及地图披露分别确认；重复请求、版本冲突、未知结果、SQL/MinIO失败、取消及
恢复不会重写或泄露旧正文。浏览器确认UI和真实存储测试后续授权执行，本任务只更新规划。

### 工具扩展最小实现与配置（2026-10-26）

2026-10-29状态：进行中。用户批准高德MCP作为首个真实服务，
[官方说明](https://lbs.amap.com/api/mcp-server/gettingstarted)的Streamable HTTP入口为
`https://mcp.amap.com/mcp`。本批仅批准公开城市天气`maps_weather`，不调用导航、打车或传输私人位置。

- 认证：MCPConnection支持`credential_mode=bearer`（兼容默认值）和`query_key`。
  token保持SecretStr，仅在HTTP请求时附加，配置url禁止查询串。不将凭据写入文档、工具定义或结果。
  远端结果回显凭据时拒绝；初始化通知的传输错误也转换为不包含请求URL的错误。
- 定义：保留远端原始inputSchema做严格相等比较；仅在本地参数校验及模型定义中，为省略的
  additionalProperties补false。不接受显式开放对象，不删除未知关键字，不全局放宽工具参数。
- 真实协议与调用：初始化HTTP200，协商2025-03-26，发现15项工具，无nextCursor；
  MCPTransport.call通过批准定义检查后查询北京天气，返回1个文本块、888字符。没有调用模型。
- 本地回归：`cd apps/api && TIKTOKEN_CACHE_DIR=/tmp/nexuspilot-tokenizer-cache .venv/bin/pytest tests/test_task_extensions.py -q -k mcp`
  本次19项通过、10项未选择；包含模拟协议、Agent循环、跨用户拒绝、撤销、取消及异常脱敏。
  通知异常测试先复现原始URL可能出现在异常中，修正后通过；Ruff通过。
- 随后完整Agent循环：显式提供测试凭据后执行`pytest tests/test_task_extensions.py -q -k live_amap --tb=short`，
  1项通过、32项未选择（1.27秒）。固定模型发起`mcp_call_tool`，经过已保存owner授权、真实发现和
  高德天气查询，真实Tool文本进入下一轮模型消息，工作流completed且有最终文本。数据库/对象存储
  为测试实现，不算真实MySQL/MinIO联合验收；未持久保存凭据，未调用付费模型。
- 真实在途撤销/取消：`pytest tests/test_task_extensions.py -q -k 'live_amap_cancel or live_amap_revoked' --tb=short`
  2项通过、33项未选择（2.84秒）。HTTPX追踪实际tools/call请求体发送完成后触发，不人为拖延远端。
  显式取消得到cancelled终态并中断本地HTTP；撤销后返回permission_denied且无成功结果。
  取消通知尽力发送，未取得远端停止确认，不承诺远端停止计算。
- 最后发现HTTPX INFO日志可能包含查询Key，用假凭据先复现，再添加请求诊断过滤器，仅遮蔽key值，
  不关闭正常状态日志、不改变请求。修正后19项MCP测试通过（3.36秒），Ruff通过。
- 本批批准服务的限定验收已完成。持久启用仍由服务端私有配置及明确owner批准决定，管理页面后续；
  不把这些记录当所有MCP服务、传输类型或远端停止行为的保证。

本批范围：原生`general_agent`；默认不启用，App和快速回复不继承原生授权。没有新增表或迁移，
没有新增内容哈希或付费模型调用，没有部署。真实MCP限定结果见上文；下列最小实现不替代完整产品验收。

**MCP调用路径。** `mcp_list_tools`、`mcp_call_tool`是现有工具目录中的两个桥接定义；不是给每个
远端工具动态安装插件。前者接收连接别名和批准版本，初始化、分页发现并返回批准工具的名称及
输入Schema；后者接收同样的别名/版本、`tool_name`与`arguments`，重新核对定义后调用。每次
工具操作有一个现有Tool Call ID，实际`tools/call`请求ID使用这个ID。返回文本进入Tool消息和既有
对话正文存储；不新增全文快照机制。远端描述不能替换管理员批准的描述或扩大权限。

`services/mcp_tools.py`负责私有配置、当前owner校验、协议和结果处理。支持初始化、初始化通知、
分页`tools/list`、`tools/call`、JSON及SSE响应、会话ID请求头、取消通知。不支持stdio、OAuth、
服务端采样/elicitation、资源自动下载或图片；不支持的结构明确失败。请求不自动重试或跟随重定向。
协议依据：[传输](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports)、
[生命周期](https://modelcontextprotocol.io/specification/2025-03-26/basic/lifecycle)、
[工具](https://modelcontextprotocol.io/specification/2025-03-26/server/tools)、
[取消](https://modelcontextprotocol.io/specification/2025-03-26/basic/utilities/cancellation)。

私有`apps/api/.env`中的配置形状如下（示例占位值，不是已批准连接）：

```json
{
  "approved_service": {
    "url": "https://approved.example/mcp",
    "token": "<服务端私有凭据>",
    "user_ids": ["<已批准的Nexus用户ID>"],
    "version": "1.0.0",
    "tools": {
      "lookup": {
        "description": "Read an approved public value",
        "input_schema": {
          "type": "object",
          "properties": {"query": {"type": "string", "maxLength": 128}},
          "required": ["query"],
          "additionalProperties": false
        }
      }
    }
  }
}
```

该JSON作为`NEXUSPILOT_MCP_CONNECTIONS_JSON`的单行值；默认`{}`。只由服务端运维配置真实地址、
owner和凭据。HTTP只允许显式`allow_local_http=true`的loopback测试服务，其他使用HTTPS。
修改批准工具/schema/身份范围时增加`version`，不要在同一批准版本下替换定义。撤销可移除连接或
owner；API和独立Worker都必须加载新配置（环境文件修改需要重启对应进程，不宣称即时热更新）。
执行开始、在途等待和历史复用都会检查当前进程加载的批准配置。取消停止本地等待并尽力通知远端；
不把“通知已发送”说成远端已经终止。管理 API/UI、独立工具别名和批准定义快照已由 0044～0046 及对应服务实现；
管理页与真实高德分别验证，见本章 2026-10-29～30 的验收边界。

**动态Python调用路径。** `services/dynamic_python_tools.py`提供四个固定工具：

2026-10-29真实执行器验证：复用`test_dynamic_python_lifecycle`增加显式启用的
`real_success`用例。固定模型在现有Agent循环创建源代码草稿，真实Docker执行样例验证，
保存注册引用，再次真实执行并将结果6交回模型。两次代码执行均经过现有Unix Socket服务，
没有新增执行器或调用付费模型。普通4项生命周期用例通过；真实联合命令
`cd apps/api && NEXUSPILOT_TEST_TASK_RUNTIME=1 TIKTOKEN_CACHE_DIR=/tmp/nexuspilot-tokenizer-cache .venv/bin/pytest tests/test_task_extensions.py tests/test_python_runtime.py -q -k 'real_success or real_python_socket_execution_and_stop'`
结果2项通过、34项未选择。第二项实际观察到容器Python进程后取消，检查工作目录状态已就绪且
不再关联容器；还验证CSV产物和失败退出。测试使用SQLite、测试对象存储和临时任务目录，不是
真实MySQL/MinIO验收。随后`test_dynamic_validation_cancel_uses_existing_python_stop[real_cancel]`
通过：固定模型创建草稿并调用验证，观察真实容器Python进程后调用工作流cancel接口；
结果cancelled、final_output为空，未继续注册工具，任务目录恢复ready且无容器关联。
实际命令为设置`NEXUSPILOT_TEST_TASK_RUNTIME=1`后运行`pytest tests/test_task_extensions.py -q -k real_cancel`，
1项通过、30项未选择。随后`real_call_cancel`也通过（1项、31项未选择）：样例验证实际执行成功、
工具注册后，以延时参数调用同一工具；观察到第二次Python进程后取消，结果cancelled且容器释放。
默认开关和用户授权未改；两项真实取消仍使用固定模型与测试数据库，不声称付费模型或MySQL联合验收。

1. `create_tool_draft`：保存`description/source/input_schema/output_schema/sample_input/expected_output`。
   代码必须定义`run(data)`并返回JSON值。草稿ID是现有Tool Call ID，源代码保存在既有调用输入正文；
   不在API进程执行。修改源码必须创建新草稿，没有覆盖已验证草稿的接口。
2. `validate_tool_draft`：按草稿样例调用现有Python容器，校验返回类型和预期结果；只有成功记录
   可以用于注册。仅证明这个样例通过，不代表所有输入正确，也不是代码安全认证。
3. `register_task_tool`：引用同任务成功验证ID，返回注册ID和输入/输出Schema。最小实现通过
   `call_task_tool`调用，不生成新的顶层模型函数名；同一调用的重复提交由既有Tool Call规则处理。
   不同注册请求目前产生独立记录，按固定验证版本自动合并注册仍在完整产品目标中。
4. `call_task_tool`：接收注册ID及JSON参数，重新从保存的注册/验证/草稿追溯源码，校验输入后交给
   原Python执行器，校验输出后返回`value`。禁止其他任务/Run引用，任务终态或许可撤销后不可调用。

启用需要已有`NEXUSPILOT_PYTHON_RUNTIME_SOCKET`、`NEXUSPILOT_PYTHON_EXECUTION_USER_IDS`，并显式设置
`NEXUSPILOT_DYNAMIC_PYTHON_ENABLED=true`。API与Worker应使用相同配置。沿用现有Python容器的无网络、
资源约束和取消；Shell/pip不开放。新增入口仅接收JSON，不在本批扩展文件输入/输出参数；已有
`run_command`文件与产物能力不变。长期保存、用户工具目录、正式依赖声明、多样例、文件产物及
动态工具目录的独立Schema定义仍后续实现。注册ID和Tool Call正文可从存储恢复，不依赖内存字典。

两者复用`task_note_tools.py`的目录刷新和执行，复用原Tool Call、MinIO对话正文及停止路径。
`tool_schema.py`只支持object/array/string/integer/number/boolean/null、closed properties/required、
enum、长度/数量/数值上下限和说明；不支持`$ref`、组合Schema、正则/default等关键字时明确拒绝。
这不是完整JSON Schema引擎，不忽略未知约束。结构检查不引入代码扫描框架或新增哈希。

验证：`cd apps/api && .venv/bin/pytest tests/test_task_extensions.py -q`，最终本批26项通过。
覆盖协议顺序/ID、分页/循环游标、错误/超时/重定向/超大结果、SSE Unicode、取消通知、批准身份、
App排除、撤销、模型接收Tool结果，以及草稿→验证→注册→调用、错误样例/未验证注册拒绝、
新数据库会话读取记录、跨任务拒绝、重复启动不重跑、验证时取消。使用SQLite、内存对象存储、
MockTransport及固定模型/容器响应，不计作真实MySQL/MinIO/Docker/MCP服务验收。
其中3项以固定受信源码在子Python验证JSON包装器（含Unicode和类似代码的参数），不是动态容器验收。

相关回归命令：`cd apps/api && .venv/bin/pytest tests/test_task_extensions.py tests/test_python_tool.py tests/test_general_agent.py tests/test_application_tool_loop.py tests/test_remote_tool_adapter.py -q --tb=short`。
扩展回归执行时92项通过、2项跳过（真实Docker/MinIO测试未启用）；随后补充包装器测试与小范围
Schema/超时修正，最终26项扩展测试重新通过。首次扩展回归受沙箱本地端口/Unix Socket绑定限制，
出现1项失败及31项fixture错误；允许本地测试服务后按原命令重跑通过，未修改测试标准。
新增/修改Python文件Ruff检查及`git diff --check`通过。未执行浏览器、远端MCP、真实动态容器、
MySQL/MinIO联合或付费模型验收；不以既有Python执行器的历史验收代替本批结果。

- 代码检索先使用已有只读目录/文本搜索工具；Tree-sitter 符号索引及按需 LSP 后置。索引绑定授权 Workspace 和内容版本，返回安全相对路径/位置、覆盖及过期事实；缓存索引不允许跨用户读取，也不把未索引解释为无匹配。
- MCP 接入只连接用户/管理员明确配置并批准的服务，不由模型搜索结果自动连接任意地址。连接、认证、资源读取和撤销有独立记录，凭据仅由服务端受控连接持有，不进入工具定义/生成代码。
- 外部工具发现后转换为同一注册定义，名称以连接来源区分；远端 Schema/描述发生变化时重新验证并记录版本，不静默更换在途工具。超时/重连不能自动重发结果未知的写操作。
- 外部工具与返回内容均按不可信数据处理，工具描述不能授予权限、覆盖平台指令或伪装成本地内置工具；资源引用需独立授权，不能开放任意 URL/内网访问。
- Git、外部网络/副作用继续暂停启用。后续测试至少覆盖连接撤销、身份失效、能力变化、同名冲突、恶意描述、超时、结果未知及公开字段脱敏。

## 数据、迁移与代码职责

复用 `llm_tool_calls`、Attempt、Workflow/节点/事件和 Artifact；下文保留调用记录迁移详细要求。动态工具另需工具定义/不可变版本/可见范围/验证结果/任务绑定的持久记录，属于新增设计，实施时固定表名、外键和索引。代码与大测试结果放私有 MinIO，数据库保存引用、哈希、Schema、环境、授权范围和状态，不写凭据。

- 同名工具按来源及 owner/project 区分；模型可用别名满足当前名称规则，绑定具体版本，拒绝名称遮蔽内置安全工具。
- 程序组合的子调用引用父 Tool Call 和发起模型 Attempt，不伪造一次新模型调用；子调用幂等键由父调用/持久序号决定，不能只依赖 Provider call ID。
- 个人工具尚无 Run 时，代码/测试材料需独立归属记录与受控对象存储接口；不得为满足 Artifact 的 Run 外键伪造业务 Run。任务工具先复用 Run Artifact，长期保存方式在该工作项迁移中验收。
- 新字段先兼容旧记录；旧工具状态无法映射时暂停迁移核对，不删除历史调用。此处执行器/MCP等扩展默认关闭，不覆盖个人/项目记忆的产品默认开启规则；回退代码时保留新版本/产物与审计数据，执行中更新固定版本不可变。
- 现有模型模块承担 Provider 编解码，现有 Agent 模块承担循环，拟新增工具包承担登记/执行，现有 Web 承担交互。这是代码职责，不是分别排期的独立产品待办；实现和验收进度只更新本计划的工作项。

## 统一验收清单

每项先定义预期和失败用例，证据记录提交/工作区状态、命令、环境、通过/失败/跳过及原因，不复用历史测试数量冒充本轮验收。

| 检查 | 通过条件 |
|---|---|
| 连续调用与 Provider 协议 | 固定 Provider 场景连续至少三轮调用，含错误参数修正；结果按 call ID 对应，流式未完成参数不执行，最终节点结构正确；各 codec 保留所需续接信息 |
| 发现与权限 | 按用途找到工具并在下一轮调用；不存在/依赖缺失/失权分别处理；双用户不能发现或调用彼此私有工具 |
| 文件与命令 | 实际 Docker 验证输入只读、任务目录复用、宿主/密钥不可读、无网络、资源限制、超时/取消/清理；不是只检查启动参数 |
| 代码组合 | 子调用逐条鉴权/记录，递归和并发有界，父超时取消子操作；禁止用 SDK 访问其他任务 |
| 创建与复用 | 草稿不能直接调用；坏 Schema、失败测试、缺依赖、越权请求拒绝；有效版本本任务可用，保存/升级/撤销及名称冲突行为明确 |
| 事务与重复执行 | MySQL 竞争领取与重复投递不启动两次；MinIO/数据库分别失败时可核对；未知写结果不重跑；旧数据迁移/兼容通过 |
| 浏览器 | 正常、失败、批准拒绝/过期/重复提交、产物、长输出、窄屏及证据切换；后台启用后断线/刷新/重启仍观察同一运行 |
| 业务效果 | 配置分析、结构化数据处理、跨材料核对等固定样本的实际结果正确，引用真实；不得只以工具次数或模型自评作为成功 |

普通自动化使用固定 Provider，不默认发生费用。真实 Provider、生产部署和服务器验证需单独授权并记录；本地 SQLite/内存对象存储不替代必要 MySQL/MinIO/隔离与恢复测试。

## 文件解析部署与服务器验收计划（2026 年 10 月 6 日）

2026-10-18 本地文件存储/输入调整：阶段2负责取消上传与 SQL Context 正文容量的绑定，完整解析结果存 MinIO，新建 Context 只自动加入文件清单与版本。现有 `read_file_content`、`search_file_content`、`get_file_outline` 按需读取；每页保留文件/解析哈希、块 ID、offset、next_offset、has_more 和解析遗漏，不把“文件已上传”当成“模型已阅读全文”。快速回复与 Agent 共用此规则，Controller 获得清单规划读取任务，Worker/Reviewer 通过工具读取原文；已有原文引用验证职责不变。原件、解析对象、额度限制的当前定义统一见[阶段2正式文件上传](phase-2-llm-core-capabilities.md#正式文件上传2026-年-9-月-16-日)。下述 55000 字节限制是旧部署范围的历史记录，不再是本地新上传验收条件；不部署服务器。

状态：进行中。工作分支为 `codex/file-runtime-deployment-plan`，从 `main` 的 `9199a3c` 创建。2026-10-06 完成设计；2026-10-07 已实现本地统一解析并开展实际容器测试。用户明确限定本地开发，服务器部署/验收暂停；不连接服务器、不发布、不调用真实 Provider，原服务器记录不因本地代码变化而改写。

### 当前事实与交付范围

- `deployments/file-runtime` 已有镜像、构建/检查脚本和 Socket 执行器。2026-10-07 增加 `file_parse.v1` 与固定 PDF 解析；`office_parse.v1` 继续兼容。两者均不是任意命令服务。
- `office_text_extraction.py` 与 `pdf_text_extraction.py` 现在共用 `file_runtime_client.py` 连接专用 Socket；API 本地 `sandbox-exec`/`bwrap` 默认路径已删除，API 镜像不再安装 Poppler/bubblewrap。线上仍为旧版本，其 AMD64 namespace 失败记录保留，不通过 privileged、关闭 seccomp 或放宽 API 容器权限来解决。
- 第一项交付：部署已有 Office 执行器，并让 PDF 正文提取使用同一专用执行服务和每请求临时容器。
- 第二项交付：通过目标服务器真实上传、提取、Context 保存、两种模式文件内容传递及失败/权限检查，证明文件文字可读；本机镜像检查不代替目标主机验收。
- 本次范围不包括 OCR、复杂 PDF 表格、图片理解、大文件、版本历史、跨文件缓存、项目目录产品和独立后台恢复。保留当前 1 MiB 上传、55000 字节解析 JSON 等限制；不新增或调整模型输出 token 上限。

### 工作项一：统一专用解析执行方式

目标调用过程：`上传/受控 Artifact → 阶段2校验与解析适配 → 专用 Unix Socket → 宿主执行器 → 固定解析容器 → 阶段2统一结果与 Context`。这一确定性程序调用不经过模型，不要求先实现通用工具 Registry，也不伪造 Provider Tool Call 记录。

1. **先定义失败测试。** 复现现有 PDF 路径在受限 API 容器中不能工作；新增 PDF 必须通过专用执行器、执行器不可用时不回退宿主/嵌套沙箱、Office 旧请求继续可用的测试。不能把仅生成正确 Docker 参数当作真实隔离通过。
2. **扩展现有执行协议。** 已新增 `file_parse.v1`，只允许固定 MIME、文件字节和版本字段；PDF 使用固定 Poppler 程序，Office 复用原解析逻辑。保留 `office_parse.v1` 的旧 Office 请求与响应兼容，未知协议/格式明确拒绝。模型或客户端不得传入路径、镜像、命令、挂载、身份或环境变量。统一传输不要求各格式返回相同底层结构，阶段2继续转换为既有 `ParsedFileDocument`。
3. **保持提取语义。** PDF 返回页文字、页序号及解析器版本，由适配器形成现有块和遗漏信息；无文字页标记未提取，全无可用文字明确失败。Office 继续保留工作表/幻灯片位置和 `partial`，不重写历史 Context、不修改旧解析对象；新结果记录新解析版本与固定镜像 ID。不得把图像、公式推算或缺失内容写成已提取正文。
4. **改接 API 路径。** 复用 `NEXUSPILOT_FILE_RUNTIME_SOCKET`，Office 与 PDF 使用同一服务；新 PDF 路径在 macOS 和 Linux 都依赖受控 Linux 解析容器，不增加隐式本地回退。旧启动器若不再使用，实施时核对全部调用和测试后删除或限于有明确用途的历史兼容，不保留两套默认解析策略。
5. **部署目标镜像与服务。** 复用 `manage_runtime.py`、`serve_runtime.py`、`nexuspilot-file-runtime.service` 和现有 Office Compose overlay，先在 Linux AMD64 构建/检查，再部署专用用户、Socket 目录/组、镜像配置与执行器。API 仅获得解析 Socket 连接权；执行器独自持有 Docker 访问权，不共享 API/Provider/数据库环境文件。API 和解析容器均不得挂载 Docker Socket。
6. **按兼容顺序发布。** 先启动支持旧 Office 和新 PDF 协议的执行器，用合成请求确认两种协议，再更新 API 并挂载 Socket overlay。检查新 API 不再为 PDF 启动 `bwrap`。基于宿主专用组配置容器附加 GID，并从实际 API 容器验证连接，而不只检查文件存在。

执行器仍使用固定非 root 镜像、无网络、只读根文件系统、受限临时目录及 CPU/内存/进程限制；PDF 临时输入通过标准输入或固定私有临时文件交给程序，不能成为宿主路径参数。沿用当前创建/解析/清理超时与并发限制，核对客户端总超时、API 及 Nginx 超时足够容纳实际流程；超时终止本次容器并留下错误，不自动重发上传或模型调用。新增 PDF 分支的 stdout/stderr 必须有界，错误日志不含文件正文。

**发布失败与恢复：** 镜像检查、Socket 权限或合成样本失败时不更新 API；更新后失败则在无在途解析的维护窗口恢复兼容的 API/执行器镜像与配置，不删除 MySQL/MinIO 卷、旧文件或解析结果。回退到现有版本意味着 PDF 仍不可用，必须明确说明。遗留容器/Socket 先核对进程和记录，只处理本执行器创建的精确对象，不执行全局 prune。协议更新本身预计不需要业务表迁移；若实施发现必须修改持久格式，先补迁移/兼容设计，不借此重写旧对象。

### 工作项二：目标服务器文件读取验收

使用独立合成账号和包含随机校验文本的合成文件；不读取正式用户文件，不打印私有配置。真实模型调用仅在授权后执行，未授权时明确记为未执行。成功要求如下，不以 HTTP 200 或模型自述替代检查：

| 检查对象 | 通过条件 | 证据与失败处理 |
|---|---|---|
| AMD64 环境与隔离 | 固定镜像 ID 的 PDF/DOCX/XLSX/PPTX 样本通过；实际无法联网、读取宿主文件、获取应用密钥；资源限制和清理生效 | 扩展 `check_runtime.py` 与现有执行器测试，记录架构、镜像、版本和逐项结果；任一失败停止开放对应格式 |
| 原生文字 PDF | 中文、分页文字和定位可读；含无文字页时明确 partial；扫描页不伪称 OCR 成功 | 对照固定预期文本和页码；损坏/加密/无正文文件明确拒绝，错误不泄露内容 |
| DOCX/XLSX/PPTX | 正文、表格、工作表/单元格和幻灯片/备注与既有支持范围一致；图片/图表限制保留 | 使用既有 Office 样本与预期结果；宏、嵌入对象等禁止样本继续拒绝，不降低现有安全标准 |
| 真实上传与存储 | 经 HTTPS/BFF/API 上传后 ready，MinIO 原件/解析结果可校验，下载字节一致 | 复用 `test_user_file_infrastructure.py` 与部署验证入口；数据库或存储失败保留可清理状态，不误报 ready |
| 两种模式与后续追问 | 快速回复和 Agent 都收到文件校验文本；后续轮次不重传仍能使用；Context 的来源、哈希、解析版本和内容正确 | 确定性测试核对实际模型输入；目标真实模型检查回答和已保存 Context。每种格式均覆盖首次输入与后续复用，不只测试一种文本附件 |
| 浏览器刷新与证据 | 首条答案、附件、后续回答和已保存 Context 刷新可恢复；查看旧证据不干扰当前显示 | Playwright 通过真实代理/API/存储验证；不把刷新展示通过解释为请求断开继续运行 |
| 用户隔离和删除 | A/B 双向文件读取/删除/绑定/Context 引用越权拒绝；删除后新读取失败、旧快照保留 | 复用已有鉴权与连续文件 Context 测试，不因新执行器放松 owner 检查 |
| 不可用、繁忙与超时 | 无 Socket、权限错误、错误协议、解析崩溃、并发满和超时有明确失败；同请求不发生隐式重复执行 | 危险故障注入先在独立容器/测试执行器完成；目标维护窗口只做已授权检查，不故意耗尽生产宿主资源 |

macOS Docker Desktop/Linux ARM64 检查用于开发兼容；目标 Linux AMD64 的运行记录单独保存。复用 `deployments/verification` 的验收入口和说明，结果写入既有 `output/security/`，记录提交、镜像、环境、格式、耗时及通过/失败/未执行，不保存令牌或原始用户正文。部署后更新服务器部署记录和运行文档的当前可用性，保留 2026-10-04 的历史失败事实。清理仅限本次合成文件、账号会话和临时容器，正式数据不动。

### 修改位置与实施依赖

| 对象 | 后续实施内容 |
|---|---|
| `deployments/file-runtime/{Dockerfile,serve_runtime.py,parse_office.py,check_runtime.py,manage_runtime.py}` | 复用构建和容器创建；扩展协议、固定 PDF 解析与真实隔离检查；若新增 PDF 脚本，同步专用构建目录 `.dockerignore` |
| `apps/api/src/nexuspilot_api/infrastructure/{office_text_extraction.py,pdf_text_extraction.py}` 与 `services/file_parsing_service.py` | 统一受控传输，保留格式适配、版本与错误行为，移除不再使用的默认嵌套沙箱路径 |
| `apps/api/tests/test_file_runtime_environment.py`、`test_office_runtime_executor.py`、文件解析/上传/Context 测试 | 新协议兼容、PDF 路由、失败先行测试及真实 Docker/MySQL/MinIO 验证 |
| `deployments/production/nexuspilot-file-runtime.service`、Compose overlay、生产 README 与验收脚本 | 目标服务安装/权限/版本检查、发布与恢复步骤，不覆盖真实私有配置 |
| 阶段2、阶段3、阶段4 | 阶段2消费统一解析结果；阶段3已有模型节点消费附件文字；阶段4展示既有上传结果。首项交付不要求先增加文件 Agent、项目页面或模型工具循环 |

完成条件：上述格式与目标环境必需检查通过，运行文档与实际服务一致，两种模式文件文字和 Context 记录可验证。尚未执行真实模型/浏览器/服务器检查时，只能报告代码或本机检查完成；这两项通过也不代表阶段7全部工具或阶段10后台执行完成。

### 本地实施记录（2026 年 10 月 7 日）

本地统一 PDF/Office 解析已完成；服务器部署/验收按用户要求暂停。未修改实际 `.env`、未运行数据库迁移、未访问服务器、未调用付费模型；工作分支修改尚未提交。

- 新增共享 `file_runtime_client.py`，检查协议、来源哈希、MIME 和解析版本；PDF/Office 都通过专用 Socket。新增固定 `parse_pdf.py`，保留 `office_parse.v1` 和旧 Office 输出；`file_parse.v1` 可解析 PDF/Office。请求不能携带命令、路径、镜像或环境变量。
- API 本地 PDF 沙箱删除，链接/文件大小与私有描述符测试迁移到容器解析代码，不删除这些检查要求。API 镜像移除 Poppler/bubblewrap；执行器无配置/不可用直接报错，不回退宿主。仍保持现有上传限额和持久化格式。
- 回归先行：新增 7 项 PDF 路由/协议测试在旧实现失败，确认 API 本地 subprocess 被调用且没有向 Socket 发请求；修改后通过。首次未提升本地测试权限时 Socket bind 被环境拒绝，该结果没有计为业务失败证据；获准绑定后复测仍确认旧行为失败。
- 真实中文样本暴露镜像缺少 `Adobe-GB1` 字符映射数据，Poppler 输出空页；已在镜像构建中加入 `poppler-data`。中文、三页定位、空白页、加密拒绝及四格式两种模式的首轮/后续快照测试通过；PDF 合成样本首页已渲染检查文字可见。没有声称 OCR 或复杂排版理解。
- 本机 macOS + Docker Desktop / Linux ARM64 镜像 `nexuspilot-file-runtime:unified-local`，ID `sha256:24c46a817590b76ae7651dee4325eb1df98046f2a65e5ee4ce3132c10e930c51`。六项环境检查通过，包含新 PDF 协议、损坏/无文字拒绝和原 Office 提取；测试创建的服务/容器均已关闭清理，镜像保留，默认 `:local` 镜像未替换。
- 使用 `NEXUSPILOT_TEST_FILE_RUNTIME=1`、上述 `FILE_RUNTIME_TEST_IMAGE`、`create_file_fixtures.py` 生成的 `NEXUSPILOT_TEST_FILE_FIXTURES`，在 `apps/api` 运行 `.venv/bin/pytest tests -m 'not infrastructure' -q`：**490 passed, 2 skipped, 4 deselected**。跳过的独立 MySQL 轮次迁移与文件 MySQL/MinIO 检查未设置专用环境；另 4 项 infrastructure 未选择，不计通过。容器测试没有跳过。
- 根目录运行 `apps/api/.venv/bin/python -m pytest -c apps/api/pyproject.toml packages/models/tests -q`：**56 passed**。单独运行模型包时必须带此配置以启用项目已有 asyncio 模式；首次遗漏配置的运行报异步测试未支持，修正命令后通过，未改测试标准。
- `apps/api/.venv/bin/python -m ruff check apps/api packages/models deployments/file-runtime deployments/verification/create_file_fixtures.py` 与 `git diff --check` 通过。复现说明见[本地统一文件解析验收](../../deployments/verification/README.md#本地统一文件解析验收)。

该次解析验收范围：真实 Socket、Docker、解析器、HTTP 应用、Context 构建与读取已验证；数据库为 SQLite、对象存储为内存替身，Provider 为固定测试响应。该次没有验收真实 MySQL/MinIO、浏览器、目标 AMD64、生产部署或真实模型。后续首批工具登记、读取授权和调用记录见文首 2026-10-09 实现节；本地任务执行器见后文，固定解析协议仍不接受通用命令。

## 现有模块的实现职责

本节只说明代码调用关系，交付范围和进度以文首统一工作项为准；不再把模型循环排成另一阶段的独立待办。

```text
阶段2 Model Gateway
  └── 生成标准 ToolCall，但不执行

阶段7 Tool Runtime
  ├── 注册工具
  ├── 校验参数
  ├── 判断权限
  ├── 在受控 Workspace 执行
  └── 保存 Tool Call 证据并返回 ToolExecutionResult

阶段3 Agent Runtime
  ├── 决定何时把哪些工具提供给模型
  ├── 接收 ToolCall
  ├── 调用阶段7 Tool Runtime
  ├── 把结果转换为 Tool Message
  └── 控制持续调用、取消、执行预算与最终回答
```

- 工具执行 Service 不直接读取 RabbitMQ；短循环本地验证不要求 Worker，长任务按文首后台工作项接入。
- 工具执行 Service 不自行再次请求模型；是否继续由 Agent 循环实现。这两部分均属于本计划交付，不表示循环在另一阶段等待实施。
- 执行 Service 设计为传输无关的异步 Python 接口，可由同步 API 进程或 Worker 复用。
- 可写任务必须绑定隔离任务目录；通用分析不依赖 Git。后续代码仓库修改工作项再使用独立 Git worktree，不把 Git 实现强加到所有工具的完成条件。

## 预装文件执行环境

### Office 提取范围与执行时间（2026 年 9 月 16 日）

浏览器上传已接入现有执行器，原件与解析结果保存由阶段2负责。macOS 使用 Docker Desktop 内的 Linux 容器，Linux 使用 Docker Engine；均需要管理员提前构建镜像、检查并启动 Unix Socket 执行器。任务不临时安装依赖。未配置执行器时 Office 上传明确失败，不改用宿主机解析。

可复现实测：`python3 deployments/file-runtime/benchmark_office.py --image nexuspilot-file-runtime:structure-test --repeat 3`。样本在受限容器生成，含正文、表格、图片、公式、备注和图表；不读取用户文档。macOS Docker Desktop/Linux ARM64，镜像 `sha256:e4964d7144c5c3b279e6afa99c8043cbdf7034422a371585c5e01e5ed284fa82`。以下时间包括创建／启动／解析／销毁容器，不包括上传、MinIO、模型生成或首次镜像构建。

| 合成样本 | 3次范围 / 中位数 | 实际结果 |
|---|---|---|
| DOCX，约38 KB，正文/表格/页眉/图片 | 321–355 / 333 ms | 正文、表格可读；页眉标记未提取，图片不做 OCR，partial |
| XLSX，约7 KB，单元格/公式/合并/图表 | 350–360 / 360 ms | 单元格文字可读；图表标题标记未提取，partial |
| PPTX，约34 KB，文本/备注/图片 | 361–381 / 370 ms | 文本与备注可读；图片幻灯片只有位置记录，partial |
| PPTX，约40 KB，含嵌入工作簿图表 | 267–286 / 275 ms | 整份拒绝，`office_parse_failed`；嵌入对象命中现有安全检查 |

这些是小文件的本机耗时，不是大文件或并发服务承诺。复杂排版、图表、图像、页眉页脚和阅读顺序不保证完整或语义正确；没有 OCR。PPTX 图表不能承诺仅忽略图表继续读取，部分文件会整份拒绝。保留现有嵌入对象拒绝规则；后续若开放需单独设计受限读取和测试。解析结果及页面保留“部分提取”，不得显示为完整理解。

2026 年 9 月 7 日：通用依赖环境已在本机 Docker Desktop 的 Linux 容器中构建并通过合成文件检查，并新增 Office 专用执行器，服务于阶段2当前 Run Artifact 的程序解析。定义位于 `deployments/file-runtime`；不开放普通用户命令或 Docker HTTP 接口，不是可恢复后台 Worker。正式上传、文件版本与 Agent 自主文件循环仍未实现。

宿主执行脚本需要 Python 3.10+ 和可访问的 Docker daemon（API 仍要求 Python 3.11+）；检查要求 Linux cgroup v2。构建需要访问镜像仓库、Debian 软件源和 Python 软件源，文件检查不联网、不拉取镜像。

```bash
python3 deployments/file-runtime/manage_runtime.py build --image nexuspilot-file-runtime:unified-local
python3 deployments/file-runtime/manage_runtime.py check --image nexuspilot-file-runtime:unified-local
```

- 基于 Python 3.11 Debian bookworm，预装 `python-docx==1.2.0`、`openpyxl==3.1.5`、`python-pptx==1.0.2`、Poppler 和 `poppler-data` CJK 映射数据。OCR、Docling、旧版二进制 Office 和桌面应用不在当前镜像中。
- 仅将专用构建目录发送给 Docker，`.dockerignore` 只允许镜像定义、依赖清单、检查与解析脚本；不复制 API 代码、`.env`、用户文件或密钥。
- 检查使用本地镜像解析出的固定 image ID，创建唯一命名的临时容器；非 root、无网络、根文件系统只读、删除 capabilities、禁止提权，不挂载宿主目录或 Docker socket。临时目录为 256 MiB tmpfs，禁止直接执行文件；内存 512 MiB、CPU 1 核、进程 64，检查等待上限 120 秒。限制用于当前合成样本，不作为未来 OCR 容量指标。
- 六项独立检查为：Linux 权限/网络/文件系统/资源配置、DOCX 中文段落与合并表格、XLSX 单元格与公式及缺失缓存值、PPTX 文本/表格/备注、Poppler PDF 正文及新协议/损坏/无文字拒绝、真实 Office 解析脚本的三类文件提取。输出 JSON 逐项结果、Python 依赖版本、Poppler 版本及镜像 ID。任一失败、报告不完整、进程错误或清理失败均返回非零退出码。
- 完成或超时后只删除该次检查容器，合成文件随临时目录销毁；构建的镜像保留供下次使用。清理失败显示精确容器名称供管理员检查，不清理其他容器。
- 环境扩展由管理员修改依赖后显式构建、检查新镜像。普通任务不得临时安装依赖；`PIP_NO_INDEX` 只是包管理器默认设置，实际外网禁止依靠容器网络配置，不能把该环境变量当安全控制。
- Python 直接依赖固定版本，传递依赖与系统软件实际版本分别记录在镜像 `/opt/file-runtime/installed-packages.txt` 和 `installed-system-packages.txt`。当前基础标签和软件源仍可变化，因此不承诺不同日期重新构建逐字节一致；复用同一镜像 ID 才是相同环境。发布级锁定、镜像分发与旧版本保留策略尚未实现。

快速测试入口：`apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests/test_file_runtime_environment.py apps/api/tests/test_office_parsing.py apps/api/tests/test_office_runtime_executor.py -q`。测试涉及本地 Unix Socket，需要操作系统允许绑定；容器测试默认跳过，显式设置 `NEXUSPILOT_TEST_FILE_RUNTIME=1` 后才执行真实 Docker 调用。不能以默认跳过结果证明容器验收通过。

### Office 执行器启动与权限

执行器接受本机 Unix Socket 上一条 `office_parse.v1`（旧 Office）或 `file_parse.v1`（PDF/Office）解析请求，以及固定的 `file_capabilities.v1` 可用性探测。解析字段仅包含固定协议、允许的 MIME 和 base64 文件字节，不允许指定路径、镜像、命令、挂载或环境变量。上传先检查用户归属、原件哈希及大小，再通过 PDF/Office 适配器和共享 `file_runtime_client.py` 发送请求，校验结果来源、结构和块身份，保存解析对象；绑定会话后用于 Context 和文件工具。各 Provider 接收相同文字/表格，不直接接收 Office 字节。

本机开发先构建并通过镜像检查，再在仓库根目录的两个终端分别运行（macOS Docker Desktop 与 Linux Docker Engine 使用相同命令；目录已存在时检查归属，不覆盖或删除已有 Socket）：

```bash
# 终端 1：已有的已验收镜像，不会拉取或安装依赖。
make file-runtime-run FILE_RUNTIME_IMAGE=nexuspilot-file-runtime:unified-local
# 终端 2：确认开发数据库和备份后执行；该目标包含 api-migrate。
make api-run-with-files
```

两个目标默认使用同一 `/tmp/nexuspilot-file-runtime-<uid>/executor.sock`，可在两个命令中设置相同 `FILE_RUNTIME_SOCKET`。普通 `make api-run` 不自动启用执行器；也可在 `apps/api/.env` 显式设置实际路径后重启 API：

```dotenv
NEXUSPILOT_FILE_RUNTIME_SOCKET=/tmp/nexuspilot-file-runtime/executor.sock
```

- 未配置时 PDF/Office 请求明确失败；没有自动安装、启动执行器、拉取镜像或回退宿主机解析。示例配置没有自动改写用户实际 `.env`。

2026-10-11 修复与验收：

- 已完成本地修复：认证后的 `GET /api/v1/files/capabilities` 返回可选扩展名和执行器状态，不返回路径、镜像标识或密钥。探测只确认服务协议响应，不保证所有文档解析成功；实际上传仍独立处理损坏、超时和限制。服务繁忙、不可达、旧版不支持探测或未配置时，新 Office/PDF 上传在预留配额之前返回 503；已有同一上传键的记录维持原幂等行为。已保存解析结果仍可离线读取。
- 工具路径不另建一套：上传 → 固定隔离解析 → 持久化解析对象 → Run 附件授权 → `read_file_content`／`read_file_table` 等工具 → 保存工具调用和结果 → 模型下一轮。执行器不是可由模型指定命令的工具，不隐式开启 Shell、pip 或 Docker 权限。两种模式按本节前述策略自动提供当前回合的只读文件工具。
- 读取工具的目录描述明确 Office/PDF 支持范围；按 Word、DOCX、Excel、XLSX、PowerPoint、PPTX、PDF 搜索能找到通用正文读取工具，无读取权限时仍不可见。不新增重复的 Provider 专用 Office 工具。
- 前端先查询可用格式，发送 Office/PDF 前再次检查；上传失败保留上一轮运行事实、已保存回答、草稿和附件，不把服务配置错误误报为会话仍在执行。对应页面行为见阶段4，不另立工具阶段。
- 本机 macOS + Docker Desktop、Linux ARM64 既有 `:unified-local` 镜像验证：112 项相关后端测试通过（无跳过），包含 DOCX/XLSX/PPTX/PDF 上传、两轮上下文、脚本模型真实文件工具循环及调用记录、执行器停用后复用解析结果、工具目录检索和资源鉴权。浏览器桌面/手机六项上传失败、格式选择及原文件按钮回归通过，124 项前端单元测试、TypeScript 与 ESLint 通过。旧状态清除顺序已用同一浏览器用例复现发送按钮禁用；修复后通过。这是本地合成文件、SQLite/内存对象存储和脚本 Provider 测试，不是服务器、MySQL/MinIO 或真实 Provider 验收。
- 仍未修改服务器、实际 `.env`、生产数据库或发布镜像。原文件 1 MiB、解析 JSON 55000 字节限制、OCR 等未在本次取消；大文档与上传／上下文大小耦合另待处理。
- 启动时固定本地 Linux 镜像 ID；更新镜像后需显式重启执行器，新版本不会改变已提交 Context。镜像 ID、解析器及依赖版本写入解析来源版本。
- 2026 年 9 月 16 日增加工作表/幻灯片完整位置清单（`office-v2`），需重新构建镜像、通过 `make file-runtime-check` 后重启执行器才能启用；仅更新 API 不会升级正在使用的镜像。API 兼容旧镜像，但不会将旧结果标成目录完整。本机使用已有依赖镜像叠加新脚本，在独立 `nexuspilot-file-runtime:structure-test` 镜像完成六项检查（含空隐藏表、空白与纯图片幻灯片）；默认镜像未替换。全新基础镜像离线构建因缺少缓存且无法下载 apt 依赖失败，不将这次复用依赖验证记为全新构建通过。
- 每请求创建独立容器，继承上述限制；标准输入传文件，标准输出传结构化结果，没有宿主目录挂载，容器日志驱动关闭。主机短暂保存的输入使用私有临时文件句柄，处理完成即释放。
- 请求最大 1,500,000 字节、解码文件最多 1 MiB、输出最多 4 MiB；OOXML ZIP 最多 2048 条目、总解压 20 MiB、单条压缩比最多 200。拒绝路径穿越、重复条目、加密条目、XML 实体声明、宏和嵌入对象；只允许打印机设置这一类不执行的二进制元数据。Excel 最多扫描 200000 个单元格，仍受块/行大小限制。
- 同时最多两份文件，超出立即返回繁忙；单次 Docker 创建最多 30 秒、解析最多 60 秒、清理最多 15 秒，API 总接收等待最多 125 秒。没有自动重试。断开观察连接不跳过清理，但强杀执行器或主机宕机后的孤儿容器恢复尚未实现，不能当作阶段10可靠任务系统。
- Socket 父目录必须由执行器用户拥有且不允许组/其他用户写入；推荐 0700（仅同用户）或 0750（专用共享组）。Socket 对应使用 0600 或 0660；文件模式是实际访问控制，不是模型提示。启动时拒绝替换既有 Socket；正常退出只移除自身未变化的 Socket。
- 清理失败返回执行失败，并在执行器 stderr 记录精确容器名和错误类型，供管理员核对后处理；不打印文件正文、依赖 stderr 或应用密钥。

### Linux 云服务器兼容与验收

文件解析始终运行在 Linux 镜像中；macOS 只运行 Docker 客户端和 Unix Socket 执行器，不使用 Homebrew 解析库或 macOS 沙箱执行 PDF/Office。Windows 原生执行器不在当前范围，可后续使用 Linux/WSL 主机。

在目标服务器按实际 CPU 架构构建，例如 x86_64：

```bash
python3 deployments/file-runtime/manage_runtime.py build --platform linux/amd64 --image nexuspilot-file-runtime:amd64
python3 deployments/file-runtime/manage_runtime.py check --image nexuspilot-file-runtime:amd64
python3 deployments/file-runtime/serve_runtime.py --socket /run/nexuspilot-file-runtime/executor.sock --image nexuspilot-file-runtime:amd64
```

ARM64 服务器改用 `--platform linux/arm64` 与相应镜像标签。检查通过后才配置 API Socket；不复制 macOS `.venv`、Homebrew 路径或默认假定 ARM 镜像能在 x86 运行。构建工具没有推送或部署远程服务器。

云部署由管理员准备专用执行器账户、Docker 访问权及 `/run/nexuspilot-file-runtime` 目录。API 用户只加入 Socket 的专用共享组，不加入 Docker 组；执行器和 API 不共享 Provider/数据库环境文件。若 API 本身容器化，只挂载 Socket 所在专用目录并设置匹配的组身份，禁止挂载 Docker Socket。SELinux/AppArmor、目录组权限、cgroup v2、资源额度和实际 CPU 必须在目标服务器运行上述检查，不通过时不能关闭安全配置以取得成功结果。

本机 macOS Docker Desktop 的 Linux ARM64 六项检查通过，最终检查镜像为 `sha256:d335e479bdd97a0d19ada76b8e9638c26e4f2bce53c0d6b58edcbd08a17f3591`，只证明该 Linux 容器环境。另尝试 `build --platform linux/amd64 --image nexuspilot-file-runtime:amd64-test`，Debian 软件源下载 `libnss3` 返回 HTTP 500 / unexpected EOF，构建失败，未执行该架构解析检查。真实云服务器尚未验收；跨架构模拟运行也不替代云主机的权限、内核与部署检查。下一步应在网络可用的目标主机按其架构重新构建并执行上述检查，不以移除依赖或安全设置绕过失败。

## 个人项目文件工作区补充（2026 年 9 月 5 日设计，2026-10-24首批实施）

项目页面、固定MinIO副本、显式受控本地物化与项目会话已有最小实现；本地库已升级0029，
文件/产物保存、下载、本地副本及跨用户隔离通过真实MySQL/MinIO与浏览器验证，未部署服务器。
当前接口及验证统一见[路线图最小实现](../architecture/platform-roadmap.md#个人项目最小实现2026-10-24)。
本批不向模型开放宿主目录，也不扩展Python权限；完整版本编辑和项目文件工具仍待实施。

本工作项同时承接[路线图的统一文件解析设计](../architecture/platform-roadmap.md#统一文件解析与按需读取设计2026-年-9-月-5-日)：五类已上传附件工具的当前实现见文首，不建立第二套解析器。它们限定 Run/会话允许的固定解析版本，不接受模型提供身份或存储路径。这里后续的项目本地文件/Workspace 读取仍未实现，须补项目成员权限和磁盘隔离，不能用上传附件授权代替。完整动态 `RegisteredTool`、高级选择与目录操作仍按后续工作项实施，不恢复高风险 Shell/Git，也不依赖阶段9 MCP。

统一数据与文件生命周期见[文件上传与个人项目工作区设计](../architecture/platform-roadmap.md#文件上传与个人项目工作区设计)。复用 `llm_project_workspaces`，不能把当前登记 locator 当作真实文件权限；本次不恢复 Shell/Git/任意工具执行。

- 平台管理目录为首选，按后端分配的用户存储命名空间和项目 ID 分隔；既有路径绑定只允许可信管理员或后续本地连接器授权。主机 ID 与规范化根目录只在服务端保留，普通页面只显示安全目录标签和相对路径。
- MinIO 原件显式导入本地工作目录，不默认双向同步；运行前按选定文件创建不可变快照。修改输出先存 Artifact，用户确认应用时校验基线哈希/版本，源文件变化返回冲突，不静默覆盖。
- 首批文件工具按只读范围实施：安全枚举、读取选定相对路径、快照物化和导入；只读也要防路径穿越、符号/硬链接、特殊文件、目录替换竞争、权限失效和数量/大小超限。
- 多用户执行不能靠路径前缀作为隔离；进程/容器仅挂载当前 owner 项目或 Run 快照。主机离线不切到其他主机同名目录；不得挂载宿主机根目录、密钥目录或 Docker Socket。
- 验收使用独立临时目录，覆盖双用户越权、恶意文件名、链接和竞争替换、同名导入、外部编辑冲突、磁盘满、对象保存失败和精确清理；真实目录测试不以纯字符串校验代替。

## 任务工作目录与 Python／Shell 工具接入计划

状态：进行中。Python最小接入已完成限定本地真实验收，包含owner授权、Registry、Tool Call、Artifact及取消；后续清理预览/保存确认和后台恢复按各自记录区分验证范围。Shell无模型入口，不新增公网Python/Shell接口，不将任意代码加入file_parse.v1；联网工具使用单独受控Adapter。

### 当前用途判断（2026-10-23）

固定文件解析器与任务代码执行器是两个不同入口。前者已经将PDF/Office解析为MinIO固定结果，
Agent通过已登记的目录、搜索、范围/定点读取工具获取正文。普通文档查看、摘要和问答不需要
再接Python/Shell，也不需要一个必经文件Agent。任务镜像继承解析镜像的库只表示可复用依赖，
不表示聊天已经具有任意脚本执行权限，更不应默认用模型脚本重新解析每份附件。

保留任务执行器的独立用途：在隔离环境运行用户明确要求验证的代码及固定样例、对授权数据做
确定性计算/转换，并产生可下载的结果文件。代码执行只能证明指定环境和样例的行为，不能证明
任意程序正确，也不能执行任意项目测试而忽略其外部调用、副作用和依赖。现有固定文件工具能
完成的读取应继续使用它们；需要OCR或新格式时先扩展并验收专用解析器，不借Shell绕过限制。

当前建议的最小范围是代码验证与计算，不以“读取PDF”为接入理由。若获授权实施，复用现有
`run_command`结构、无网络镜像与任务快照，补Task/owner授权、Tool Call记录、停止和Artifact保存；
先开放确有用途的解释器，Shell不因Python启用而自动向模型开放。受控SDK、动态创建工具、
联网、运行时pip安装、项目源文件写回均不包含在最小范围内。本次仅澄清规划，不登记命令工具，
该评估没有启用执行权限或修改已有执行器；随后用户授权的Python最小接入状态以下节为准。

### Python最小接入实施（2026-10-23，本地执行验收已完成）

用户随后授权Python代码验证和数据计算，未授权Shell入口。当前代码已增加以下路径，尚未开启
本地运行服务的执行配置，也未部署。上节“待确认”指本次授权之前的评估，不代表仍等待实施授权。

- 只在原生general_agent目录中按当前Run owner开放`run_command@1.0.0`，风险记录为
  `code_execution`、执行方式为`task_container`。快速回复、App、旧工作流不因此获得权限。
  默认关闭；管理员必须同时配置私有socket和明确的用户ID列表，没有通配符或模型自报权限。
  发现、执行和历史结果复用均检查当前授权；执行前及产物发布前复核Run/Task状态与归属。
- 参数为`executable: "python"`、`stdin`、可选`file_ids`、`artifact_ids`和`output_files`。
  额外owner、宿主路径、Shell、命令参数/cwd等字段拒绝。stdin最多64KiB；每次最多8个输入，
  单件8MiB、合计16MiB。UserFile只能来自当前会话允许的附件且仍归owner所有；Artifact只允许
  同Run同Task。输入只读位于`/input/<ID>`，不注入数据库、MinIO或Provider凭据。
- `serve_python.py`为独立受信进程，只监听owner私有目录中的0600 Unix socket，复用原
  `WorkspaceStore/TaskExecutor`。API不加载Docker实现、不持有Docker socket。本地镜像预先构建，
  Linux容器无网络、非root、资源受限，不安装新包。只暴露Python入口不等于能靠语言限制禁止
  Python创建子进程；全部代码和子进程都必须留在同一容器权限与资源限制内。
- 2026-10-30连续目录修改：同user/Run/Task的新调用继承上一次已保存的可写文件快照，
  不继承Python变量。每次仍用独立容器、独立文件代次及本次重新鉴权的只读输入，不把旧/input
  隐式带入。旧Tool Call ID重放读取自己的文件代次，不能被后续覆盖或倒退任务最新快照。
  任务索引用随机ID和完整scope匹配，跨进程锁覆盖执行和导出；未知调用阻止新调用，须恢复原调用。
  取消不推进最新快照，执行前取消也持久记录，之后重试不能重新执行。当前任务仍引用的代次不列入
  清理候选；不自动删除。现有执行器输入校验保持，没有增加内容哈希。
  已有真实Docker/socket文件连续性和在途停止验收；后续独立API/Worker、真实MySQL/MinIO及
  浏览器联合验收也已通过：不显式导入Artifact的第二次计算读取中间文件，产物下载为42，
  在途停止使工作流及执行器均为cancelled且容器移除。期间发现并修复Worker确认后前端过早
  释放提交引用的问题。使用固定模型，不能称为真实供应商效果测试。
  联合证据见[浏览器记录](../../output/security/python-workflow-browser-20261030.json)。
  项目衔接后续验收通过：用户在页面将已有产物显式保存为项目固定副本，只附加其中一个到项目
  对话，list_run_files只返回选中副本；Python以现有file_ids授权输入读取，再通过连续目录生成
  新产物并下载。未选项目文件不进入清单，不挂载整个项目。见
  [项目组合记录](../../output/security/project-python-memory-20261030.json)。不提供隐式双向同步或自动覆盖项目源文件。
  证据见[连续目录记录](../../output/security/python-continuation-20261030.json)。
- 单次Python执行30秒；stdout/stderr各32KiB并标识截断。请求及响应各最多24MiB。
  执行器最多两个并发、最多128个保留工作目录（输入与快照最多约4GiB，加记录开销），到限拒绝，
  不自动删除历史目录。尚无每用户容量调度或崩溃自动恢复；管理员需检查具体已结束目录后维护。
- 输出必须列在`output_files`中，最多8个受验证的普通相对路径，沿用执行器单件8MiB、总计16MiB。
  容器移除确认后经现有Artifact服务保存到MinIO，SQL关联Run/Task并记录元数据，工具结果只给
  Artifact ID/相对路径/大小，不给存储URI。非零退出保持failed，可保留已验证产物和stderr；
  指定输出缺失、存储失败不会返回成功。多产物按件提交，后续失败时已提交项保留并列在错误结果，
  不自动重跑脚本。对象写入后SQL提交失败仍沿用现有Artifact的补偿限制，未增加后台对象清理。
- 共用`llm_tool_calls`和MinIO正文记录；取消向socket发送停止信号，并等待执行器确认容器移除。
  客户端断开也请求停止。API以独立数据库会话检查运行状态，不能只在工具前后检查取消。
  确认失败记`python_stop_unconfirmed`，不声称容器已停止；脚本未完成写入不发布为Artifact。
  已完成代码的产物按件保存，取消与单件上传并发时可能保留已提交产物，但不能把工作流改回成功。
  跨进程恢复不在此范围，Docker故障需要管理员检查保留执行记录。

本地启动前需已构建任务镜像和已有MinIO服务；以下目录仅为示例，请选择未使用的私有位置，
不要挂载用户项目或应用凭据目录。启动不会运行用户代码，只有获授权工具调用才执行：

```bash
mkdir -m 700 /tmp/nexus-python-local
python3 deployments/task-runtime/serve_python.py \
  --root /tmp/nexus-python-local/workspaces \
  --socket /tmp/nexus-python-local/python.sock
```

在忽略的`apps/api/.env`中显式配置并由操作者重启API（本次未代改私有配置或重启）：

```dotenv
NEXUSPILOT_PYTHON_RUNTIME_SOCKET=/tmp/nexus-python-local/python.sock
NEXUSPILOT_PYTHON_EXECUTION_USER_IDS=["实际获授权的Nexus用户ID"]
```

原生Agent先搜索/describe工具，再请求例如：

```json
{"executable":"python","stdin":"from pathlib import Path\nprint(sum([1,2,3]))\nPath('result.csv').write_text('total\\n6\\n')","output_files":["result.csv"]}
```

普通文件阅读继续走已登记读取工具，不因上传附件自动执行代码。原有Shell管理员执行器能力未删除，
Python socket和模型Schema均不接受Shell；受控SDK、动态工具、联网和源码写回未实现。

验证状态：新增测试先因模块缺失6项失败；随后复现并修复了产物失败回滚影响工作流对象、
无效参数历史被再次解析、长工具期间未观察取消的问题。测试期间磁盘写满造成SQLite建立失败，
用户释放空间后恢复。最终执行以下命令（工作目录apps/api）：

```bash
.venv/bin/pytest -q tests/test_python_tool.py tests/test_python_runtime.py tests/test_tool_catalog.py --tb=short
# 38 passed, 2 skipped，4.61秒；跳过项是显式要求Docker/MinIO的两个测试。
.venv/bin/pytest -q tests/test_application_tool_loop.py tests/test_workflow_execution_tasks.py tests/test_general_agent.py tests/test_api_import.py --tb=short
# 63 passed，95.75秒。
NEXUSPILOT_TEST_TASK_RUNTIME=1 .venv/bin/pytest -q tests/test_python_runtime.py tests/test_python_tool.py -k real_python --tb=short
# 初始化失败：Docker image inspect两次各30秒超时，未进入容器运行或MinIO保存。
```

确定性检查使用固定模型、隔离SQLite与内存对象存储，另有真实Unix socket服务的取消信号检查；
覆盖未授权/撤销、Shell/身份参数拒绝、其他用户Artifact拒绝、正常输出、非零退出、非法执行器结果、
产物保存失败、工具调用正文保存、产物下载和工作流停止。Ruff及`git diff --check`通过。
未调用付费模型；未改私有授权配置，未提交、推送或部署。

以上为恢复前的历史检查。随后用户明确授权强制退出卡住的Docker后台进程；退出已确认的
backend/build/docker-agent进程后重启Docker Desktop，引擎恢复为29.6.2，并启动原有两组
MySQL/MinIO容器，没有删除镜像、卷或业务数据。

恢复后首次实际测试为1通过、1失败：Python计算和MinIO产物保存通过，停止测试的
`docker top -eo args`被当前引擎拒绝（缺少PID列）。补充失败诊断确认原因后改为`pid,args`，
另增加工作流取消API到实际Python容器的完整停止测试，等待观察到Python进程后才取消。

```bash
NEXUSPILOT_TEST_TASK_RUNTIME=1 .venv/bin/pytest -q tests/test_python_runtime.py tests/test_python_tool.py tests/test_tool_catalog.py --tb=short
# 41 passed，9.85秒，无跳过；含3项真实基础设施测试。
```

实际验证了CSV求和结果6、结果文件字节下载、同调用ID不重复执行、非零退出诊断、Socket在途取消，
以及工作流显式取消后容器移除、工作流保持cancelled且无最终回答/后续模型请求。产物通过真实
MinIO保存并下载；仅测试创建的对象在测试后清理。模型仍为固定测试Provider，记录仍用隔离SQLite，
普通会话正文用测试存储；不将其描述为真实模型或MySQL联调。既有App工具、后台工作流、
general_agent及API导入回归命令再次执行为63通过、30.62秒。未启用私有用户授权配置，未部署。

### OpenCode Go与MySQL/MinIO真实Python联调（2026-10-24）

先提交此前实现、测试和记录为`e3d3d7d`，没有推送。随后按用户授权在忽略的
`apps/api/.env`配置Python私有socket和本地账号`nexuspilot-web`的授权列表；不保存凭据到文档。
独立执行器使用`/tmp/nexus-python-local/python.sock`；API联调实例监听127.0.0.1:8002。
既有8000/8001未重启：数据库仍有运行中记录，未为此测试中断其他工作。
因此私有配置已持久写入且8002已生效，旧API进程需安全重启后才能加载新授权。
真实MySQL迁移为`20261023_0026`，没有重建用户或数据；对象存储为本地真实MinIO。

模型均为`opencode/deepseek-v4.1-flash`，地址为已登记的Go端点，审核策略为`never`，
本次验证代码执行流程，不评价模型知识性回答。未切换其他Provider。

| 场景 | 终态 | 总耗时 | 模型调用数 | 输入token | 输出token | 缓存输入token | 推理token |
|---|---|---:|---:|---:|---:|---:|---:|
| Python计算并保存下载CSV | completed | 10.108秒 | 4 | 11568 | 432 | 9472 | 71 |
| Python运行中显式停止 | cancelled | 8.859秒 | 3 | 7898 | 233 | 6144 | 64 |

Token来自保存的供应商返回值，缓存输入包含在输入内，推理token不额外叠加输出。
计算Run `b398f474-cca3-4136-ae15-83f32346ec15`，工作流
`b2629a67-bf20-4ba0-b5d5-eabaf8a0591c`：模型发现、加载后执行Python一次，最终文本存在。
Artifact `a279b4ee-7970-413e-8ba9-23486d5af7ab`的`result.csv`下载HTTP200、9字节，
与预期`total\n69\n`一致；产物及运行记录保留供查看。

停止Run `2a5b0b8b-d3aa-4f0d-acd8-b497f53127b8`，工作流
`d71ad0f3-6e44-43dd-bf3a-8c5bc5b03f67`：观察到真实容器Python进程后才调用取消，
HTTP200，0.692秒后启动请求结束；工具记录cancelled/python_cancelled，无最终回答。
随后只读复核工作流仍为cancelled，实际执行容器已移除。未用任务结束后的取消冒充在途停止。

命令（apps/api目录）：

```bash
PYTHONPATH=src .venv/bin/python -m nexuspilot_api.commands.verify_python_agent
PYTHONPATH=src .venv/bin/python -m nexuspilot_api.commands.verify_python_agent --verify-saved
```

第一条会产生两次真实Agent Run及模型用量，不应无授权重复运行；第二条仅复核已有结果，
不请求模型。元数据记录见[本次真实验证](../../output/security/python-agent-opencode-go-20261024.json)。
此前固定Provider/SQLite的41项及63项回归仍是独立证据，不计为本次真实调用。
本次未修改业务实现、未开放Shell、未推送或部署；联调脚本和记录在先前提交之后新增。

### 本地执行器实现与运行（2026-10-09）

> 当前接入状态补充见上方Python最小接入及下方真实联调；本节保留独立执行器首次实现记录，
> 其中“API尚不调用”描述2026-10-09，不代表2026-10-24的Python接入现状。

新增 `deployments/task-runtime/task_runtime.py` 与独立 Dockerfile；仅供受信本地执行进程或管理员调用，没有 Socket/HTTP 监听器。API 和 Web 尚不调用它，也不获得 Docker 访问权。`WorkspaceStore` 保存目录，`TaskExecutor` 执行结构化 `run_command`；相同的名称与字段供后续 Registry 接入，不另外设计面向模型的执行接口。

- 目录与权限：必须指定归当前系统用户所有的 `0700` 根目录，平台引用使用随机 UUID，记录 `user_id/run_id/task_id`，每次读写要求三者精确匹配。两项开关必须同时允许：执行器 `enabled` 与目录 `allow_execute`。这里的 scope 由受信调用方传入，**不是认证令牌**；不得直接把浏览器或模型传来的身份转交该类。真实数据库所有权检查仍待接入。
- 输入：受信调用方提供文件字节及 SHA-256，创建时检查，每次执行前重新检查完整输入集合、文件类型和哈希；容器只读挂载该目录。工作文件不以可写宿主目录挂载，而是在 32 MiB tmpfs 中运行，最多导出 128 个普通文件、每文件 8 MiB、合计 16 MiB。拒绝路径穿越、软/硬链接、特殊文件和超限输出；空文件夹也随快照保存。
- 连续性：每次 Python/Shell 是新 Linux 容器，使用上次成功保存的文件快照，不保留 Python 变量。相同任务通过跨进程文件锁串行；同一个执行根目录最多同时运行两个容器。相同调用 UUID 和参数只返回已保存的结果；改参数复用 UUID 拒绝。每个目录最多 32 次命令，保存的历史快照暂不自动删除；最多可能保留约 512 MiB 文件快照及调用记录，正式多用户启用前需补用户总配额与回收策略。
- 命令：只允许 `python` 与 `shell`，参数为相对脚本路径及脚本参数，或通过有界 stdin 提供代码；`cwd` 仅允许任务目录中的相对路径。Python 使用 `-I -B -u`；Shell 使用 stdin/脚本，不开放 `-c`。宿主始终使用 argv 数组，不执行脚本。默认执行期限 30 秒，受信调用方最多 60 秒；stdout/stderr 各保留 32 KiB，UTF-8 替换后也检查字节上限，并分别返回截断标记与退出码。这些是执行资源限制，不是模型输出 token 上限。
- 容器：本地镜像先解析为固定 ID，禁止自动拉取；非 root、只读基础文件系统、无网络、删除 Linux capabilities、禁止新权限、256 MiB 内存、1 CPU、64 进程、独立有限 `/tmp`。不传入 API `.env`、MinIO 凭据或 Docker Socket。任务镜像从已有解析镜像离线派生，保留 Office/PDF 依赖，移除 `pip`/`ensurepip`；不提供运行时安装入口。任意 Python 仍可以运行任务自身代码，不能把移除 pip 宣称为禁止所有自带 Python 模块。
- 完成与失败：只有确认仅剩固定容器保活进程后，才用固定 tar 读取 tmpfs，并在宿主校验归档。Docker Desktop 的 `docker cp` 不适合此 tmpfs 导出，不能据其空结果宣称保存成功。有效结果及调用状态落盘后再移除本次容器；非零退出可保留已验证文件，但状态仍是失败。脚本留下后台进程时拒绝本次快照；超时/取消终止整个容器、丢弃本次未完成写入，保留上一次已保存快照。
- 保存失败：冻结容器并保留具体容器名与 `executing/cleanup_pending` 状态，后续调用拒绝重跑。重建执行器对象也会发现该状态，但**没有自动恢复**；暂停容器的 tmpfs 仍会在 Docker/主机重启后丢失，因此此记录不等于持久 Artifact。完成快照以文件 fsync、目录 fsync 和状态原子替换保存。本地调用记录位于工作目录，不写入应用数据库；MinIO/Artifact 保存、管理员恢复及确认后精确清理仍待实现。

运行前需要 Docker Desktop（macOS）或 Linux Docker，以及已构建的 `nexuspilot-file-runtime:local`。不依赖宿主 Office/PDF 库，也不读取应用 `.env`：

```bash
make task-runtime-build
make task-runtime-test
```

`task-runtime-build` 先检查本地基础镜像，构建时 `--network=none --pull=false`，不会重建或覆盖原文件解析镜像。当前在 macOS 的 Linux ARM64 容器验证；没有把该结果算作 Linux 云主机或 AMD64 验收。

管理员命令以 stdin 接受一条 JSON，必须显式指定 `--root /absolute/private/task-root`；创建与执行均需 `--enable-execution`。例如先向 `python3 deployments/task-runtime/task_runtime.py --root /absolute/private/task-root --enable-execution` 输入：

```json
{"action":"create","scope":{"user_id":"local-user","run_id":"local-run","task_id":"local-task"}}
```

使用返回的真实 `workspace_reference` 和新生成的调用 UUID，再向相同命令输入（占位值需替换，不作为已有记录）：

```json
{"action":"run_command","workspace_reference":"<创建结果中的 UUID>","scope":{"user_id":"local-user","run_id":"local-run","task_id":"local-task"},"call_id":"<新的 UUID>","command":{"executable":"python","stdin":"from pathlib import Path\nPath('result.txt').write_text('hello')\nprint('saved')"}}
```

输入文件导入目前由 `WorkspaceStore.create(inputs=..., hashes=...)` 的受信 Python 调用提供，CLI 不接受宿主文件路径。返回结果包含状态、输出/截断标记、退出码、镜像 ID 和已保存文件的相对路径/大小/哈希；不要将管理员命令包装成未经鉴权的公网接口。

本批测试先确认执行器缺失失败；随后补充并复现了快照根被符号链接替换、二进制输出转 UTF-8 后超限、空文件夹丢失三项问题，再修改实现。真实 Docker 测试也发现并修正了 tmpfs 导出与直接复用含 pip 镜像的问题。验证命令为 `NEXUSPILOT_TEST_TASK_RUNTIME=1 apps/api/.venv/bin/pytest -c apps/api/pyproject.toml apps/api/tests/test_task_runtime.py apps/api/tests/test_tool_catalog.py apps/api/tests/test_agent_tool_discovery.py apps/api/tests/test_agent_file_tools.py apps/api/tests/test_office_runtime_executor.py -q -rs`；截至本批检查为 78 通过、2 跳过（两个既有 Office/PDF 实际 Socket 样本未开启，本次没有修改解析执行器）。任务测试包含实际 Docker Desktop Linux ARM64 容器，不使用模拟执行器代替；模型流程回归仍使用测试 Provider/数据库/对象存储。任务镜像 ID 为 `sha256:db92d5d8e63f5c70d77535267e573ca308a9199b80f07d7134156350268c4b95`；Ruff 与差异空白检查通过。当前没有数据库迁移、真实 Provider 调用或服务器部署，前端未修改，未执行浏览器检查。

### 执行产物保存、下载与保留时间（2026-10-24）

当前实现：Python调用通过`output_files`显式选择输出；执行器确认容器清理并校验输出后，
API复用Artifact服务将完整文件写入MinIO，MySQL保存Run/Task归属、文件名、大小及对象引用。
未指定的临时文件不会自动发布。非零退出可保留已确认保存的文件，但工具仍为失败；取消不发布
尚未完成的输出，也不删除之前已保存的产物。单文件8MiB、总输出16MiB限制保持不变。

Web在回复结束后按Run查询`python_output`产物，展示文件名、大小与下载操作；失败或取消的
回复也能显示此前已提交文件，刷新后从服务器重新获取。列表按50条分页，可继续加载，
请求失败显示重试而非空列表。只开放GET列表/详情/内容代理，不开放浏览器产物写入和删除。
下载使用现有后端owner校验及MinIO读取；错误响应不保存为文件，不向浏览器暴露对象URI或凭据。

**时间规划核查：** 已有工作目录生命周期要求先保存再清理、失败保留待处理状态，尚无确定的
Artifact保留天数、`expires_at`字段或自动删除任务。已保存产物当前不会由应用按天数自动删除，
但这不是永久保存或备份承诺；管理员删除、存储故障和外部bucket生命周期仍会影响可用性。
Provider私有续接状态的过期清理不是产物保留策略，不能套用到用户文件。
本地执行器目前最多保留128个工作目录，没有自动清理；容器移除不等于宿主快照或MinIO文件删除。

后续实施保留策略前须确认默认期限/用户可选期限、按创建还是最后访问计时、关联会话或任务
仍引用时的保留要求，以及备份恢复安排；再设计到期标记、下载状态、引用复核、准确对象清理
和失败重试。本次只记录缺项，不新增TTL、不配置bucket生命周期、不删除现有文件。

本次验证：只读代理新增测试先复现未开放路由，修正后代理/策略32项通过；TypeScript与新增文件
ESLint通过。后端既有产物/Python测试19通过、2跳过（显式真实Docker测试未开启）；资源归属
回归2通过。浏览器使用合成对话显示上一轮真实Run产物，真实前端代理/API/MinIO列表和下载
通过，下载`result.csv`内容为`total\n69\n`；桌面与390px文件区域已查看，模拟503下载显示错误。
截图位于`output/playwright/python-artifacts-desktop.png`、`python-artifacts-mobile.png`。
刷新后文件列表恢复通过；前端完整`npm test`为173通过。浏览器控制台的404来自合成会话
特意返回的空latest-run，503来自下载失败用例，不计为真实服务故障。
本次未新增真实模型调用，浏览器合成对话不算新的完整模型工作流验收。

### 只读清理预览、保存确认和调用记录保留（2026-10-24）

本批按用户授权实施以下三项，不实施删除命令、自动清理或MinIO生命周期规则。
产物默认不自动过期，历史产物不补设到期时间。原有其他规划修改保留。

- 执行器在工作目录之外的`call-<id>.json`保留调用指纹、服务端scope、目录引用和执行终态，
  以及输出路径/大小/内容校验值；不复制源代码、输入或文件正文到该记录。
  `call-<id>.lock`覆盖执行、导出、终态记录和确认处理，不能随工作目录一起删除。
- API在MinIO上传及Artifact数据库提交后，通过原私有Unix socket发送`confirm_publication`。
  其中包含服务端确定的user/Run/Task、Tool Call ID、逐文件Artifact ID/路径/大小/内容校验值。
  执行器校验scope和实际导出清单完全匹配；同一确认可重复，冲突确认拒绝。
  没有输出的正常调用也提交空确认；指定输出缺失或部分保存失败不能确认整次发布。
- 确认丢失时文件和数据库记录保持可用，工具结果标识`publication_confirmed=false`；
  目录继续保持publication_pending，不重跑代码、不把已保存文件改成保存失败。
  本批没有确认补发后台任务；需要后续受信恢复流程按已提交Artifact补发。
  取消中未走完API确认流程的目录同样保留待处理，不假装满足72小时清理条件。
- 目录缺失但调用记录仍在时，返回`python_result_unavailable`及已有产物引用，API明确报告
  结果不可用，不创建替代目录、不重新执行。修改原调用参数仍拒绝。此保护跨执行器重启有效，
  前提是保留外部调用记录；删除整个执行根目录不在可保证范围内。
- 兼容旧执行器响应（没有确认能力字段）和旧目录，不因此阻止原工具运行；旧记录未获得
  新确认前不列为清理候选，不伪造历史上传成功。现有业务API与工具参数没有增加模型可填字段。

只读预览命令（无需启动Docker或API，也不读取凭据）：

```bash
python3 deployments/task-runtime/python_retention.py --root /tmp/nexus-python-local/workspaces
```

预览不创建锁文件、不更新状态、不删除文件。输出调用ID、目录引用、可检查目录的字节数、
是否满足本地预览条件及原因。已确认成功调用按执行结束和保存确认中较晚时间加24小时，
已确认失败/取消/超时按72小时；未到期、忙碌、状态未知、缺少保存确认、旧记录均阻止列为候选。
目录已经缺失时仍显示保留的调用记录，不当作新任务。预览取得现有调用锁及工作目录锁，
不通过“年龄大”推断进程已停止。

`eligible=true`只表示本地记录在检查时满足候选条件，不是删除授权；未来真正删除仍需重新
检查锁、实际容器、API/数据库引用和保存状态。远端Artifact本身的保留期限不由此命令控制。
独立手动清理、准确对象删除、删除失败重试和后台定时清理仍未实现，自动删除保持关闭。独立Worker及限定恢复已有实现；未完成的扩展故障验收见阶段10，不再把全部跨进程恢复列为未实现。

验证：先修正测试镜像ID和只读输入目录的模拟移除方式，再复现预览模块缺失、缺失目录仍进入
执行器的失败用例。最终在apps/api执行：

```bash
NEXUSPILOT_TEST_TASK_RUNTIME=1 .venv/bin/pytest -q tests/test_python_retention.py tests/test_python_runtime.py tests/test_python_tool.py --tb=short
# 31 passed，8.36秒，无跳过。
```

覆盖确认晚于数据库提交、确认丢失不重跑/文件仍可下载、清单不完整/冲突/归属错误拒绝、
无输出确认、24/72小时预览、忙碌/旧记录/未知状态阻止候选，以及目录缺失并重建执行器后不再运行。
三项真实基础设施测试使用Docker/MinIO，模型为固定Provider，数据库为隔离SQLite，不计为
真实模型或MySQL联调。Ruff和差异检查通过。对既有本地根目录的只读检查发现两条旧调用记录，
均为legacy_or_missing_metadata、eligible=false，没有修改或删除；未重启现有API/执行器。

### 工作目录归属与生命周期

- 由平台依据已认证的 user、Run、Task 分配任务工作目录和 `workspace_reference`，模型只使用获准的相对路径；无 Project 的任务也可以创建临时目录，不以项目分类页面为前置。项目 Workspace 与任务临时目录不能共用一个可写根目录。
- 输入文件从当前任务获准的不可变 UserFile/Artifact 物化，核对哈希后放在只读输入区；工作区和输出区单独可写。API/受信服务负责对象存储读写，执行容器不获得 MinIO 或 Provider 密钥。
- 同一任务后续工具调用复用该工作目录，不要求复用 Python 进程内变量；首版 Python 为每次调用独立进程，不实现 Notebook 内核。可每次创建临时容器、仅挂载该任务目录，实现文件连续性；模型无权指定宿主路径、容器或挂载参数。
- 写入与执行在同一 Workspace 串行，读取与写入互斥或返回明确冲突。取消/终止时先停止实际进程，确认没有执行后保存获准输出 Artifact；校验文件类型、路径、大小及归属，拒绝通过软/硬链接和特殊文件导出其他数据。
- 输出持久化成功后才按任务策略清理精确工作目录；保存失败保留待处理记录，不因清理删除唯一结果。未知执行结果不自动重跑。API/执行器崩溃后的工作目录发现与处理必须记录状态，阶段10完成前不宣称自动续跑。

### 复用工具定义与调用过程

`RegisteredTool.input_schema → Provider ToolDefinition → ToolCall → ToolExecutionRequest → Registry/权限/Workspace 检查 → ExecutionBackend → ToolExecutionResult → Tool Message` 是唯一模型工具调用流程。

- `ToolDefinition`、`ToolCall` 和 Tool Message 已在 `packages/models` 定义；内置只读 Registry、执行服务和审计写入已有实现。任务工作目录及 Python/Shell 还需补执行权限、环境和结果保存，不能仅登记 Schema 就声称工具可用。
- 文件工具复用既定 `list_run_files`、`get_file_outline`、`search_file_content`、`read_file_content`、`read_file_table`；工作目录工具复用 `list_files`、`read_file`、`write_file` 等既有目录。第一批文件分析不依赖 Git 工具，也不新增一个强制“文件 Agent”。
- Python／Shell 使用已有 `run_command` 的结构化 `executable`、`arguments[]`、相对工作目录和有界 stdin，不再新增一套通用 `execute_python`/`execute_shell` 合同。平台把允许的解释器标识解析为镜像内固定程序，宿主启动器始终使用参数数组和 `shell=False`。
- Python 只在任务沙箱内执行，首版允许已保存的获准脚本路径或有界 stdin，使用隔离启动参数；脚本读写仍依赖容器挂载/权限约束。不能把“可执行文件在允许列表”当成脚本行为已获安全证明。
- Shell 作为显式 `execute` 策略下的解释器运行，只接受工作目录内受控脚本或有界 stdin；首版不允许模型通过 `sh -c`、`bash -c` 拼出另一套未审计命令入口。脚本中的管道/子进程由容器内 Shell 解释，不能在宿主运行；其权限等同通用代码执行，不能按只读工具授权。
- 工具由 Task 明确授予能力，部署策略控制是否启用，模型不能自报 owner、权限、超时上限或 Workspace。审核节点的自然语言同意不能代替程序授权。未授权时不向模型提供定义，绕过调用时仍在执行前拒绝。
- Agent 模块将工具结果和来源放回模型消息，控制循环、费用和取消；执行 Service 本身不调用模型。两部分在本计划共同验收；保留 `model_only_v1` 无工具行为，通过 `tool_enabled_v1` 启用。

### pip 与依赖规则

- pip 仅在受信镜像构建时使用。依赖新增通过修改清单、构建、测试、固定新镜像版本和发布完成；任务期间不提供安装工具或软件源访问，不写宿主/基础镜像的 Python 环境。
- 不把 `PIP_NO_INDEX` 或命令字符串过滤当成隔离。运行镜像与依赖只读、容器网络禁用；可在后续镜像实现中不携带构建用 pip，Python 任意代码仍按执行权限处理。任务目录能写文件不等于授予包安装或联网权限，也不承诺静态检查能识别所有自带 Python 代码。
- 缺少依赖时明确返回环境能力不足，不能隐式联网安装、切到宿主运行或让模型改用 Docker。首次镜像下载/构建耗时与任务执行耗时分开记录。

### 前置测试与交付限制

先补 Registry/参数/授权/重复 Tool Call 测试，再实现工作目录物化和执行。真实容器测试至少覆盖双用户双任务隔离、第二次调用读取第一次输出、输入只读、链接逃逸、环境变量/密钥不可见、网络/安装请求拒绝、stdout/stderr 并发输出、非零退出、超时和取消、结果存储失败及精确清理。Python/Shell 均按可执行任意代码的风险验证，不能仅凭固定解析器安全测试通过就开放。

只读文件工具已可本地使用；`run_command` 的本地执行器已实施，但在接入数据库身份、调用记录、Artifact 与取消流程之前仍不向 Agent 启用。没有实施任务目录表迁移。下一步按此处现有工具定义和调用过程完成受信执行服务连接及 Agent 接入，不把管理员 CLI 变成模型直连入口。阶段10负责脱离观察连接的执行所有权与重启恢复，本工作项不另建内存后台任务冒充可靠 Worker。

## 核心合同

阶段2统一解析实施补充：历史 Poppler 隔离启动组件已有 macOS 验证，2026-10-04 目标 Linux API 容器的嵌套隔离失败。2026-10-07 已在本地代码中迁移到专用解析执行器；该迁移仍不代表通用工具登记、授权器或模型工具已完成，固定格式解析接口不能接受任意命令。

### 工具描述

工具注册表中的执行描述建议命名为 `RegisteredTool`，避免与 Provider 合同中的 `ToolDefinition` 混为一谈：

```python
class RegisteredTool:
    name: str
    version: str
    description: str
    input_schema: dict
    output_schema: dict
    usage_examples: list[dict]
    implementation_reference: str
    execution_environment_reference: str | None
    dependency_versions: dict[str, str]
    visibility_scope: str
    required_capabilities: set[ToolCapability]
    is_read_only: bool
    is_concurrency_safe: bool
    default_timeout_seconds: int
    maximum_timeout_seconds: int
```

- 内置工具的 Schema 从 Pydantic 输入/输出类型生成；生成工具使用经校验的声明式 Schema。Registry 保存统一 Schema，Provider `ToolDefinition` 直接从它投影，不手工维护第二份输入合同，也不在 API 中导入生成代码。
- Registry 拒绝重复 `(name, version)`、不符合命名规则的工具和没有输入/输出模型的执行器。
- 模型请求只看到本次任务被策略允许的工具子集，不把“注册成功”解释为“任何 Agent 都有权调用”。
- 工具版本进入审计记录；版本变化不能改变已经开始的 Tool Call 语义。

### 执行请求

建议内部请求命名为 `ToolExecutionRequest`：

```text
platform_tool_call_id
provider_tool_call_id
model_attempt_id
run_id
task_id
user_id
project_id
tool_name
tool_version
arguments
workspace_reference
idempotency_key
requested_timeout_seconds
```

这些 ID 由内部调用上下文和数据库关系确认。模型只能产生 `provider_tool_call_id`、工具名和 arguments，不能自行声明 `user_id`、Workspace、权限、超时上限或幂等键。

### 执行结果

建议返回 `ToolExecutionResult`：

```text
platform_tool_call_id
status
output
output_preview
result_artifact_id
stdout_preview
stderr_preview
exit_code
duration_ms
is_output_truncated
error_code
error_message
```

- `output` 必须符合工具输出模型，并具有总字节上限。
- 大输出保存为 Artifact，模型只接收有界摘要和 `artifact_id`，不接收 MinIO URI。
- stdout、stderr 和异常文本先脱敏再保存；凭据、Authorization、Cookie 和环境变量值不进入模型上下文。
- Tool Runtime 返回事实，不生成自然语言解释；如何向模型表达由阶段3统一处理。

## 工具目录和实施顺序

阶段7仍是一个阶段，不拆成新的阶段编号。按风险从低到高逐项启用：

| 工具 | 含义 | 初始能力 | 并发规则 | 主要限制 |
|---|---|---|---|---|
| `list_files` | 列出 Workspace 内目录与文件元数据 | `read` | 没有写工具运行时可并行 | 不跟随符号链接；限制深度、数量和隐藏目录 |
| `read_file` | 读取 Workspace 内文本文件的有界片段 | `read` | 没有同文件写入时可并行 | 拒绝二进制、超大文件和越界路径；支持行范围而非整库读取 |
| `search_text` | 使用 ripgrep 搜索文本并返回文件、行号和证据 | `read` | 可并行，但受每 Run 并发上限约束 | 固定参数模板、`--no-config`、不跟随链接、限制结果数/单行长度/总输出 |
| `git_status` | 返回隔离 Workspace 的稳定 Git 状态 | `read` | 与写工具互斥 | 使用 Porcelain v2；不执行 hook，不修改配置或索引 |
| `git_diff` | 返回受限差异及统计 | `read` | 与写工具互斥 | 禁止外部 diff 驱动；限制路径、大小和二进制内容 |
| `write_file` | 在可写隔离 Workspace 创建或完整替换单个文本文件 | `write` | 同一 Workspace 写操作串行 | 原子临时文件替换；禁止覆盖符号链接、超大文件和仓库外路径 |
| `apply_patch` | 应用可复核的文本补丁 | `write` | 同一 Workspace 写操作串行 | 先解析和预检全部目标，避免可预见的部分写入；意外中断时返回实际修改文件清单，不虚构全部回滚 |
| `run_command` | 在隔离执行后端运行结构化 argv | `execute` | 默认串行 | 不使用 Shell 字符串；命令允许列表；无网络；限制进程、CPU、内存、时间和输出 |

通用工具的原定实施批次先完成 `list_files`、`read_file`、`search_text`、`git_status` 和 `git_diff`，再在路径竞争测试通过后增加 `write_file`、`apply_patch`。2026 年 10 月 6 日确认的文件解析部署与任务文件分析优先按上方专项计划执行，不以 Git 工具实现为前置条件，也不恢复其他暂停项。`run_command` 必须等隔离执行后端通过真实 Docker 安全验证后才能启用；普通进程单元测试通过不代表该工具可用。

## 权限模型

### 能力类别

沿用总体规划中的五类能力：

```text
read
write
execute
network
external_side_effect
```

它们不是简单从低到高的单一枚举。例如命令可能同时需要 `execute + network`。现有 `risk_level` 继续保存便于查询的最高风险摘要，同时增加结构化 `required_capabilities` 和策略证据，不能只用一个字符串完成授权。

### 判定输入

权限判定器至少读取：

```text
tool name + version
registered capabilities
run/task/user/project relationship
workspace reference and access mode
task-granted capabilities
deployment policy version
requested paths/command/network
whether an isolated backend is available
```

模型输入中的 `risk_level`、`allowed_paths`、`requires_approval` 或类似字段一律不可信。

### 已注册且已启用工具的默认规则

下表不启用尚未实现或暂停的工具；Git/联网等仍按文首范围保持关闭。

| 操作 | 默认决定 |
|---|---|
| 读取绑定 Workspace 内普通项目文件 | 策略允许 |
| 搜索代码 | 策略允许 |
| Git status/diff | 策略允许 |
| 写入显式可写的隔离 Workspace | Task 已授予 `write` 时允许 |
| 在原始仓库写入 | 拒绝 |
| 执行命令 | 只有隔离后端、允许命令和 `execute` 能力同时满足时允许 |
| 网络访问 | 拒绝 |
| 外部副作用 | 拒绝 |
| 读取密钥、系统目录或 Workspace 外路径 | 拒绝 |
| 需要用户批准的操作 | 记录 `approval_required` 后等待；批准产品接口未实现前安全停止，不伪造批准 |

最终用户批准复用阶段5当前用户身份，相关交互和服务端一次性批准在本计划统一交付；不等待阶段4全部完成。在批准能力完成前，策略要求批准的调用只能停止，不能由内部 API Key 自动代替用户同意。

## Workspace 与路径安全

- Tool Runtime 只接受平台创建并登记的 `workspace_reference`，不接受模型提交绝对路径。
- 执行上下文把 reference 解析为规范 Workspace root；工具输入路径必须是相对路径。
- 读取前解析规范路径并确认仍在 root 内；不跟随符号链接。写入不存在文件时还要解析和验证最近存在父目录。
- `.ssh`、`.aws`、`.gnupg`、凭据文件、系统目录、宿主用户目录和 Docker Socket 永久拒绝，即使它们被软链接进 Workspace。
- 文件类型判断不能只依赖扩展名；读取工具拒绝包含 NUL 字节的内容，并使用严格字节上限。
- 路径预检与实际打开之间存在竞争窗口。真实安全门禁必须包含符号链接替换测试；高风险写入优先在独占隔离 Workspace 内完成，不能只依赖字符串 `startswith`。
- Git 工具内部可以访问仓库元数据，但模型不能通过 `read_file` 直接遍历 `.git`。

## 命令执行与容器隔离

`run_command` 接收结构化内容：

```text
executable
arguments[]
working_directory
timeout_seconds
stdin_text（可选且有界）
```

约束：

- 宿主执行器使用参数数组执行，不拼接 Shell 命令，不使用 `shell=True`。后续受控 Shell 解释器仅按上方任务工具计划在容器内运行脚本或 stdin，不把脚本文本传给宿主 Shell。
- 可执行文件必须来自按任务类型配置的允许列表；不继承宿主完整 `PATH` 或环境变量。
- 子进程使用最小环境变量白名单，不传入平台 API Key、数据库、MinIO 或 Provider 凭据。
- 超时先终止整个进程组，宽限期后强制结束；必须同时持续读取 stdout/stderr，避免管道填满造成死锁。
- 输出按流和总量限制；超过预览上限继续有界排空或终止，并标记截断，不能无限读入内存。
- 非零退出码是已完成的命令结果，不等同于 Tool Runtime 内部异常。

生产执行后端至少满足：非 root 用户、只挂载指定 Workspace、根文件系统只读、禁止 privileged/host PID/host network、删除额外 Linux capabilities、`no-new-privileges`、默认无网络、进程/CPU/内存限制、受控临时目录、确定超时和容器清理。Docker 官方说明容器默认没有 CPU/内存限制，因此这些限制必须显式配置。

Docker daemon 或 socket 本身具有高权限。API 进程不能把 socket 暴露给模型生成的命令；实施时优先将隔离执行适配器放在权限更小的独立执行边界。若只能让 API 进程直接访问 Docker daemon，必须在风险评审后才能启用 `run_command`，阶段7状态继续保持“进行中”。

## 同步执行和事务边界

```text
阶段3或内部测试提交 ToolExecutionRequest
  ↓
Registry 查找固定版本 + Pydantic 参数校验
  ↓
关系与 Workspace 校验
  ↓
PermissionPolicy 计算并保存决定
  ↓ commit：先留下 requested/denied 事实
ExecutionBackend 执行（不持有数据库事务）
  ↓
结果校验、脱敏、截断和 Artifact 保存
  ↓ commit
更新 llm_tool_calls 为 completed/failed/timed_out/outcome_unknown
  ↓
返回 ToolExecutionResult
```

- 权限事实无法提交时不执行工具，避免无审计副作用。
- 工具执行期间不持有请求数据库事务或连接。
- 只读工具在结果保存失败后可以使用相同幂等键安全重建；写入和执行工具不能盲目重试。
- 写入或命令已经产生副作用，但结果保存失败时标记 `outcome_unknown`，交给阶段3决定重新调查或请求用户确认。
- 同一 `(model_attempt_id, provider_tool_call_id)` 只能创建一个逻辑 Tool Call；重复收到时返回已有终态，运行中或未知状态不重复执行。
- 当前同步模式下请求取消会传播到执行后端，但只能在安全点终止；已经完成的文件写入或命令副作用不会自动回滚。

## 状态与错误合同

建议 Tool Call 状态固定为：

```text
requested
permission_denied
approval_required
running
completed
failed
timed_out
cancelled
outcome_unknown
```

稳定错误至少区分：

```text
tool_not_registered
tool_version_not_available
invalid_tool_arguments
tool_permission_denied
tool_approval_required
workspace_not_found
workspace_path_denied
workspace_changed
tool_dependency_unavailable
tool_execution_timeout
tool_output_limit_exceeded
tool_process_failed
tool_result_persistence_failed
tool_execution_outcome_unknown
```

- 输入、权限和路径错误不可重试。
- `rg`、Git、Docker 等依赖缺失返回 `tool_dependency_unavailable`，不能伪装成空结果。
- timeout 不等于进程一定没有产生副作用；写/执行工具超时后根据执行后端确认结果决定 `timed_out` 或 `outcome_unknown`。
- 对外错误不包含宿主绝对路径、命令环境、容器 ID、密钥或完整 stderr；内部审计保存脱敏和有界证据。

## 数据模型调整规划

现有 `llm_tool_calls` 保留，不创建第二张含义相同的工具调用表。实施迁移前先建立公共状态和兼容测试，拟补充：

```text
provider_tool_call_id
task_id（如确认查询和归属需要直接外键）
tool_version
idempotency_key
required_capabilities_json
policy_version
permission_reason_code
output_preview
output_content_hash
result_artifact_id
exit_code
duration_ms
is_output_truncated
error_code
updated_at
```

约束建议：

- `(attempt_id, provider_tool_call_id)` 唯一；若供应商没有稳定 ID，阶段3生成并持久化确定性 ID。
- `result_artifact_id` 引用现有 Artifact；`result_uri` 暂时保留兼容读取，确认无调用方后再迁移，不能直接删除。
- `input_json` 与输出摘要写入前进行递归脱敏和大小限制；大型结果只保存 Artifact。
- 风险和状态改为应用枚举并由数据库约束；旧字符串数据迁移必须有映射和未知值停止条件。

## 项目目录规划

可复用工具合同和纯执行逻辑放入独立包，不继续堆入 FastAPI Router：

```text
packages/tools/
├── pyproject.toml
├── src/nexuspilot_tools/
│   ├── contracts.py
│   ├── registry.py
│   ├── permission_policy.py
│   ├── workspace_policy.py
│   ├── execution_service.py
│   ├── execution_backends.py
│   └── tools/
│       ├── file_tools.py
│       ├── text_search_tool.py
│       ├── command_tool.py
│       └── git_tools.py
└── tests/

apps/api/src/nexuspilot_api/features/tool_runtime/
├── dependencies.py
├── tool_call_repository.py
└── tool_audit_service.py
```

- `packages/tools` 不依赖 FastAPI、SQLAlchemy、MySQL 或具体模型 Provider。
- API feature 只负责数据库关系、事务、审计持久化和依赖装配，不重新实现路径或权限规则。
- 暂不为每个工具创建独立 Service/Router；同类工具放在职责明确的文件中，避免产生大量只有一个薄函数的文件。
- 阶段3只依赖 `ToolExecutionService`，不直接导入具体工具实现。

## HTTP 接口边界

- 阶段7不增加普通用户 `POST /tools/execute`，尤其不公开 `run_command`。
- 现有 `GET /api/v1/internal/tool-calls` 与详情继续作为审计读取入口，并按新增状态和错误字段扩展脱敏响应。
- 可以增加只读 `GET /api/v1/internal/tools`，用于开发和运维查看当前 Registry、版本、能力和启用状态；它不是模型授权来源。
- 工具实际执行通过内部 Python Service 调用。若未来 Worker 跨进程部署需要 RPC，再根据真实部署边界单独规划认证、超时和幂等，不在阶段7预建空接口。

## 初始资源上限建议

以下是编码时的测试基线，不是不可调整的产品承诺；全部进入带单位的配置并设置硬上限：

| 资源 | 建议初值 | 硬边界目的 |
|---|---:|---|
| 单次目录返回 | 500 项 | 防止超大目录耗尽上下文 |
| 目录递归深度 | 8 层 | 防止无界遍历 |
| 单次文件读取 | 1 MiB | 防止读取大型或生成文件 |
| 单次写入文本 | 1 MiB | 防止模型写入异常大文件 |
| 搜索匹配 | 500 条 | 保持证据可消费 |
| 搜索预览（后续目标） | 256 KiB | 尚未启用的搜索工具建议值，不适用于命令执行器 |
| 当前命令输出 | stdout、stderr 各 32 KiB | 与本地执行器一致，分别返回截断标记 |
| 搜索超时 | 30 秒 | 限制代码库扫描时间 |
| 当前命令默认超时 | 30 秒 | 与本地执行器一致 |
| 当前命令最大超时 | 60 秒 | 受信调用方也不能突破此上限；扩大限制须另行验证 |
| 每 Run 并发只读工具 | 4 | 避免文件句柄和 CPU 突发 |
| 每 Workspace 并发写工具 | 1 | 防止文件竞争和补丁交错 |

超过预览但未超过 Artifact 上限时可以保存完整结果 Artifact；超过执行后端硬输出上限时终止或丢弃后续输出并返回明确截断事实，不能静默返回看似完整的内容。

## 测试设计

权限、安全、状态、幂等和公共合同必须测试先行。

### 合同和 Registry

- 重复名称/版本、未知工具、未知版本、额外字段、非法参数、过大输入和输出 Schema 不匹配。
- Provider `ToolDefinition` 与 Pydantic 输入模型保持一致，不存在第二份漂移 Schema。
- 未授权工具不会出现在提供给模型的工具列表中。

### 路径和文件

- 正常相对路径、`..` 越界、绝对路径、符号链接到外部、父目录符号链接替换、隐藏凭据目录、NUL 二进制和超大文件。
- 写入成功、目标已变化、临时文件失败、原子替换失败、磁盘满和取消。
- 两个并发写请求不能交错；读写竞争返回稳定冲突或串行结果。

### 搜索和 Git

- 搜索正常、零匹配、非法表达式、结果上限、超长行、超时、`rg` 缺失和含连字符查询。
- 明确传入 `--no-config`，用户级 ripgrep 配置不能扩大搜索范围。
- Git status Porcelain v2 解析文件名边界；Git diff 禁止外部驱动、二进制大输出和仓库外路径。

### 命令和隔离

- 允许 argv、未允许 executable、Shell 元字符作为普通参数、工作目录越界、环境变量过滤、网络拒绝和容器无权读取宿主目录。
- stdout/stderr 同时大量输出不会死锁；超时终止整个进程组；取消、非零退出、信号退出和容器清理均留下事实。
- Docker CPU、内存和进程限制通过真实基础设施测试确认；只检查启动参数不算隔离验证。

### 审计和恢复

- 权限事实提交失败时工具不执行；重复 provider Tool Call 不重复执行。
- 完成后数据库写入失败：只读工具可重建，写/执行工具进入 `outcome_unknown`。
- Artifact 上传成功但数据库绑定失败会留下可识别孤儿对象，并有受控清理或补偿测试。
- 输入、输出、日志、错误和审计查询均不泄露 API Key、Provider 凭据、Cookie、绝对宿主路径和环境值。

## 实施步骤

以文首统一工作项为交付顺序：先连续使用基础工具，再发现、代码组合、生成/复用工具。固定 PDF/Office 的本地验证已有记录，服务器验收暂停，不再作为当前工具开发前置。下表仅为执行组件的编码检查清单，需与同一工作项中的模型循环和 Web 验收一起完成，不能独立替代业务交付。

| 步骤 | 修改对象 | 预期结果 | 验证方式 |
|---|---|---|---|
| 1 | 合同、状态、Registry 和权限测试 | 固定工具语义、授权输入和稳定错误 | 参数化单元测试、模型合同兼容测试 |
| 2 | `packages/tools` 最小骨架 | 可注册和执行纯测试工具，不依赖 FastAPI/数据库 | 包测试、架构依赖测试、Ruff |
| 3 | Workspace/path policy | 所有工具共享唯一规范路径边界 | 临时目录、符号链接和竞争测试 |
| 4 | 只读文件和搜索工具；Git 后置 | 返回有界、结构化、可复核证据 | 文件集成、ripgrep 真实进程测试；启用 Git 时另验收 |
| 5 | Tool Call 迁移和 API 持久化适配 | 权限前事实、终态、幂等和 Artifact 可查询 | MySQL 迁移、事务和内部审计测试 |
| 6 | 写文件和补丁 | 只修改隔离可写 Workspace，失败不留下部分补丁 | 原子写、并发、补丁预检和 Git diff 测试 |
| 7 | 隔离执行后端与 `run_command` | 结构化 argv 在无网络、受限资源环境中执行 | Docker 基础设施、安全逃逸和资源测试 |
| 8 | Agent 循环、消息续接与 Web 装配 | 模型连续调用、失败后修正、最终结果有依据；同步限制公开 | Provider 协议、ASGI/Service、浏览器与进程清理测试 |
| 9 | 文档与阶段验收 | 限制、未支持能力和运行方式与代码一致 | 完整快速测试、MySQL、MinIO、Docker 验证 |

## 失败与恢复设计

- 读取工具失败不写业务结果；保留已提交的失败 Tool Call 事实。
- 写入工具采用单 Workspace 互斥和原子文件替换；多文件补丁在预检全部目标后执行，执行中异常必须报告已修改文件，不能声称全部回滚。
- 命令调用不自动重试。只有错误发生在进程启动前且确定没有执行时，调用方才可使用同一逻辑 Tool Call 重新尝试。
- 初期明确的同步验证模式中，请求断开会取消在途工具，不能宣称后台继续；若无法确认副作用则记录 `outcome_unknown`。后台工作项完成后由 Worker 持有执行权，观察连接断开不取消，仅显式取消请求可停止。
- 后台恢复实施前，API 重启不会自动续跑 Tool Call；遗留记录需结合实际执行者状态核对，不把所有运行中记录直接改为失败。接入 Worker 后按租约与执行尝试确认，避免 API 重启误伤其他执行者。

## 风险与停止条件

- 没有隔离执行后端时，可以完成只读与受控文件工具，但不能启用 `run_command`，阶段7不能标记“已完成”。
- 无法可靠约束 Workspace root 或符号链接时，停止文件写入和命令执行，只保留安全的合同/Registry 工作。
- 需要网络或外部副作用时，停止并单独确定域名、凭据、幂等和用户批准；阶段7默认拒绝。
- 要求从普通用户 HTTP 请求直接执行命令时，停止并先完成阶段5身份、授权、限流以及部署隔离评审。
- Docker 只能以 privileged、host network、host PID 或挂载 Docker Socket 到执行容器的方式运行时，拒绝启用命令工具。

## 完成标准

- 工具注册、输入/输出 Schema、权限和错误合同稳定，未知工具或非法输入不会进入执行器。
- 本次启用的文件/搜索/写入/补丁/命令工具分别通过安全和失败测试；Git 属于后续暂停项，不是首批交付条件。
- 读取、写入和执行都不能越过绑定 Workspace；原始仓库写入、网络和外部副作用默认拒绝。
- 写入和命令执行只在通过真实验证的隔离环境运行；超时、资源和输出均有硬上限。
- 每次允许、拒绝、失败、超时、取消和未知结果都形成可查询、脱敏的 `llm_tool_calls` 事实。
- 重复 Tool Call 不重复产生副作用；无法确认结果时不会自动重试或伪造失败/成功。
- 执行服务可脱离 Agent 独立测试，但主计划验收必须包含模型持续调用、发现、代码组合和生成工具，不能只验收 Registry/Service 即宣布完整能力完成。
- 按文首工作项分别记录完成；长期复用、后台任务和外部工具未验收时继续列为未开始或进行中。Git 暂停不阻塞已独立验收的只读/计算工具，但不得据此宣称 Git 可用。

## 官方依据

- [Python asyncio subprocess](https://docs.python.org/3/library/asyncio-subprocess.html)：确认参数化异步进程接口、超时需要由 `asyncio.wait_for()` 控制，以及管道输出必须持续读取以避免死锁。
- [Python subprocess security considerations](https://docs.python.org/3/library/subprocess.html#security-considerations)：确认 Shell 调用的转义责任；本阶段因此默认使用参数数组和 `shell=False`。
- [Docker Engine security](https://docs.docker.com/engine/security/)：确认 daemon 权限边界、非特权用户、Linux capabilities 和容器隔离风险。
- [Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints/)：确认容器默认没有 CPU/内存限制，阶段7必须显式设置资源上限。
- [Docker user namespace isolation](https://docs.docker.com/engine/security/userns-remap/)：确认非特权用户和 user namespace 的隔离作用及 daemon 仍可能具有高权限的边界。
- [ripgrep User Guide](https://github.com/BurntSushi/ripgrep/blob/master/GUIDE.md)：确认默认忽略、符号链接和 `--no-config` 等搜索行为。
- [Git status Porcelain v2](https://git-scm.com/docs/git-status.html#_porcelain_format_version_2)：确认供程序解析的稳定状态格式。
- [Git diff](https://git-scm.com/docs/git-diff)：确认差异命令能力；阶段7只开放固定参数子集并禁用外部 diff 驱动。
