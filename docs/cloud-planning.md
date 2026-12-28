# 云端规划 / 验收（候选部署，尚未实机验证）

> Activity 版须先阅读[数据切换决策](activity-cutover.md)。禁止直接在单 Plan 旧库启动候选。

Render Web Service + Neon 的可选部署适配见 [Render 规划入口](render-planning.md)。

云端部署 Planning MCP 与同一进程的只读工作台。通过 `studio_workbench_open` 打开 MCP App。管理员可使用已有规划 bearer 读取 [全局项目进度](native-validation.md)，浏览器只读账号按显式配置的范围查看。工作、验收与临时工作区在本机运行。

## 必要资源与信任

- PostgreSQL：个人环境可沿用原 owner 连接，通过 PGOPTIONS 选定业务 schema。owner 仍有权限读写旧表和原档。运行进程从 `STUDIO_POSTGRES_DSN` 取得连接串，并由 `psycopg` 验证 TLS 主机名、证书链（云端必须指定 `sslmode=verify-full`，由服务商 CA 和 libpq 版本决定 `sslrootcert` 参数；若需专用 CA，通过受控挂载提供）。不要把 DSN 放进规划配置、镜像、命令行或客户端。适用于标准 PostgreSQL 托管服务（如 Neon / Supabase / Cloud SQL）的直接连接；部署前验证可达性、IPv4/IPv6、认证、证书、DDL、事务级 advisory lock、identity 列及 TEXT 原样往返。尤其不要使用 statement-mode pooler；事务池模式也必须在实际服务商独立验证，不假定兼容。
- 参照 `ops/cloud/planning.example.json`。publicKeys 提供验签公钥列表，profiles 仅声明能力和使用规则。旧的 attestors 及会话字段从新配置中移除，勿传任何本机签名私钥。
- 令牌为独立随机 32+ 字符的 bearer，只有授权客户端可见；每个可访问端点的客户端能操作该规划配置的所有授权仓库。若需多租户隔离，为其创建独立端点/库/账户/密钥。保留人工批准的专用操作员数据库渠道，限制到授权操作员，不做远程 MCP 工具。运行容器不持有执行侧签名私钥或 Harness token。
- Cloud Run：由平台 HTTPS ingress 终止 TLS，将流量转发至容器的 `PORT`。只有精确的 `STUDIO_CLOUD_HOST`（实际服务的 .run.app 或已映射 .cloud.run 主机名，不含协议、端口、路径）被允许。管理网页在 `GET /workbench`，MCP 服务在 `https://<host>/mcp`，每个请求必须有唯一正确的 Authorization bearer；拒绝 Origin、错 Host、重复 Host/Auth，默认拒绝其他路径。显式启用的 GET /workbench 使用独立 Basic 授权，禁止写操作。容器内 HTTP 不是公共 TLS 服务；不要把此模式直接运行在普通可访问 IP、虚拟机裸端口或其他未经审核的反向代理上。原本机 `--port` 模式仍只绑定 127.0.0.1。

## 操作员部署计划（未执行）

