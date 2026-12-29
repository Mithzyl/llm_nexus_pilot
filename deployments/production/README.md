# NexusPilot 首次生产部署

**2026-12-27 发布：** API 和 Worker 使用 `20261227-94beb7d`，Web 使用 `20261227-96860b8`，
数据库版本 `20261226_0056`。首次开放标准入口时只重建了 Nginx。2026-12-29 增加独立工作台
域名时沿用这些业务镜像，分批替换 API 和 Web 容器以启用登录来源和独立网络，未迁移数据库。
仅检出 `94beb7d` 不包含这两次入口配置。

## 标准 AI 公网入口

使用 `https://<API 域名和端口>/v1` 作为客户端 Base URL；旧 IP 地址加 `/v1` 保持兼容。
新的工作台域名只提供登录与工作台，不接收标准模型请求。
标准请求不走 Web 的浏览器代理。
在生产部署中，Nginx 的 HTTPS 站点仅直连下列两个固定 API 路径，禁止查询串、尾斜杠及其他方法。
不要先发 HTTP 等待重定向。正式域名使用系统默认信任库，不固定叶证书。只有旧的自签入口需要
从可信部署渠道获取**公开证书**并在叶证书更换时更新；不要复制私钥或关闭 TLS 验证。

| 路径与方法 | 必要权限 | 用途 |
| --- | --- | --- |
| `GET /v1/models` | `read` | 查看凭据可用的模型和别名 |
| `POST /v1/chat/completions` | `execute` | 文本生成或 SSE 流式回复，JSON 请求体上限 2 MiB |

