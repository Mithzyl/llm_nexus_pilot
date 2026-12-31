# 阶段10：RabbitMQ 任务执行需求讨论与功能规划

## 接入身份与能力恢复

**P0 / 默认目标固定**：新工作流及后台快速回复在提交时解析 `default`，分别将实际角色绑定和
实际请求保存在现有工作流记录及快速回复请求对象中。重试比较原逻辑请求，恢复只读首次固定的目标，
不按当前应用名单重新挑选。Worker 和流式后台会话先从工作流、Run 与应用映射的结构化记录取回用户和映射编号，
核对归属后再读取正文。调用前继续检查原授权和当前授权；上游无进展要形成失败或
超时记录，不能只靠浏览器断开连接。启用[自动路由](phase-2-llm-core-capabilities.md#自动路由与故障转移)时，
Worker 读取首次绑定或已提交的唯一改选，复核权限、容量及剩余期限，不因优先级变化重新挑选。
原提交编号不变，备用目标按被拒绝的调用编号区分上下文。不得续写其他模型的半篇回答，不接入 RabbitMQ。

**2026-12-23，P0 后端已实现，本轮仅验证进程内恢复路径。** 在现有执行记录与 Worker 检查点中复用请求、Run、Attempt、工具和
回调关联，不增加队列。标准同步请求不必对外创建可恢复工作流。会排队、跨进程或续接的请求须遵守：

1. 固定[入口与归属](phase-5-platform-identity-credentials.md#存储计量与兼容迁移)、可选映射、
   主 Agent 原生工具开关、[选中工具的版本与执行来源](phase-7-tool-runtime-plan.md#请求如何选择能力)、
   适用的回调绑定和剩余预算。不得保存接入 Key 或 App 二级 Key 原文。无映射不等于工作台。
2. Worker 恢复时校验当前主体、应用/映射启停、授权及资源版本。新授权不能扩大旧运行；
   不再允许的工具结果不得恢复为模型输入，未获准的下一次执行停止并留下明确原因。
   已接收的任务不会因单把 Key 轮换就自动改换主人或被标记为取消；撤销凭据拒绝新请求，
   需停止在途任务时仍须显式取消或依据独立的应用/资源禁用规则阻止后续执行。
3. 原生工具为零的正文协议照常恢复。已保存回调结果不再发出；已发送但写入结果不明时停止自动重发。
   刷新和事件回放不新增模型调用。取消不等于退费或撤销 App 写入；迟到用量仍按原调用主体、
   非秘密凭据 ID 和实际尝试编号归集，不把相同尝试的多次通知记成多笔，也不修改取消终态。

本轮合成用例覆盖：标准请求无映射或缺少归属行时拒绝恢复到工作台；工具撤权后拒绝恢复其已保存结果；
零原生工具的正文回调接续、重复提交不重复执行；断开流后部分与完整用量迟到时不重复计入预占。
该批未覆盖新增凭据迁移后的所有 Worker 故障。标准 API 进程退出及 MySQL 收尾竞争另有
[本地记录](../../output/security/platform-operations-20261229.json)，不等同于 Worker 故障接管。

## P0：分级记忆恢复边界（2026-12-23）

沿用现有 Worker、工具调用记录和检查点。恢复不扩大创建时的工具授权；调用前复查当前授权和
记忆可见性，不将已撤回的正文从历史直接带回。生成与保存分开记账，读取回执不产生模型调用或
二次写入，取消不伪装为已撤销的写入。本批不启动跨会话后台归并或 RabbitMQ。

## 调用平台正文处理的恢复扩展（2026-11-05，进行中）

已接入处理记录和检查点关联ID；2026-11-05六处真实进程退出/恢复、双Worker竞争及首调配置变化
专项8项通过（真实隔离MySQL/MinIO、固定模型/本地平台）。计数及限制见
[App四项验收](personal-assistant-app-integration.md#四项定向验收2026-11-05)，不承诺任意故障均可恢复。
不新增Broker或独立Agent。主定义与故障状态表维护在
[阶段7](phase-7-tool-runtime-plan.md#调用平台处理主agent正文2026-11-05)。
沿用原Run/Workflow的独立Worker所有权、租约、预算和取消；新增平台处理的稳定execution_id、
持久状态与消息追加关联，不能仅增加一个内存await或检查点字段便声称可恢复业务写入。
旧检查点缺少扩展字段时按普通模式读取；新模式固定配置及说明版本，不恢复成默认自然语言模式。

必须覆盖准备后发送前、dispatching但无结果、结果提交后检查点前、消息追加后四个故障位置。
发送前先持久化dispatching；恢复该状态无确定结果时保守unknown，即使可能未实际发送也不重发。
已保存结果只补入原消息一次，已完成模型响应与平台处理不重复；双Worker只能有一个拥有发送权。
平台同时按execution_id去重，两端都不能单独承诺跨系统恰好一次。
取消不等于平台回滚；迟到结果可保存执行事实，但不得覆盖CANCELLED或触发后续模型。
未知/部分执行状态停止自动执行，API错误、结果或事件中必须表达具体原因，不能伪装成功空数据。
事件重连与结果读取不执行任何业务。新增状态事件采用兼容扩展，保留当前终态与客户端读取承诺；
若现有表无法准确记录平台处理，实施最小迁移并验证历史读取，不强塞入静态只读工具定义。
验收使用本地合成写服务、固定模型、真实隔离MySQL/MinIO和必要浏览器，不调用付费模型。

**文档日期：** 2026 年 12 月 29 日
**文档状态：** 稳定提交、独立 Worker、租约、部分检查点恢复及标准请求收尾已有本地验收；新增环境与故障位置分别验证。RabbitMQ 暂不接入。
**总体规划：** [开发总计划](../architecture/platform-roadmap.md)

> 历史编号：2026 年 8 月 19 日本能力由原阶段3调整为阶段10。2026 年 9 月 2 日因 Workflow 需要脱离浏览器连接继续执行而恢复规划；阶段编号不是其他能力的开发前置顺序。本次仅在隔离验收库应用 0057，不启动 Broker，不升级日常库、不部署服务器。

## 与统一开发计划的关系

### 浏览器断开与执行中断的区别

后台 Worker 持有执行权，页面仅观察已受理的 Run。页面断开不释放执行权，不重新领取任务。
重新进入按保存顺序补读进度，终态优先；停止走原取消接口，迟到片段不能恢复为运行中。
真正的 Worker 中断仍按下节检查执行权和检查点，不能把部分正文当成可重试或已完成的依据。
本项已通过[本地独立 Worker 和浏览器验收](../../output/security/stream-recovery-20261226.json)，不依赖 RabbitMQ。
快速回复排队时停止会同时关闭未领取的执行记录。进程内工作台流式快速回复也由独立于 HTTP
响应的任务持有租约；仅明确标识为 `inline-quick-` 且已过期的运行中执行由 API 收尾，
不替代独立 Worker 接管。需要持久等待用户输入的工具仍仅在独立 Worker 配置下提供。

### 中断的模型调用与并发名额

**通用一次性生成（运行 P0-1）：** 复用 `standard_executions`、独立续租、派发许可及 API 定期收尾。
0058 增加 `entry_point`，现有记录及标准请求为 `standard`，显式单次 Responses 为 `standalone`。
领取只限无主的新 Run，和执行权一起提交；同一 Run 不能再切换到通用多轮、Task 或 Agent 开始执行。
过期后只处理标明入口、归属匹配的当前调用；未许可派发记取消，可能已派发保留未知，已有终态不改。
既不复用调用方的业务名称识别归属，也不把历史 PENDING 放进补偿队列。正常断开、显式取消和进程失联
均不自动重放。独立 Worker 不领取这两类 HTTP 执行。

**标准 API 扩展（2026-12-29）：** 仅收尾有明确执行归属、数据库时间已过期且加锁复核通过的标准请求；
首个派发前、上游在途、调用已落库但 Run 未结束分别判断。不能通过重选模型、重试或调用工具恢复；
保留已知终态、已取消状态及未知费用。Worker 心跳仅用于[诊断](phase-6-platform-operations.md)，不替代任务租约。

- 独立 Worker 接管过期的 Agent 或快速回复时，锁定执行记录，在更换执行者的同一事务内，
  仅收尾匹配 Run 和本次工作流编号、快速回复提交键或工具轮次键的 `STARTED` 调用。
  旧执行者的提交必须通过租约与版本检查，独立数据库会话中的并行子任务同样受限。
- 执行者失联不证明上游没有执行。调用改为 `OUTCOME_UNKNOWN`，保留已收用量、原对象引用和未确认的
  Token 预留；释放的是本地并发名额。快速回复在重新判断工具可用性之前先核对原执行的未决调用，
  不通过更换请求键重发。已完成的模型和工具结果仍走原检查点恢复。
- 新内联 Agent 复用现有执行者、版本、到期时间字段，默认租约 60 秒，每 10 秒续租。
  API 每 30 秒分批核对有失效租约且仍存在未结调用的内联工作流及已失败、取消或结果未知的执行。
  加锁复核后，内联运行只收尾、不接管重跑；若已取消则保持取消。普通 Worker 运行中的任务仍由
  Worker 领取，页面刷新、事件查询与模型目录预览都不触发收尾或供应商调用。
- 无租约的老记录或无法证明执行归属的调用不自动处理。人工核对进程、执行方式、队列、最后事件、
  请求键与私有响应对象后，按具体编号加锁复核；不能只根据开始时间或客户端断开改状态。
  本机制不替代独立的供应商账单核对，也不删除历史记录或对象。

### 三端生态 Step 1（2026-10-29，进行中）

Quick Reply 必须以整轮而非单个 Model Attempt 保存执行身份；一轮可能有多次工具调用。
复用独立 Worker/租约/对象存储，按 owner + Run + responseKey 比较保存的请求（不新增哈希），
相同请求返回原执行，参数不同返回409；客户端断开不终止执行，显式停止传播到实际调用。
最终回复由服务端持久保存，不依赖浏览器收到末帧才保存。执行者失联后的未知上游调用不能
自动再次发送。恢复不能仅将 Run 从 running 改回 pending。

approval/input 需持久交互记录：interaction_id、run_id、执行引用、kind、status、version、
request_uri、response_uri、reply_key、created_at、resolved_at、expires_at。对象正文复用 MinIO；
等待项不占执行租约。答复与恢复入队在事务中关联，旧版本/已取消/已过期拒绝，重放不再次执行。
现有枚举值存在不代表上述交互已实现；实际生产触发点和两种模式恢复验收必须一并完成。
RabbitMQ仍不接入。Step 1 验收报告记录实际命令、固定响应、执行次数和未完成项，不冒充付费联调。

本轮进度：规划及前端提交结构已提交 `c700f95`（未推送）。新增0032迁移定义、
quick_response_executions/events、整轮请求保存/比较和Worker消费函数；正文及事件使用对象引用，
不新增哈希。定向SQLite/内存对象存储固定响应测试验证身份复用、参数冲突、owner拒绝、
一次消费、服务端消息保存及取消后的迟到结果拒绝。后续已接入worker配置下的HTTP受理/事件观察、
正常Worker轮询和前端quick恢复。0032已在隔离MySQL库执行，真实MinIO/浏览器验证普通回复及
发送后立即刷新，均一条最终消息；停止按钮从仅断开SSE修正为显式取消Run，排队取消复验通过。
记录见[快速回复浏览器记录](../../output/security/quick-worker-browser-20261029.json)。
当前只在worker后端、带稳定键的流式会话请求启用；旧inline和显式任务请求保留原行为。
正常开发库未升级/重启；不可把限定样例算作完整Step 1验收。
后续新增0033租约迁移定义：running租约过期可由新执行者接管，旧执行者的提交在数据库检查中
被拒绝；独立续租覆盖模型等待。恢复按已保存的逐轮规范化模型结果和工具记录重建历史，并复核
工具/文件/记忆权限。请求键使用执行ID和轮序号，不新增哈希。未知模型或工具结果保持
outcome_unknown，不自动再次调用。
必要故障用例已覆盖工具提交后中断、最终模型提交后/回复提交前中断：恢复后仍3次模型调用、
2次工具调用、1条回复；未知模型结果不重发，旧租约提交被拒绝。连同旧快速回复相关回归35项通过。
后续真实隔离MySQL/MinIO/Chrome故障验收：Session实际创建后扣留响应并刷新、两个标签页恢复
同一请求、Worker在工具提交后真实退出86并由脚本重启，均通过；租约自然到期接管版本2，
最终1个Session、1个Run、2次预期模型调用、1条回复。在API确认STARTED后刷新再停止通过，
Run cancelled、Attempt OUTCOME_UNKNOWN、无回复；不声称远端供应商确认取消。
验证发现刷新后缺少停止按钮，已按当前Run而非仅本地连接提供停止入口。具体ID及首次无效
停止探测见同一浏览器记录。0033未在正常开发库应用；固定模型验证不计作付费模型验收。
新增0034和user_interactions：问题及回复用现有私有密钥加密后存MinIO，MySQL只保存所属Run、
工具调用、版本、状态和对象引用。GET runs/{run_id}/interactions恢复问题，POST其/{id}/reply
提交明确回复；相同版本/回答键重放，变更回答冲突。取消使待确认记录失效；24小时超期返回
expired且不批准，再由原执行处理；没有自动删除。人工批准不扩大工具、文件和敏感记忆权限。
Worker等待时释放消费流程，用户回复重置租约并增加版本，避免旧执行者继续写入。
quick与Agent原循环暂停恢复、权限、重放、取消、超期的针对性测试8项通过。
隔离MySQL/MinIO/浏览器验证quick输入、Agent批准（不审核）刷新继续、等待时停止通过；
“始终审核”的固定模型未提供Reviewer JSON，执行失败node_output_invalid，该记录不计通过。
后续固定Reviewer按实际review_units返回决定，“始终审核”批准恢复组合浏览器通过，实际3次
模型调用。新键提交的Session占用检查在旧实现复现失败后修复，同键恢复仍允许；两个真实浏览器
标签并发新键返回201/409，无额外Run。0034仅在隔离库执行，Step 1限定验收完成。
后续记忆/指令和统一登录尚未实现，进入Step 2身份约束及记忆实现。

### 当前实施记录（2026-10-24）

当前优先顺序由路线图维护：2026-10-26将MCP最小接入、动态任务工具、Assistant用户记忆设计
提高到最高优先级，本项
验收持续推进；不要求其他能力编码等待RabbitMQ。长时间无人值守任务仍须完成适用恢复验收。
不提交、不推送、不部署、不自动删除、不增加付费模型调用，保留文件保留/预览实现。

修改前：`llm_conversation_turns`已按Session和幂等键保存Run/Message映射，但前端只在当前
函数内重用随机键；刷新丢失Session、Turn、Workflow三个创建步骤的提交身份。本批将Agent
原输入、附件ID、角色模型/审核设置和三个稳定键在创建请求前保存到按用户区分的localStorage。
存储失败不发送创建请求；刷新使用原键和原配置确认原提交，终态确认才清除记录。快速回复
不在本批跨刷新提交恢复范围。浏览器记录包含原问题正文，不包含服务端凭据。每个提交使用
独立存储键，避免不同会话同时修改列表造成覆盖；兼容读取之前的列表记录。交错写入单元测试
已复现并修复该问题，多标签页真实浏览器联合恢复仍需补验。
现有`task_execution_checkpoint.v1`明确`automatic_resume_supported=false`，只是观察记录，
不得将其直接宣称为Worker可恢复检查点。

已增加只读`GET /api/v1/sessions/{session_id}/turns/{submission_key}`，复用原映射，查询不写入
Run/Message、不发模型请求。注册在现有用户资源权限表，前端代理继续检查Session归属；
客户端新增只读调用函数，不将404或网络错误转换成新提交。此接口需要已有Session ID，
页面自动恢复使用同键POST确认原Session/Turn；只读发现接口保留供已有Session ID的调用方使用。
SessionCreate新增可选idempotency_key，服务端按用户锁定并核对请求内容，原响应丢失后重试
返回原Session；同键不同内容拒绝409。已有无键创建方式保持兼容。

新增迁移0027保存Session创建键/请求摘要，0028保存Workflow执行方式、所有者、领取版本和
租约到期时间。现有记录默认inline，不领取历史API进程任务；项目工作区真实验证期间本地库
已完成0026→0029升级，含0027/0028，历史81条Workflow仍inline，未启用独立Worker或RabbitMQ。
worker模式原子保存Workflow、初始Event和agent_workflow.ready Outbox；独立命令
`PYTHONPATH=src .venv/bin/python -m nexuspilot_api.commands.workflow_worker`轮询Outbox，
复用现有执行器。默认仍inline，未启动该Worker，不能直接在已有付费Provider配置下试运行。
领取和续租使用数据库时间及行锁；每次执行提交检查所有者/版本/租约，陈旧提交被拒绝。
MinIO上传后丢失租约可能留下未引用对象，不代表有自动清理，本批不删除对象。

恢复范围：未开始节点的已受理任务可领取；最终答案节点已提交且完成节点尚未开始时可复用
原答案收尾，不调用模型。新增主Agent/Reviewer工具循环恢复见下节；其他没有对应恢复路径
的执行位置明确停止，结果未知不自动重发。`task_execution_checkpoint.v1`仍是观察记录，
不改变其含义，也不直接将旧快照当作可恢复状态。

此前批次证据（本批新增真实联合验收见下一节）：真实MySQL隔离临时库运行
`pytest -q tests/test_workflow_worker_ownership.py tests/test_conversation_turn_idempotency.py --tb=short`
最新17项通过（56.73秒，含最终节点恢复、工具未知结果），模型和对象存储均为测试替身。
随后增加审核修正轮次和消费者停止检查，使用同一MySQL配置执行
`pytest -q tests/test_workflow_worker_ownership.py -k 'recovers_saved or consumer_survives or claim_race' --tb=short`，
4项通过（11.95秒），其余5项按本次筛选未执行，不计入新增通过数。
浏览器`npx playwright test e2e/web-shell.spec.ts --grep 'queued Agent acknowledgement|recovers lost'`
桌面/手机共6项通过（最新15.5秒）：创建响应丢失重用原键、Worker有限受理回放转为结果轮询。
这是实际浏览器加模拟HTTP，不是真实Worker/MinIO两端联合验收。最终节点恢复另有故障注入
测试，模拟提交后进程退出，再由新领取版本收尾；当时真实进程重启尚未验证。单个任务取消不退出
消费者，显式取消消费者仍向下传递停止；该区分有独立回归测试。SQLite完整相关组合测试
`pytest -q tests/test_workflow_worker_ownership.py tests/test_conversation_turn_idempotency.py tests/test_session_creation_migration.py tests/test_workflow_execution_tasks.py tests/test_general_agent.py tests/test_task_execution_checkpoint.py --tb=short`
63项通过、2项仅真实MySQL执行的检查跳过（最新17.43秒）。包含审核修正后从第二轮最终节点
恢复，完成节点保留原轮次，不重置为第一轮。前端`npm test`177项通过，TypeScript及相关
ESLint通过；`pending-submissions.test.ts`最终3项复验通过。Python产物/保留回归23项通过、
2项Docker/MinIO显式启用测试跳过；Unix socket停止测试普通沙箱绑定失败，经允许本地socket
的执行环境复验通过。本批未运行真实Python容器及MinIO验证。
上述早期批次的迁移0027/0028仅执行隔离SQLite升级/回退检查，当时没有真实MySQL升级证据。
后续项目工作区验收已记录本地MySQL由0026升级至0029，包含0027/0028，见
[实际迁移记录](../../output/security/project-workspace-real-20261024.json)。因此本地开发库升级
不再列为未执行；这不代表其他数据库、目标部署或回退路径已经验收，也不替代扩展进程故障测试。
本次文档核对未重新连接数据库，记录中的版本不是本轮实时查询结果。

下一动作：优先补节点切换、Reviewer格式修正及委派恢复的真实进程验证；其他目标环境的迁移
适用性/回退要求在实际迁移前另行验收，不重复要求已记录的本地升级。多标签页真实浏览器联合故障矩阵
仍待补。节点切换、Reviewer格式修正及委派恢复进度见下文。RabbitMQ/Publisher暂不接入，
不新增付费模型调用。
在独立Worker和浏览器适用故障验收完成前，不开放长时间无人值守任务；不阻塞项目和工具
的本地开发及各自限定范围验收。

### 工具循环中途恢复与真实本地联合验证（2026-10-24）

本批不改变默认inline配置、不重启业务API、不应用业务库迁移，不提交/推送/部署。
新增`agent_loop_resume.v1`，复用`llm_memory_snapshot_objects`登记，不增加表；正文保存于
MinIO，单个JSON内容上限8MiB。检查点在模型派发前、模型返回后、工具消息完整追加后发布，
保存连续消息、调用轮次、当前响应/工具批次位置、已完成工具ID、已加载工具版本、无进展检测、
原到期时间、来源编号、候选版本、主Agent历史、Reviewer批次和已收集决定。私有续接只保存
原Attempt引用，恢复时经原Run/Task/Provider/Model作用域读取既有加密对象，不复制明文私有状态。

- 模型完成与检查点之间：Worker请求的原响应对象增加规范化`nexus_completed_response`，
  与Attempt完成状态一同持久化。恢复使用原请求键读取已完成响应，不再调用Provider。
- 工具提交与检查点之间：按原Attempt及Provider工具调用ID读取既有结果，并重新检查读取权限。
  已完成工具不再执行，消息配对及进度从恢复位置继续；requested/running/未知结果不自动重跑。
- 主Agent、Reviewer补读、返回主Agent修订及后续审核批次保留原Task/Node/来源编号；剩余时间
  根据原绝对到期时间还原，不因换Worker延长。原节点的审核策略保持不变。
- 取消、领取版本和租约仍由原执行状态服务检查，取消不被检查点覆盖。

联合命令（需显式设置测试环境变量，凭据只通过进程环境传入，不写文档）：
`pytest -q tests/test_worker_process_integration.py --tb=short -s`。
使用loopback测试MySQL的UUID临时数据库、MinIO的authorization-audit测试桶、临时API/BFF/Web
与实际Chromium。Worker是独立OS进程，注册的Provider仅返回固定测试结果，无供应商HTTP实现。
模型不是DeepSeek/OpenCode/Strata真实调用，不能算供应商联调。

2026-10-24实际结果：1项组合测试通过（15.20秒，含两个场景）。工具结果提交后测试Worker
以退出码86退出；确认进程已退出后仅将该测试Workflow租约置为已过期，新进程恢复。最终2次
模型调用、1次工具调用，正文存在，页面刷新前后均可见。第二场景在固定模型等待期间由页面
“运行过程→取消工作流”发出取消，最终cancelled、1次模型调用、0次工具调用、无最终正文。
这不是等候自然租约超时的验收；领取竞争另有MySQL测试。测试结束停止测试进程；UUID测试库
按原fixture清理，MinIO测试对象保留，没有启用产物或工作目录自动删除。

记录：[结构化联合结果](../../output/security/worker-checkpoint-joint-20261024.json)；
[恢复截图](../../output/playwright/worker-joint-resume.png)、
[取消截图](../../output/playwright/worker-joint-cancel.png)。记录只含运行ID、状态、计数及验证标记，
无真实用户正文或凭据。

本批确定性回归命令：
`pytest -q tests/test_tool_loop_recovery.py tests/test_workflow_worker_ownership.py tests/test_task_execution_checkpoint.py tests/test_general_agent.py tests/test_review_submission.py tests/test_general_delegation.py tests/test_agent_file_tools.py tests/test_response_file_tools.py tests/test_application_tool_loop.py tests/test_tool_context.py tests/test_workflow_execution_tasks.py tests/test_conversation_turn_idempotency.py tests/test_session_creation_migration.py --tb=short`。
首次157项通过、6项跳过、22项因沙箱禁止本地HTTP端口绑定而setup报错（54.67秒）；
在允许本地端口绑定的执行环境重跑`pytest -q tests/test_application_tool_loop.py --tb=short`，
22项通过（16.18秒）。6项跳过分别为不适用的审核策略组合4项、只在真实MySQL执行的
竞争检查2项（此前MySQL批次已有证据，本批未重复这些竞争检查）。没有将setup错误算作通过。
新增恢复测试还覆盖加密续接引用、原文S1/S2及补读、返回修订、第二批原生审核提交；既有
App远程工具与旧工作流/文件调用回归保留。相关Ruff、浏览器脚本语法和git diff --check通过。

### 节点切换、审核格式修正与委派恢复（2026-10-24）

当前实现复用同一轮已有Task/Node，覆盖主节点、审核节点、最终答案和完成节点之间的提交窗口。
已提交的Reviewer格式修正响应按原请求身份读取，不再次预留模型调用额度；同一节点和审核批次
只保存一份修正开始/完成事件。修订事件与完成节点计数也不因恢复重复。

委派子任务身份由平台保存的工具调用ID确定；沿用原Agent Run、Turn和Handoff。父循环和
子循环分开保存检查点；恢复时补齐父结果，不重新调用已完成的子任务模型或工具。
只有内部delegate_task允许根据这些记录恢复。其他仍在调用中且结果未知的工具不自动重试；
子任务模型响应未确认时同样进入outcome_unknown，不将重复调用当作恢复。
显式取消阻止接管，也会中断正在等待模型的子任务。

故障测试维护在`tests/test_workflow_boundary_recovery.py`及`tests/test_delegation_recovery.py`。
它们使用固定Provider、测试数据库和对象存储，以异常模拟执行者丢失后重新领取；不是付费
模型测试，也不是本次新增场景的真实操作系统进程/浏览器验收。此前真实MySQL/MinIO及浏览器
的限定联合结果仍按上节独立记录，不扩大解释为本批所有新增位置均已真实验证。

本次先复现节点切换重复记录、委派恢复失败和Reviewer修正事件重复，再修正实现。
最终执行命令（`apps/api`目录）：
`.venv/bin/pytest -q tests/test_workflow_boundary_recovery.py tests/test_delegation_recovery.py tests/test_tool_loop_recovery.py tests/test_workflow_worker_ownership.py tests/test_task_execution_checkpoint.py tests/test_general_agent.py tests/test_review_submission.py tests/test_general_delegation.py tests/test_agent_file_tools.py tests/test_response_file_tools.py tests/test_application_tool_loop.py tests/test_tool_context.py tests/test_workflow_execution_tasks.py tests/test_conversation_turn_idempotency.py tests/test_session_creation_migration.py --tb=short`。
结果：209项通过、6项跳过，81.34秒。跳过4项不适用审核组合、2项未启用的真实MySQL检查。
模拟App HTTP测试在允许绑定本地回环端口的环境执行；没有真实供应商请求。
新增30个故障场景包含节点切换8项、Reviewer修正恢复/取消2项、委派提交窗口18项、
子任务在途取消/未知结果2项。检查原模型调用数、Task/Turn/Handoff数量、终态和修正事件不重复。
相关Python文件Ruff和`git diff --check`通过。当前业务库迁移、配置启用与真实新增场景验收
未执行；未提交、推送、部署，也未启用自动删除。

仍不承诺任意位置恢复：未知外部调用、检查点缺失/损坏、旧model_only工作流中途恢复，以及
未专项验证的落盘窗口仍保留失败/未知结果，不重放副作用；阶段10仍为进行中。

### 后台执行与提交恢复联合交付要求（2026-10-24）

本项与阶段4的浏览器提交身份恢复作为一个交付结果验收，状态为进行中；当前实现及限定证据
见上文。开放长时间自主任务前，下列两部分必须同时通过：

- 服务端：独立Worker、持久执行所有权、检查点、重启恢复及有效取消；旧执行者不能继续推进。
- 浏览器：发出创建请求前保存稳定提交标识，刷新后发现并恢复原Run/Workflow，不重新创建。

提交标识不是登录凭据，也不授予读取权限；服务端必须按当前用户和请求内容核对同一次提交。
创建已提交但响应尚未到达时，浏览器重启仍可按原提交身份查询或使用相同请求幂等确认。
接口细节在实施前核对已有提交接口和字段，不在此虚构已经存在的发现接口。查询失败或结果
未知时显示未确认并保留原身份，不自动换新标识再次创建。终态确认后才结束该次恢复记录；
再次提问必须明确视为新的用户提交。

联合验收必须覆盖：创建响应丢失后刷新、取得Run但未取得Workflow时刷新、运行中刷新、
浏览器断开期间Worker继续、API/Worker重启后恢复、重复投递与重复发现、取消与迟到结果竞争。
每项核对同一提交/Run/Workflow、已完成工具不重复执行、保存结果可读取及权限不扩大。
不能用“已有幂等键”替代跨刷新验收，也不能用“断开SSE仍执行”替代独立Worker重启恢复。

本文只定义共用后台执行和恢复。新运行机制见[阶段7通用循环](phase-7-tool-runtime-plan.md#通用-agent-工具循环目标设计)，角色及审核见[阶段3组合规则](phase-3-agent-workflow-plan.md#可组合节点职责与审核策略)。原两轮规则只用于已有版本，不是队列的通用执行限制。

### 新循环的执行所有权与检查点

状态：进行中，领取租约、循环检查点、节点切换、审核格式修正和委派恢复已编码；限定真实联合验证与扩展确定性测试分开记录，不能宣称任意位置均可恢复。本地库已在项目工作区验证期间升级至0029；未启用Worker，不启动Broker或部署。首版领取一个版本固定的Workflow执行记录，不另建同一任务的第二个执行者，不要求新循环经过所有旧节点。

- 除现有节点结果外，检查点需定位连续消息、已加载工具版本、调用意图与结果配对、工作笔记/产物引用、短来源映射、候选答案版本、审核策略/审核版本及未完成动作；完整正文在 MinIO，SQL 保存必要关联和状态。
- 恢复以最后已提交事实及固定执行版本为依据，不能只找“下一个旧节点”。已取得模型响应但尚未完成后端组装时，从原响应继续；工具结果已保存则续接模型，不重新执行；短来源编号恢复后保持稳定。
- 委派子任务仍受当前 Workflow 所有者控制，不因模型提出分工就独立写入队列；将来确需独立领取再定义父子取消、权限和归并规则。后台 Worker 与工作角色 Worker 不是同一个对象。
- 等待用户/批准需持久化原因、请求版本与恢复所需记录；恢复必须鉴权且幂等，不由浏览器重发原任务模拟恢复。新接口未实现前不可声称具备此能力。
- 审核内容版本变更时不能复用旧通过决定；取消、撤权、资源额度、未知副作用及陈旧执行者限制覆盖普通工具循环，不仅覆盖旧节点切换。

联合测试补充：无 Controller 的直接任务恢复、工具结果后恢复、任务笔记/来源映射恢复、审核等待与内容修正后恢复、同一 Run 重复领取不重复工具/计费。旧 1.0.0/1.1.0 节点恢复样例仍保留。所有执行类型的检查点可靠性必须各自验收，不能由单一旧工作流通过推断全部通用任务可恢复。

基础工具循环可以同步、有界执行。2026-10-17 阶段3新增进程持有的 POST SSE 执行任务，使观察连接断开不取消执行，规则和限定验收见阶段3“后端执行观察分离”；这不依赖 RabbitMQ，也不完成本阶段。承诺 API 重启续跑或长时间自主执行前，仍必须完成本文及工具联合验收。普通快速回复异步化、独立文件解析任务、上传补偿和临时对象清理为后续执行类型，不随首版自动启用；Memory 后台形成及通用孤儿对象扫描仍暂停。

## 当前事实与首版范围

- 独立 Worker 和内联执行均已实现，选择取决于部署配置。刷新只观察，任务归属与可靠恢复以文首和限定故障验收为准。
- 现有 Workflow、Node、Task、Attempt、Tool Call、Event、Message 保存业务事实；Task／Outbox 的预留字段不是可运行队列。
- 不用 FastAPI BackgroundTasks 或进程内任务集合代替可靠执行。
- 首版由后台执行进程领取**整个 Workflow**。Controller 创建的内部 Task 仅由该 Workflow 协调器分派，不写独立 `task.ready` 消息，也不由另一个通用 Task Worker 领取。
- 后续若增加独立 Task handler，须单独定义所属类型、状态、执行规格和验收，不改变首版内部 Task 的执行所有权，不把“依赖完成”直接等同于“自动入队”。
- 当前独立 Worker 使用数据库轮询，不接 RabbitMQ；模型侧工作 Agent 与后台进程是不同概念。

## 目标与执行决定

| 对象 | 首版规划 | 完成条件 |
|---|---|---|
| 执行单位 | 一个版本固定的 Agent Workflow | 消息定位 Workflow，内部节点复用现有协调器 |
| 创建 | 同一 MySQL 事务保存 Workflow、初始 Event、`agent_workflow.ready` Outbox | 任一写入失败整体回滚；提交成功后才能返回接受结果 |
| 执行所有者 | 带租约和递增领取版本的单个后台 Worker | 陈旧执行者不能继续提交状态或调度新模型调用 |
| 观察 | HTTP／SSE／GET Result 只创建或读取事实 | 断开、刷新、关闭证据面板不取消执行 |
| 取消 | 显式请求持久化取消事实，执行者在安全点停止后续步骤 | 不声称已经撤销外部 Provider 费用 |
| 重复投递 | 至少一次投递，按消息及 Workflow 状态去重 | 已确认步骤不重复执行，终态结果可重读 |
| 模型未知结果 | 保存 `outcome_unknown`，停止自动重发 | 不因租约过期推断 Provider 没有执行 |
| 凭据 | 读取部署配置引用，使用真实 Run owner 检查授权 | 消息／执行配置不存 secret；不依赖暂停中的用户 Provider 凭据 |

## Agent Workflow 独立执行合同

- 创建前校验真实用户、Run、消息锚点、角色绑定、版本和来源权限；幂等重复返回同一 Workflow，不新建第二个 Outbox 执行意图。
- Publisher 只传定位字段；Worker 从数据库读取执行配置、预算、取消事实和 Workflow → Run → User 关系。服务身份只允许领取任务，不授予对任意用户文件的访问。
- 领取时使用数据库条件更新；每次成功领取增加执行所有权版本。续租、检查点写入、节点推进及发起新外部调用前都检查当前所有者与版本。失去租约的进程停止推进，不允许用迟到响应覆盖新所有者事实。
- 一次领取可以包含多个业务轮次；Controller refinement 不重新投递整个 Workflow，也不重置次数、总时间或费用预算。队列投递次数不计为模型调用，后台领取次数也不计为业务轮次。
- 同一 Session 的活动 Run 防重在服务端事务中处理，不能只依赖浏览器锁。默认拒绝另一活动轮次；未来显式并行需独立定义。
- 已完成节点及最终 Message 不重新生成；恢复前核对版本化配置、节点、Attempt、Tool Call、Handoff、Evaluation 和事件，不能仅凭最后一条文案判断进度。
- 未知外部结果保持可查询，不把消息重投当作用户授权重新计费。人工处理接口若尚未实现，未知状态保持停止，不假造批准或自动恢复。

## 状态机合同

复用现有 `AgentWorkflowStatus`：

```text
pending → running → completed | failed | cancelled | outcome_unknown
```

领取、续租及消息投递是执行所有权事实，不新增一套替代业务结果的 Worker 状态。`waiting_for_input` 继续保留现有枚举，但首版不因此启用通用人工恢复；新增恢复动作须定义身份、版本校验、幂等及未知结果处理。

- 显式取消使用持久取消事实；不把不存在于当前 Workflow 枚举的 `cancel_requested` 写成已实现状态。具体字段由实施时迁移定义，并由现有取消语义兼容。
- 租约过期不直接把 Workflow 改为失败，也不重跑全部节点。先停止陈旧执行者推进，再按下表判断是否可继续。
- 当前外层节点业务状态及 Reviewer 拒绝处理仍由阶段3决定，队列不将审核意见改成基础设施重试。

### 检查点与恢复决定

| 已保存事实／故障窗口 | 恢复行为 |
|---|---|
| Workflow 与 Outbox 已提交，未发布 | 发布原事件，不创建第二个 Workflow |
| Broker 收到消息但 confirm 丢失 | 可重发同一消息，消费端重新检查执行所有权及终态 |
| 尚未准备外部调用，节点未执行 | 可领取并从该未执行步骤继续，保留历史调用及总预算 |
| 已保存外部调用派发意图，响应未确认 | 保守进入 `outcome_unknown`，即使进程可能尚未真正发出请求也不盲目重发 |
| Provider 响应和 Attempt 已确认，Node 尚未提交 | 从保存的响应继续校验／持久化；不得重新调用模型。材料不足或损坏时明确停止 |
| 工具结果已提交，模型尚未续接 | 检查权限、固定文件版本和完整工具历史后续接；不重做已完成读取。副作用工具须有自己的恢复证明 |
| Handoff／Evaluation／Node 已完成 | 复用原记录，从后继步骤继续；不能覆盖首轮结果或重计修正费用 |
| 最终 Message 与完成事实已提交，ack 丢失 | 读取终态后确认消息，不生成第二条回答 |
| 租约过期但外部调用可能仍在运行 | 停止自动调用；租约／领取版本不能取消已发送的外部请求，不能据此承诺恰好一次计费 |
| 文件撤权、删除、用户停用、快照损坏 | 拒绝下一次读取／模型调用并保存原因，不使用旧摘要绕过 |
| 总时限或预算已耗尽 | 按阶段3规则结束，不因 Worker 重启获得新额度或新时间 |

发布失败与业务调用失败分开：Broker 连接、发布确认可有限重试；模型或写工具只有确认未产生外部作用、或有经过验证的幂等协议时才允许自动重试。未知结果不会因为被称为“网络错误”就自动重发。

## 消息契约

首版只接受 `agent_workflow.ready`：

```json
{
  "schema_version": 1,
  "message_id": "outbox event UUID",
  "event_type": "agent_workflow.ready",
  "workflow_execution_id": "workflow UUID",
  "run_id": "run UUID",
  "created_at": "RFC 3339 timestamp"
}
```

- `message_id` 唯一；业务状态、领取次数和所有权版本从数据库读取，不信任消息中自报的执行尝试。
- 未知版本、事件或缺失 ID 视为非法消息，有限记录失败后进入死信，不执行模型。
- 消息不含完整提示词、文件、模型结果、凭据引用、环境变量名或命令。重读 Run 与 Workflow 关系，拒绝不一致 ID。
- 执行配置只保留不含 secret 的 `credential_reference`，首版使用 `source=deployment_config`。用户凭据暂停期间不实现解密依赖；后续启用时再增加来源类型及归属检查，规则见阶段5。
- `task.ready` 与通用 `execution_spec_json` 留作后续独立 Task 类型的设计，不是首版创建 Workflow 的前置。

## 拟议数据调整

以下均为待实施设计，不表示迁移或字段已经存在。

| 对象 | 首版拟增加／复用的内容 | 约束 |
|---|---|---|
| 现有 Workflow 执行记录 | 领取者、租约到期时间、递增领取版本、持久取消事实；复用固定请求配置和起始时间 | 迁移时核对现有字段，避免重复；所有推进写入带所有权条件 |
| Node／Attempt／Tool Call | 复用已保存输入输出，补足派发意图、结果确认与可恢复检查点 | 业务修正不覆盖历史；未知外部作用不得猜测成功或重发 |
| `llm_outbox_events` | 发布锁、锁到期、最后错误、确认时间；复用 Workflow 聚合对象关联 | 发布 confirm 后才标记成功，过期发布锁可以重新领取 |
| 拟新增 `llm_message_deliveries` | message_id 唯一、workflow_execution_id、worker_id、投递计数、处理状态、首收／完成时间、最后错误 | 首版关联 Workflow，不要求存在外层 task_id；仅记录投递，不能代替 Workflow 业务结果 |
| `llm_tasks` | 保留内部任务用途，首版不为这些任务增加独立自动领取行为 | 后续独立 Task handler 再规划执行规格及其租约迁移 |

新增唯一约束、回填和迁移回退须有独立 MySQL 测试。外部模型调用不包在数据库事务中；最终消息与完成事实沿用既有原子提交。无法确认外部结果时保留 Attempt，不删除记录来“回滚调用”。

## 队列拓扑提案

```text
nexuspilot.tasks exchange
  └── agent_workflow.ready
        └── nexuspilot.workflows.execute
              ├── 已确认可安全重试 → 有限延迟队列
              └── 非法消息／永久失败 → nexuspilot.workflows.dead
```

采用持久消息、publisher confirms、mandatory return 和 manual ack；关键队列评估 quorum queue。队列名、虚拟主机、延迟和 prefetch 来自配置，部署时确认，不在本次启动。Outbox 发布状态仍是 pending → publishing → published；临时失败记录 next_retry_at，永久或超限失败保存错误。

重复消息遇到有效领取者时不能创建第二个执行者；须有可靠恢复器负责过期租约重新检查与调度，不能依赖原消息一定仍未 ack。最终结果／已安排的恢复事实提交前不能确认消费成功。恢复调度必须与 Workflow 所有权版本关联，旧消息不重置预算。

## 实施步骤与验收

| 步骤 | 修改及验收 |
|---|---|
| 1 | 先定义消息、Workflow 领取、取消与恢复测试；核对持久执行配置能够重建实际请求，尤其工具最终轮和修正轮的消息。阶段2有效请求保存缺口修复前，不能宣称工具节点可完整恢复 |
| 2 | 在现有业务模块和必要 Worker 入口实现领取、续租、派发意图、所有权版本与迁移；真实 MySQL 并发测试证明旧执行者不能推进。确有共用消费者时再提取包，不预建第二套任务编排 |
| 3 | Workflow／Event／Outbox 原子创建与幂等测试，确认内部 Task 不产生 task.ready |
| 4 | Publisher 与 RabbitMQ 集成：confirm 丢失、不可路由、连接重建、发布锁恢复 |
| 5 | 后台 Workflow handler 复用阶段3控制流及统计；从检查点恢复，不从头重放已计费调用 |
| 6 | 消费去重、安全重试、死信和恢复器；未知 Provider 结果停止，不自动换模型或重新计费 |
| 7 | Web发送前保存提交身份，创建响应丢失或尚未取得Run/Workflow ID时刷新仍发现原任务；与独立Worker重启恢复一起验收，成功／失败／未知结果均可查询，查看历史证据不改变当前执行 |
| 8 | 真实 MySQL／MinIO／RabbitMQ 故障注入、迁移及进程关闭验证；Provider 可用受控替身保证分支重复性，真实模型样例另记范围 |

必要故障测试包括：派发意图前后终止进程、响应已存但节点未提交、ack 丢失、过期租约与迟到结果、第二轮中断、输出修正中断、取消竞争、权限撤销以及工具历史续接。所有测试检查实际调用数、消息数、两轮节点／Task 关联和统计未重复。

初次测试使用专用 User／Run 和独立服务测试 Key，不增加登录后门。目标生产启用另需明确授权及相应版本验收，不把本地容器结果当作线上已通过。

## 风险与停止条件

- 无法原子保存 Workflow／Outbox，或缺少领取去重与所有权检查时，不启用消费。
- 不能区分派发意图与已确认响应时，按未知结果停止，不凭异常名称选择重试。
- 缺失工具历史、私有续接或版本化请求时，不冒充可恢复；先补存储和校验。
- 运行记录或队列需要携带 secret、环境变量名、任意服务器路径时，停止并改为受控引用。
- 缺少真实 RabbitMQ／MySQL 故障测试时可以完成局部实现，但阶段保持进行中，不报告后台可靠执行完成。

## 完成标准

- Workflow 创建原子且幂等，内部 Task 不被另一执行器重复领取。
- 浏览器提交身份跨刷新保留，服务端创建响应丢失也能发现原任务；与独立Worker恢复联合通过前，不开放长时间自主任务。
- 断线、刷新、查看旧证据不影响后台任务；同一 Workflow 的已确认模型调用和最终消息不重复生成。
- 重启按检查点恢复；派发后未知结果明确停止，陈旧执行者不能继续推进。
- 取消、权限撤销、预算、总时限及统计在恢复后仍成立；业务返工不是消息重试。
- 单元、真实数据库、Broker、对象存储、迁移、故障注入和浏览器观察测试按上述范围通过，未执行项单列。
- 当前规则、运行配置和版本化验证记录一致；没有以历史单轮成功代替新版两轮／恢复验收。

## 官方依据

以下保留原规划参考资料，本次未重新进行外部产品资料核验；实施时按项目锁定版本核对。

- [RabbitMQ Reliability Guide](https://www.rabbitmq.com/docs/reliability)
- [Consumer Acknowledgements and Publisher Confirms](https://www.rabbitmq.com/docs/confirms)
- [RabbitMQ Publishers](https://www.rabbitmq.com/docs/publishers)
- [RabbitMQ Dead Letter Exchanges](https://www.rabbitmq.com/docs/dlx)
- [RabbitMQ Quorum Queues](https://www.rabbitmq.com/docs/quorum-queues)
- [aio-pika API Reference](https://docs.aio-pika.com/apidoc.html)