1. 按正式迁移流程停写并验证 PostgreSQL 历史库，另做隔离合成项目测试；不以空库覆盖旧库。取得 QA 对冻结 commit/tree 的通过证据。
2. 对于标准 Google Cloud 项目，从冻结 checkout 构建仓库根 `Dockerfile`（Python 3.13、精简 planning 依赖），发布到授权私有镜像库并锁定 digest。白名单 `.dockerignore` 防止旧档、内容仓、密钥和本机状态进入 build context；镜像仅复制 planning 运行代码，不含空间执行端或操作员入口。镜像构建、实际部署及收费服务使用均需另行授权。
3. 在 Secret Manager 建立独立版本的配置文件、DB DSN、bearer；赋予独立运行服务账户所需 secret accessor，不赋予广泛项目权限。通过私有配置挂载和 secret 环境变量注入，禁止输出明文。准备 `ops/cloud/service.example.yaml` 的私有副本，填写真实名称与版本；不要签入仓库。
4. 配置 minScale=0、service/revision maxScale=1、单进程及 containerConcurrency=4（数据库事务序列化）。Cloud Run 可能在尖峰或维护期间短暂超过上限；数据库锁不是容器数量锁，但会保护并发写入。不得视 maxScale 为绝对费用上限。[Cloud Run 配置说明](https://docs.cloud.google.com/run/docs/configuring/max-instances)。更新时先停写，避免旧、新华 revision 重叠运行；数据库锁仍提供并发保护。记录 Cloud Run 实际 URL：首次 URL 未知可用不可访问的占位 .run.app host 启动，禁止流量放行，再换为准确 host 并重新部署。验证只有预期 revision 接流量。不要使用 wildcard host。
5. 选择平台级 IAM：若客户端支持 Google identity token 以及独立的 MCP Authorization bearer，则保留 Cloud Run IAM 校验（平台可通过 X-Serverless-Authorization 接收其专用令牌）。如客户端只支持 MCP 专用 bearer，经过操作员安全评审后才可开放 Cloud Run invoker，应用层仍强制验证 bearer。禁止为了宿主接通取消 bearer 或 Host/Origin 检查。这不是 OAuth 自动发现端点。
6. TCP startup probe 只说明已监听（进程在 PG 初始化后开放端口）。业务健康通过有权限的 initialize、只读项目查询验证（项目的 `activities` 是各活动目的及其 `threads`（原生讨论引用）的只读投影，不传输聊天内容。通过 `activity_create` 与 `activity_add_thread` 登记活动及讨论会话，不修改 Plan 或 Task，也不触发对话或模型调用；生产任务可显式关联活动，多个活动间不自动猜测归属），不添加无认证状态页。每个 Store 事务重连；响应丢失先读状态，相同提交／验收事实可幂等重放，不自动重启模型或新建任务。通过真正的客户端进行 HTTPS MCP initialize、tools/list、resources/read、只读 workbench；负例确认无令牌/错令牌/错 Host/Origin/旧 Service 路由/人工审批/执行端无效；随后在隔离项目执行任务生命周期、并发、回滚及 scale-to-zero 后持久读回。不要仅凭健康状态或直接 HTTP 请求宣称宿主 MCP App 已挂载。App HTML 由宿主渲染，从父宿主接收只读投影；不直接向云服务发起带凭证浏览器请求。

Cloud Run、镜像构建/存储、Secret Manager、数据库连接额度及托管数据库可能计费；没有账号、区域、账单或当日免费额度证据，不宣称零费用或已具备资格。对真实连接方式、公网入口安全、平台部署限制、宿主自定义 MCP 和可用额度的最终验证尚未完成。本候选没有创建项目、购买、部署或修改客户端。


## Antigravity Remote / Starter Tier 的候选路线

Google [Antigravity Apps 官方说明](https://antigravity.google/docs/apps/) 将 Remote 的符合条件个人 Pro/Ultra 账号及 Starter Tier 项目区分于本地会话和标准付费 Cloud 项目；前者项目的最多 10 个 live apps 配额与其他支持的 Google 工具共享，而非各自 10 个。Starter Tier 配置包括 scale-to-zero 和每 service 单实例，支持预构建文件的 Python 3.13/3.14 直接上传（不是服务器端 Docker 构建）。可用性仍受账号、区域和项目资格约束。

- **Antigravity Remote / Starter 尝试**：取得授权后在 Remote 环境连接同一合资格 Google 账号，先只核实项目 quota、部署模式与 secrets 能力。在隔离的 Linux 环境执行 `python ops/cloud/stage_starter.py <checkout> <full-commit> <new-absolute-dir>`，从冻结的 Git 对象白名单生成 staging（不复制源码树、SQLite、Git、本机工作流、迁移工具、私有配置或密钥）。在 staging 根，使用匹配 Starter Linux ABI 的 Python 3.13，从审核过的离线 wheel 集执行 `python -m pip install --no-index --only-binary=:all: --find-links=<wheels> -r requirements.txt --target vendor`，保留 vendor/，使用启动命令 `python -B main.py`。私下确认平台可提供运行期配置/secret 注入及准确生成的 HTTPS 主机名；只允许一个经操作员核对的主机名，不接受通配符。不能把 Secret Manager、任意 IAM、直接 PostgreSQL 连接或自定义容器上传视作 Starter 自动授权功能。
- Firebase Data Connect（现 SQL Connect）实际以 Cloud SQL for PostgreSQL 为数据库。官方说明支持直接 SQL 客户端通过适当 Cloud SQL IAM 和数据库权限连接（[数据库管理](https://firebase.google.com/docs/sql-connect/manage-services-and-databases)）。我们需要能从 Cloud Run planner 访问的真实 PostgreSQL DSN、TLS 完整验证、schema 创建和事务权限，而非 GraphQL/SDK 连接器 URL。按 Antigravity 的官方说明，AI Studio 导出的直接 Cloud SQL 数据库不能冒作此 SQL Connect 集成。试用版连接限制、账号配额、CA、独立服务角色、允许的网络/secret 存放方式及本程序在该配置上的行为未实测；不准用任意公共数据库、放宽连接/TLS、将 PostgreSQL 改回本地文件或 Firestore 来凑成部署结果。若通过安全评审仅能使用标准 Cloud SQL 项目，则走前述标准 Google Cloud 路线，另行审批收费。
- [SQL Connect 定价](https://firebase.google.com/docs/sql-connect/pricing) 区分 Spark 限时数据库试用及 Blaze 连结账单的限时试用，均非永久免费 PostgreSQL。Spark 试用到期后可能归档并删除数据；不得在没有可验证备份/迁移计划时把业务历史托付给试用实例。平台费、数据库试用状态/到期日期、收费升级或备份条件均由操作员核实，不宣称任一优惠适用于当前账户。

如果资格、端点、秘密注入、数据库原生连接、测试宿主挂载或额度控制不满足，保留本机配置并报告未部署。没有凭证或秘密落盘的工作区才能进入远程上传。正常启动、预构建依赖验证与生产账号授权是不同的验收项。

### 网页记住登录

公网工作台使用独立的 `STUDIO_VIEW_TOKEN` 和 `STUDIO_VIEW_PROJECT`（只读范围）。用户通过 `/workbench` 登录表单输入账号 studio 与原有查看密码，HTTPS 签名 Cookie 仅保存在本设备、固定有效 30 天，支持退出清除。Cookie 的签名绑定服务 Host 和项目范围，不携带密码，不接受 URL 参数，不能访问 MCP API；更换查看密码或范围后旧 Cookie 失效。原有 Basic 和管理 Bearer 仍适用于明确的程序请求。