两条路径只用 `Authorization: Bearer <Nexus Key>`，由 API 校验个人 Key 或具有 `standard`
权限的正式 App Key。Nginx 不注入部署密钥。工作台会话、上游模型 Key 和旧 App 生态凭据不能替代。
不要附带浏览器 Cookie、`X-Application-Id` 或 `X-External-User-Id`。请求示例及模型限制见
[标准 AI 接口](../../docs/implementation/phase-2-llm-core-capabilities.md#标准-ai-接口)。

Nginx 通过 `edge` 到 Web，通过仅 Nginx 与 API 共享的内部网络 `standard_api` 到
`nexus-standard-api:8000`。不要使用跨项目同名的 `api` 或向宿主发布 8000。沿用现有请求限流、
禁止缓存、禁止代理重发和关闭响应缓冲的设置。首次从旧版升级，须先确保 API 已加入该网络且具有上述
别名，再更新 Nginx，不能只替换模板。使用生产预检检查网络，使用 `nginx -t` 检查渲染后配置。

本次实测：两条路径缺 Key 返回 401，错误方法 405，其他标准路径、直接访问内部 API 及 OpenAPI 文档
返回 404。短期个人 Key 经公网查询返回 `auto`，一次非流式请求由 `platform-default` 选择
`deepseek/deepseek-flash`，HTTP 200，34 输入、20 输出 Token，只有一次模型调用。
测试后立即撤销该 Key，再查目录返回 401。App Key 和流式响应使用本地模拟测试，未追加真实模型调用。

### 独立 API 域名与自动续签

2026-12-29 验收：DNS 直连，独立 API 站点使用 Let's Encrypt 正式域名证书。外部客户端使用
正常 DNS 和默认 CA 信任库，未指定 IP 或证书文件；目录返回 200，一次 `auto` 请求经
`platform-default` 到 `deepseek/deepseek-flash`，返回 200，耗时 1203 ms，34 输入、8 输出
Token。服务端仅 1 次模型调用、无重试，临时 Key 撤销后返回 401。站点不提供工作台或内部 API。
已检查定时任务和域名续签配置，并用同一张证书执行部署钩子，成功从 a 切至 b；未强制重签。
原工作台仍使用原 IP 证书，原有 443 监听进程未变。

域名站点只提供上表两条 HTTPS 路径，不能登录工作台。保留原来的 `NEXUS_HOST`、
`PUBLIC_ORIGIN`、登录来源及工作台证书。示例使用 DNS 直连、HTTP 80、HTTPS 8443；
不占用主机 443。下列操作针对已有的生产部署，在服务器上按实际域名和目录执行：

1. 为域名添加指向入口 IPv4 的 A 记录（Cloudflare 选择 DNS only）。不要添加无效 AAAA。
   在私有配置目录中创建权限 0600 的 `nginx-domain.env`，仅写
   `NEXUS_API_HOST=api.example.com`。使用支持可选 env 文件的 Compose 2.24+。
   不配置该文件时不启用独立 API 站点。创建 `acme-webroot/.well-known/acme-challenge`，
   让 Nginx 可读该目录及其公开验证文件，不放证书或其他数据。
2. 使用原 Compose 文件和私有覆盖配置，仅更新 Nginx。确认 80 端口能从公网读取
   `http://api.example.com/.well-known/acme-challenge/<测试标记>` 并且普通 API 请求不走明文。
   首次还没有正式证书时只启用验证站点；不要在 DNS 未生效或路径未通过时反复签发。
3. 复用服务器受信任的 acme.sh 及其自动任务，在宿主机执行以下步骤。部署脚本安装在
   稳定路径，不依赖某次发布目录。不要直接修改其他证书的续签配置。

```bash
domain=api.example.com
acme=/root/.acme.sh/acme.sh
stage="/etc/nexuspilot/api-acme/$domain"
install -d -m 0700 "$stage"
install -m 0700 deployments/production/install_api_certificate.sh /usr/local/sbin/nexus-reload-api-certificate
"$acme" --issue --server letsencrypt -d "$domain" --keylength ec-384 \
  -w /etc/nexuspilot/config/acme-webroot
"$acme" --install-cert --ecc -d "$domain" \
  --key-file "$stage/privkey.pem" --fullchain-file "$stage/fullchain.pem" \
  --reloadcmd "/usr/local/sbin/nexus-reload-api-certificate $domain 8443"
```

4. 核对 acme.sh 已保存部署路径和重载命令，原有 `--cron` 任务正在运行。每次更新都先检查
   主机名、信任链和有效期，将证书与私钥写入非活动目录，切换 `current` 后执行 `nginx -t`
   和平滑重载。站点证书序列号不匹配、默认 TLS 校验不通过或匿名目录不返回 401 时回退。
   不给 Nginx 挂载 Docker Socket。首次安装成功不等同于已观察到未来的定时续签。
5. 公网客户端移除旧证书路径，用系统默认信任核对模型目录、鉴权、工作台隔离和实际响应。
   单独检查原工作台证书到期日：API 域名续签不会更新工作台的 IP 证书。

### 独立工作台域名与自动续签

2026-12-29 生产入口：浏览器使用 [Nexus 工作台](https://nexus.mithfusion.site:8443/)，
标准客户端继续使用 `https://api.mithfusion.site:8443/v1`。两站由同一 Nginx 按主机名和 TLS
请求的域名区分，独立签发、安装和续签。宿主机 443 留给 Xray。旧 IP 入口保留原自签证书，
不随域名证书续签。新域名使用同一用户库，浏览器不会把原 IP 的登录 Cookie 发给新域名，需要重新登录。

1. 在 Cloudflare 添加单独的 A 记录，选择 DNS only、TTL Auto。保留 API 及原站配置。
   在 `TLS_CERTS_DIR/workspace.hostname` 写入一行工作台域名，例如 `nexus.example.com`，
   不加协议或端口。此文件不存在时不启用工作台域名。不要与原站或 API 域名重名。
2. 在 `DEPLOY_CONFIG_DIR/workspace-origins.env`（权限 0600）写入
   `NEXUSPILOT_AUTHENTICATION_ALLOWED_ORIGINS=https://192.0.2.1:8443,https://nexus.example.com:8443`。
   将示例替换为实际来源，保留原有受信任来源；此文件覆盖 API 的同名变量，不允许用通配符。
   运行生产预检，确认 Web 只通过内部网络 `workspace` 访问 `http://api:8000`，不加入可能同时
   存在其他同名服务的跨应用网络 `application`。保留 Nginx 与 API 之间的 `standard_api` 网络。
3. 使用当前发布的 Compose 配置及已有覆盖文件，在确认无在途任务并准备好临时健康实例后，
   先给 API 添加网络和来源，再切换 Web。保持原有镜像、数据卷及 Worker。已有域名验证目录挂载时，
   用 `docker exec nexuspilot-nginx-1 sh /etc/nexus/render.sh reload` 载入新模板。
   从公网检查工作台域名下的 HTTP 80 验证文件；其他明文路径返回 404。
4. 复用前述 acme.sh 和验证目录，在宿主机安装支持第四个参数的证书部署脚本。示例：

```bash
domain=nexus.example.com
acme=/root/.acme.sh/acme.sh
stage="/etc/nexuspilot/workspace-acme/$domain"
install -d -m 0700 "$stage"
install -m 0700 deployments/production/install_api_certificate.sh /usr/local/sbin/nexus-reload-api-certificate
"$acme" --issue --server letsencrypt -d "$domain" --keylength ec-384 \
  -w /etc/nexuspilot/config/acme-webroot
"$acme" --install-cert --ecc -d "$domain" \
  --key-file "$stage/privkey.pem" --fullchain-file "$stage/fullchain.pem" \
  --reloadcmd "/usr/local/sbin/nexus-reload-api-certificate $domain 8443 nexuspilot-nginx-1 workspace"
```

5. 检查两份独立的续签配置和宿主机定时任务。第四个参数为 `workspace` 时仅切换工作台证书；
   省略时仍为 `api`。两个部署脚本调用共用文件锁，避免同时改写 Nginx 配置。工作台重载后核对
   证书及首页 200、匿名身份查询 401、标准模型目录 404；校验失败回退。保持 DNS 和验证目录可用。

本次验收：Chrome 使用默认信任库，独立临时账号登录返回 200，刷新后登录会话未变化，
身份与会话列表均返回 200。退出返回 204，此后身份查询返回 401。数据库复核该账号已停用，
唯一登录会话已撤销，无对话运行和个人 Key。域名验收时两个开关均关闭；随后单独启用了密码找回。
原账号和业务记录保留。
API 域名无 Key 查询仍返回 401，原 Xray 监听进程未更换。已用同一张工作台证书演练部署与重载，
未强制重签；未来的自动续签结果仍需到期前观察。本次工作台验收未调用模型。
当前工作台左下角“开发环境”是前端固定文字，并非服务端环境检测结果；验收依据为实际地址、
证书和生产预检，不能以此文字判断后端部署环境。

## 历史部署说明

**2026-11-01：** 当时 current 为 `/opt/nexuspilot/releases/20261101-15dbeae`，API/独立Worker使用 `20261101-15dbeae` 镜像，Web沿用内容相同的 `20261101-786c70f` 镜像，数据库为 `20261031_0050`。独立Worker及Python执行器已启用；真实队列消费、两次Python连续文件计算/产物下载、在途停止及容器移除通过。本次追加验证仅使用私有固定响应服务，真实供应商请求数为0，没有运行回归或额外哈希检查。首次发布和本次追加的实际范围见[2026-11-01部署记录](../../docs/implementation/server-deployment-20261101.md)。

线上使用worker后端，Python仅授权给用户确认时全部可登录原生账号的快照（本次1个）；新增账号仍需显式加入。Python宿主账号的Docker权限已经用户明确确认，API/Worker仅挂载私有Socket目录。自助注册未开启，20 MiB限制、既有Strata配置、记忆密钥和文件解析执行器沿用。PDF/Office及真实模型结果仍以[10月18日历史验收](../../docs/implementation/server-deployment-20261018.md)为准。维护命令使用下方统一overlay/profile和systemd客户端单元；下文首次部署和旧验证不能视为本次重新执行。

本目录提供单台 Linux 主机的 Docker Compose 部署，使用预置账号，只对外发布 Nginx。2026-10-04 已在目标 AMD64 主机启动首个实例，使用自签 HTTPS 8443；配置、实际检查和剩余限制见[服务器部署记录](../../docs/implementation/server-deployment-20261004.md)。部署准备来自 `codex/deployment`，前置功能提交为 `83d335e`；首次部署执行时使用获授权的未提交工作区快照，不能把该前置提交当成实际部署版本。部署验收后按用户要求提交并合入 `main`，后续开发以 `main` 为基础；服务器仍以记录中的源码快照及镜像 ID 标识，不随本地 Git 合并自动更新。

## 首次交付与验证范围（2026-10-04 历史）

2026-10-04 本地 Docker 扩展预验证已完成：通过 HTTPS 模型流式、文件连续上下文和保留数据卷的冷重建测试；PDF 沙箱仍失败，生产 Office Socket 尚未验收。完整逐项结论见[本地部署预验证报告](../../docs/implementation/local-docker-preverification.md)。

### 当前 MinIO 镜像选择（2026-10-04）

用户已选择 `coollabsio/minio:RELEASE.2025-10-15T17-29-55Z`。生产 Compose 将它固定到多架构索引摘要 `sha256:69b55a1c1c5dc285ce04db96689f5b2102317fc77a50680a1874ca6efd1c87f9`，不使用浮动 `latest`。这是第三方 MinIO 构建，不是 MinIO 官方发布；本次没有完成供应链签名验证或漏洞扫描，运行兼容性通过不代表完成安全审计。

该镜像不包含 `curl`，不能沿用此前的 HTTP curl 健康检查。生产 Compose 只读挂载 `minio-healthcheck.sh`，使用自带 `mc ready` 检查本机服务，4 秒超时；凭据通过进程环境传入，不放在命令参数或检查输出中。账号、桶、存储卷和 API 存储接口保持不变。

替换验证结果：

- macOS Docker Desktop / Linux ARM64：真实 `bootstrap_minio.py` 连续执行两次通过；实际 `ObjectStorage` 上传、读取、哈希校验、列举、删除和重复删除通过；匿名读取、应用账号访问其他桶及创建桶均被拒绝；保留卷重建容器后，原账号和文件仍可使用。测试仅使用随机凭据及独立卷，结束后已删除测试容器、卷与凭据，保留镜像。
- 目标 Debian / AMD64：按同一索引摘要拉取成功；真实私有桶初始化、应用账号权限、HTTPS 文本上传／读取／删除，以及 API/Web 重建后的文件保留已通过，详见服务器部署记录。
- 配置测试 7 项通过；原镜像断言、缺失健康检查适配分别先确认失败再修改。复现命令见[存储镜像专项验证](../verification/README.md#存储镜像专项验证)。

本次只更新生产 Compose；开发 Compose 与本地已有 MinIO 数据不自动升级。此前本地完整 HTTPS 测试使用旧官方镜像，目标服务器本次使用所选镜像执行了单独验收，不将历史测试视为本次重新执行。

- 已提供生产 Compose、Web standalone 镜像、非 root API/Web、独立数据库运行／迁移账号、私有 MinIO 应用账号、HTTPS 入口和配置预检。
- JSON 归属检查覆盖大小写、`+json`、参数及缺少 Content-Type；原始文件字节按文件处理。生产拒绝已知示例、过短或缺失的服务秘密，且关键用途使用不同秘密。
- macOS Docker Desktop 的 Linux ARM64 上已构建并启动真实生产配置：迁移到 `20260916_0022`、MinIO 初始化、匿名请求拒绝、HTTPS 登录、双用户会话隔离、文件上传／下载／删除、退出后拒绝均通过。TLS 使用独立实验 CA，测试只绑定本机回环；未调用真实 Provider。
- API/Web 实测 UID 为 10001；数据库应用账号没有 DDL／授权权限，MinIO 应用账号只能访问指定 bucket。只有 Nginx 有宿主端口映射。
- **PDF/Office 依赖：** 当前开发代码要求专用解析 Socket，API 镜像不再安装 Poppler/bubblewrap。未配置执行器时两类文件均明确失败。线上仍为 2026-10-04 旧版本，PDF 嵌套 namespace 失败、Office 未部署的记录不变；2026-10-07 用户要求只做本地开发，本次不发布。文本／CSV／JSON 不依赖该服务。
- 目标 AMD64 实例已启动并完成基础验收；Office systemd 服务、证书自动续期、独立无代理端口扫描及备份恢复演练尚未验收。当前适用于预置账号的受限使用，不表示公开多用户验收全部完成。
- 当前准备版本的本地自动化检查：后端／模型 524 通过、8 项可选检查跳过；前端 121 通过，TypeScript、ESLint、Ruff 和差异检查通过。MySQL、API、Web 镜像构建、实际空库迁移、Nginx 语法及 HTTPS 冒烟另行验证。JSON 绕过和账号命令均先复现失败，再修复。

## 1. 准备环境与私有配置

兼容旧应用凭据：在工作流请求同时省略 `role_bindings` 与 `model` 时，Nexus 可以沿用私有配置
`NEXUSPILOT_APP_TOOLS_JSON` 中该 App 的 `workflow_role_bindings`，配置
`controller` 的供应商、目录中的模型编号和执行超时。未配置该项或使用平台签发的 App Key 时
按平台默认模型处理。显式 `"model":"default"` 不使用旧的应用级模型配置。
启用审阅时同时配置 `reviewer`。API 和 Worker 使用同一套 Nexus 配置及模型目录。
如需给该 App 的默认模型指定推理强度，可在同一个 App 对象中设置
`"workflow_reasoning":{"enabled":true,"effort":"high"}`。请求显式提供的推理配置优先。
工作流首次创建时保存实际绑定和推理配置，重复提交沿用该次保存的默认值。

需要 Linux Docker Engine、Docker Compose、Python 3.10+、受控 SSH 和匹配入口域名／IP 的 TLS 证书。自签证书仅适用于明确接受信任提示的受限使用；公开服务应使用受信任证书。先核对目标主机已有服务和数据，准备访问规则；首版不使用 `docker compose down -v` 更新服务。

从仓库根目录运行以下命令。替换示例域名、证书目录和版本标识：

```bash
python3 deployments/production/initialize.py \
  --origin https://chat.example.com \
  --certs /etc/nexuspilot/tls \
  --release YOUR_RELEASE_TAG
```

默认生成 `deployments/production/runtime/`（目录 0700、文件 0600，已忽略 Git），也可用 `--directory /etc/nexuspilot/config` 指定新目录。已有目录会拒绝覆盖，避免无意更换正在使用的密码。输出不打印秘密。生成文件如下：

| 文件 | 用途 |
|---|---|
| `.env` | Compose 的配置目录、域名、端口、镜像标签和证书路径 |
| `api.env` | API 的运行账号、独立服务秘密、认证设置、存储账号、Provider 密钥 |
| `migration.env` | 同一配置及专用数据库迁移账号；只供一次性迁移 |
| `web.env` | API 内部地址和部署 Key，不含数据库／Provider／内部 Key |
| `mysql.env` | 首次初始化数据库的账号凭据，root 只允许本地 Socket |
| `minio.env` | MinIO 管理凭据，仅给存储服务 |
| `storage-init.env` | 初始化私有 bucket 和限定应用账号的一次性运维凭据 |

只向 `api.env` 添加真实 Provider Key；Provider 地址仍在数据库中。不要把真实密钥写进 Compose、镜像或 `NEXT_PUBLIC_` 变量。初始生成的配置不包含可调用的 Provider Key。

### 仅启用已有账号的密码找回（可选）

2026-12-29 生产验收：Chrome 登录页显示“忘记密码”、不显示注册入口。通过该页面只提交
1 次申请，API 记录 1 次投递，Resend 显示 Delivered，收件人已确认收到邮件。
本次只验收到收件，未提交验证码或更改生产密码。
已在 Resend 撤销未使用的旧发送密钥，刷新列表确认旧密钥已移除，正式发送密钥及其使用记录仍在。
撤销后未重复发送测试邮件。
正式 API 使用原镜像，Web、Worker、Nginx、MySQL、MinIO 未重启。部署后核对邮件发送密钥和
验证码加密密钥仅存在于 API，不在 Web、Worker 或 Nginx 的环境变量中。

工作台的“忘记密码”和“注册账号”是两个独立开关。原有邮箱密码登录不需要邮件验证码。
生产 Compose 仅让 API 加载 `DEPLOY_CONFIG_DIR/password-recovery.env`，不要将邮件密钥放入
API 与 Worker 共用的 `api.env`。该可选文件不由初始化器生成；放在仓库之外，由部署账号
持有，权限 0600。以下为发信配置示意，两个占位值必须分别使用独立的私密值：

```dotenv
NEXUSPILOT_REGISTRATION_ENABLED=false
NEXUSPILOT_PASSWORD_RESET_ENABLED=true
NEXUSPILOT_REGISTRATION_VERIFICATION_KEY=<独立生成并持久保存的Fernet密钥>
NEXUSPILOT_REGISTRATION_SMTP_HOST=smtp.resend.com
NEXUSPILOT_REGISTRATION_SMTP_PORT=587
NEXUSPILOT_REGISTRATION_SMTP_STARTTLS=true
NEXUSPILOT_REGISTRATION_SMTP_USERNAME=resend
NEXUSPILOT_REGISTRATION_SMTP_PASSWORD=<仅限发信域名的Resend发送密钥>
NEXUSPILOT_REGISTRATION_SMTP_SENDER=noreply@notify.mithfusion.site
```

1. 在 [Resend Domains](https://resend.com/domains) 添加发信子域名，按实际面板逐条核对
   [Cloudflare 记录](https://resend.com/docs/guides/dns/cloudflare)。不要照抄示例值。验证为
   Verified 后启用发送，收件保持关闭；不修改根域名 MX。此次 `notify.mithfusion.site`
   使用一条 DKIM TXT 与两条 DNS only CNAME。
2. 新建 [Sending access](https://resend.com/docs/dashboard/api-keys/permissions) 密钥，
   限定已验证子域名。按 [SMTP 要求](https://resend.com/docs/send-with-smtp) 验证加密连接与认证。
   验证码加密密钥和发信密钥不可复用，也不要在容器重启时重新生成。
3. 核对 API 能访问 `password_reset_challenges`，确认无在途请求后按原有生产覆盖配置更新
   API 容器；已应用密码找回迁移的实例不需要再次迁移或重建 Web。登录页应只新增“忘记密码”。
   `GET /api/nexus/auth/password-reset` 应返回 `enabled: true`，
   `GET /api/nexus/auth/registration` 仍为 `enabled: false`。
4. 只使用获授权的现有邮箱验收。申请接口为避免泄露账号存在性会统一应答，HTTP 200 不代表收件成功。
   分别确认服务端提交、供应商投递和收件箱实际收到。验证码有效期 15 分钟，仅收到邮件不会修改密码；
   完成重置后原浏览器会话失效。停用找回时将 `NEXUSPILOT_PASSWORD_RESET_ENABLED` 设为
   `false` 并更新 API 容器，不开启注册。

### HTTPS 证书与端口

证书目录需有 `fullchain.pem` 和 `privkey.pem`；挂载后必须能读取实际文件。若证书服务使用指向其他目录的符号链接，需要让目标文件也在正确挂载范围内，或安全复制到专用目录。私钥权限、可信证书链、域名、到期时间和续期后 Nginx reload 由运维确认。

Compose 只发布 Nginx 的 HTTP 和 HTTPS 端口（默认 80/443，本机生产实例为 80/8443），其他服务不发布宿主端口。`.env` 可设置测试端口和 `BIND_ADDRESS=127.0.0.1`；实际公网开放前核对主机和云网络规则、IPv4/IPv6以及 SSH 管理来源。

## 2. 预检与构建

下文以默认私有目录为例；自定义目录时替换所有 `--env-file` 路径。不要运行会打印完整展开秘密的 `docker compose config`，使用下面的预检或 `config --quiet`。

```bash
python3 deployments/production/check.py \
  --env-file deployments/production/runtime/.env

docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml build mysql api web
```

预检检查端口、网络、关键认证设置、私有文件权限及 TLS 文件存在，不替代证书信任、外部可达性或运行检查。镜像由当前目录构建；根 `.dockerignore` 排除配置、用户文件、Git、测试输出和本地虚拟环境。记录发布时构建出的镜像 ID；基础镜像标签与传递依赖仍需在发布流程中扫描、固定和保留。

## 3. 初始化存储并单独迁移

```bash
docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml up -d --wait mysql minio

docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml run --rm migrate

docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml run --rm storage-init
```

迁移失败时停止，不启动应用。运行中的 API 使用 DML 账号，不自动执行数据库迁移。MySQL 自定义初始化脚本打进镜像并以不可执行文件加载，避免 macOS bind mount 不可执行导致初始化跳过；它只在空数据卷首次运行。官方入口会 source 该脚本，因此严格 shell 选项只在子 shell 内生效；健康检查用迁移账号经 TCP 执行 `SELECT 1`，避免初始化临时 Socket 服务被误判为就绪。

从 macOS 打包源码时使用 `COPYFILE_DISABLE=1 tar --disable-copyfile --no-xattrs ...` 并排除所有环境文件、凭据和用户数据。根 `.dockerignore` 另外排除 `._*` AppleDouble 元数据，防止 Alembic 将 `._xxx.py` 当作迁移源码。不要通过删除数据库卷修复打包或迁移脚本问题。

`storage-init` 创建私有 bucket 和应用权限，不删除对象；重复执行会应用配置中的同一账号秘密和权限。已有部署更换密码需要明确轮换流程，不能重新运行初始化生成器或删除数据卷来解决。

## 4. 启动应用与预置账户

```bash
docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml up -d --wait api web

docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml exec api \
  python -m nexuspilot_api.commands.provision_local_user \
  --user-id operator --display-name Operator --email operator@example.com

docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml up -d nginx
```

密码由终端交互输入，不放在参数里。预置命令已修复独立进程启动时的 ORM 循环导入，并有 fresh-process 回归测试。历史本地会话的 owner 不会自动转移给新账号，迁移历史数据时需要另行确认归属。

迁移会准备已定义的 Provider endpoint，但不代表模型目录、能力和实际 Key 全部可用。通过受控运维接口核对模型登记与能力记录后，再验证首发 Provider；内部管理请求需部署 Key 加内部 Key且不带浏览器 Cookie。

Nginx 将 HTTPS Origin/Host 传到 Web；API 关闭通用代理头信任。入口设置登录频率、API 请求频率和连接数限制，并关闭代理响应缓存、缓冲和自动上游重试。后端仍保留账号失败限制；API 看到的是 Web 的地址，不将其当作真实公网来源 IP。

## 5. 可选 PDF／Office 执行器

2026-10-07本地代码增加固定PDF解析分支，API不再启动嵌套沙箱；当时服务器安装与发布暂停。2026-10-12用户授权后已按下述方式部署专用执行器，目标环境结果见本页顶部记录。新协议、旧Office兼容及解析器发布顺序见[阶段7解析部署与服务器验收计划](../../docs/implementation/phase-7-tool-runtime-plan.md#文件解析部署与服务器验收计划2026-年-10-月-6-日)。2026-11-01另行启用的Python执行器使用下方独立Socket和原生用户授权，不通过此解析Socket接受任意命令，Shell没有随之开放为模型工具。

先按[阶段7执行环境说明](../../docs/implementation/phase-7-tool-runtime-plan.md#linux-云服务器兼容与验收)在目标架构构建、检查镜像。不要把本机 ARM64 测试镜像直接当作 AMD64 云主机的验收结果。

`nexuspilot-file-runtime.service` 是 systemd 模板：

- 预先创建 `nexus-file-runtime` 用户与组，并授予其受控 Docker 访问权；该权限很高，只给管理员管理的执行器，不给 API/Web。
- 安装代码到模板指定的 `/opt/nexuspilot/current`，或明确修改服务路径。
- 在 `/etc/nexuspilot/file-runtime.env` 设置经过检查的 `FILE_RUNTIME_IMAGE`；服务会固定其实际 image ID。
- 启动后确认 `/run/nexuspilot-file-runtime` 为该用户拥有、0750，Socket 为组可连接。把组的数字 GID 写到私有 `.env` 的 `FILE_RUNTIME_GID`。
- 该服务在崩溃后不盲目重启或删除 Socket；检查是否仍有活进程再处理。API 只挂载受限 Socket 目录，不挂 Docker Socket。

```bash
docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml \
  -f deployments/compose/docker-compose.office.yml up -d api
```

未验证执行器前不宣称 PDF/Office 可用；默认配置不挂该目录。先检查兼容两种协议的执行器，再更新 API；新版 PDF 不再使用 API 容器内沙箱。

可用性检查要求：先更新宿主执行器到支持 `file_capabilities.v1` 的版本，再更新 API/Web。旧执行器仍能接受原解析协议，但新版 API 无法确认其可用性时会拒绝新的 Office/PDF 上传；旧解析结果仍可经文件工具读取。通过登录后的 `/api/v1/files/capabilities`（浏览器为 `/api/nexus/files/capabilities`）确认 `executor_status=available`，再验收实际文件上传及模型自动调用附件工具；不再要求用户选择“读取附件”开关。此接口不返回 Socket 路径、镜像 ID 或凭据，也不以探测成功代替真实解析验收。2026-10-12 服务器已完成此更新，Agent 输出结构问题仍以实际验收记录为准。

## 独立Worker与Python执行器

生产Compose的 `worker` profile启动独立数据库轮询进程，消费已保存的快速回复和Agent任务。
API与Worker共用同一份私有 `api.env`、数据库、对象存储和记忆加密密钥。启用前先确认没有未知
待执行任务，再将 `NEXUSPILOT_WORKFLOW_EXECUTION_BACKEND=worker` 写入私有配置；历史inline
任务不自动转换为Worker任务。Worker使用SIGINT停止，允许既有取消与结果保存逻辑执行。

Python执行器使用 `deployments/production/nexuspilot-python-runtime.service`。
宿主 `nexus-python-runtime` 用户UID必须为10001，与API/Worker镜像相同；仅该宿主进程加入Docker组。
在 `/etc/nexuspilot/python-runtime.env` 指定已在目标主机构建的 `PYTHON_RUNTIME_IMAGE`。
任务状态保存在 `/var/lib/nexuspilot-python/workspaces`，私有Socket位于
`/run/nexuspilot-python-runtime/python.sock`，目录0700、Socket0600。API/Worker仅挂载此目录，
不获得Docker Socket、宿主工作目录或执行器配置。

任务镜像可以从目标主机已有且检查过的解析镜像离线构建：

```bash
docker build --network=none --pull=false \
  --build-arg BASE_IMAGE=YOUR_CHECKED_FILE_RUNTIME_IMAGE \
  -t YOUR_PYTHON_RUNTIME_IMAGE deployments/task-runtime
```

将明确允许的原生用户ID列表写入私有配置 `NEXUSPILOT_PYTHON_EXECUTION_USER_IDS`；没有通配符，
新增账号不会自动授权。模型执行限于现有Python工具，App和快速回复不因部署而获得代码执行权限。

确认现有文件执行器可用后，安装并启用Python服务及客户端启动单元：

```bash
install -m 644 deployments/production/nexuspilot-python-runtime.service /etc/systemd/system/
install -m 644 deployments/production/nexuspilot-runtime-clients.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now nexuspilot-python-runtime
systemctl enable --now nexuspilot-runtime-clients
```

`nexuspilot-runtime-clients.service`在两个宿主执行器创建Socket目录后重建API/Worker，
并等待API健康、Worker进程运行。这也处理重启后 `/run` 目录重新创建的情况；没有执行服务器重启演练
时，不能把依赖配置核对写成已验证整机重启。显式重启任何执行器后，同样重启此客户端单元以刷新挂载。
该单元停止时会停止API和Worker，执行前先处理运行中的请求。

手动Compose命令必须包含同一组overlay和profile：

```bash
docker compose --env-file /etc/nexuspilot/config/.env \
  -f deployments/compose/docker-compose.production.yml \
  -f deployments/compose/docker-compose.office.yml \
  -f deployments/compose/docker-compose.python.yml --profile worker ps
```

Python执行器没有自动删除历史目录，也不在未知调用后自动重跑代码。异常退出后先检查具体调用记录，
再明确启动；目录数量达到现有限制时仍需管理员维护。此Worker使用数据库轮询，不等同于RabbitMQ或
无人值守的通用长期任务调度。实际启用和直接验收范围见[当日部署记录](../../docs/implementation/server-deployment-20261101.md)。

## 6. 发布验收、备份与更新

按[首次上线清单](../../docs/implementation/initial-release-checklist.md#发布验收清单)验收，重点包括：匿名数据请求拒绝、A/B 双向隔离、所有 JSON 变体、上传与删除、模型 SSE、登录退出、服务端密钥不进入浏览器、外部看不到后台端口。Web 页面返回 200 或服务健康不等于这些检查已通过。

备份和恢复需同时包含数据库、MinIO 对象及必要配置，存放到主机之外并加密。准备阶段未配置你的远程备份目的地或自动续期系统。首轮可在维护窗口暂停应用写入和清理任务，完成数据库一致性备份及对应对象副本；在新的隔离环境恢复并验证后再开放用户。

更新时先备份和保留旧镜像，再执行兼容迁移、启动新应用。不要将默认启动命令改成每次自动迁移，不执行 `down -v`。回退应用前确认新旧数据库兼容；不自动降级 schema 或删除对象。

从迁移 `20261018_0024` 开始，新对话正文保存在 MinIO，SQL 保存对象引用；新应用兼容历史 SQL 正文，不自动批量改写历史记录。旧应用无法读取新产生的对象型正文，不能仅切回旧镜像。发布前必须保存同一停止写入窗口内的 MySQL、MinIO 和私有配置备份；若上线后已有新写入，先维护停写并保留这些数据，使用正文维护工具的恢复流程或经批准恢复匹配备份，不能直接覆盖新数据。数据库迁移和对象存储均需成功后才开放入口。

文件精确清理命令可由受控定时任务执行：

```bash
docker compose --env-file deployments/production/runtime/.env \
  -f deployments/compose/docker-compose.production.yml exec -T api \
  python -m nexuspilot_api.services.user_file_cleanup --limit 100
```

定时调度、告警接收、外部备份和证书续期仍需结合服务器确定。当前同步模型／工作流请求不能在重启后自动恢复，更新前需处理运行中的请求。
