# Render 上的规划 MCP + Neon（候选配置，未部署）

> Activity 版须先阅读[数据切换决策](activity-cutover.md)。禁止直接在单 Plan 旧库启动候选。

只把 **planning** 镜像放到 Render Web Service；时间线、活动、验收事实存 Neon PostgreSQL。Work/Validation Environment 保持独立、由外部总调度安排执行上下文；不要把执行器、密钥、素材库、SQLite 或编辑器带入规划镜像。

- 从审核通过的冻结提交构建仓库根 Dockerfile（现有白名单），命令见 [Render 示例](../ops/cloud/render.example.yaml)。不把示例自动命名为 Blueprint，不自动部署。Render 终止外部 TLS；容器只在平台提供的高位 `PORT` 监听。默认 TCP 监听检查不是业务验收；不新增匿名健康端点、HTTP 心跳、定时器或保活查询。
- 将**确实分配给该服务**的单一小写 `<service>.onrender.com` 填入 `STUDIO_CLOUD_HOST`，不加协议、端口、路径或通配符；不读取 Host/代理头来推断许可。缺值或非法值不启动。云端开放 `https://<host>/mcp` 和只读 `GET /workbench`，MCP 请求必须携带唯一正确的独立 `STUDIO_MCP_TOKEN`（私下生成的高熵 32+ 字符）。同平台其他租户不是可信域。
- 管理员通过现有 bearer 读取全局首页。单项目 Basic 保留独立的 STUDIO_VIEW_TOKEN 与 STUDIO_VIEW_PROJECT。请参阅[查看范围和授权](native-validation.md)。既有 owner 连接可保留 STUDIO_POSTGRES_DSN 和已验证的 PGOPTIONS。先核对业务 schema，禁止回落到旧 public。
- 原生宿主无 Origin，默认拒绝所有带 Origin 的请求。确有同源调用需求，才显式配置 `STUDIO_RENDER_ORIGIN=https://<同一精确服务主机>`（无尾斜线）；它不代替 bearer、不会放开跨域。不要启用通配 CORS。自定义域名不在本次范围内。
- 操作员私下添加 Secret File `planning.json`（容器读取 `/etc/secrets/planning.json`），参考 [规划模板](../ops/cloud/planning.example.json) 填仓库 ID、可信工具公钥与 modes，**不**传递执行签名私钥、Harness 令牌或本地路径。另在 secret 环境变量设置 `STUDIO_POSTGRES_DSN`：使用专用 Neon 数据库/角色、精确的 Neon 主机、`sslmode=verify-full`，显式使用 libpq 可读取的受信根证书（例如在此 Linux 镜像使用 `sslrootcert=/etc/ssl/certs/ca-certificates.crt`，生产须先验证证书链和域名）。不要把 DSN 或 token 放入 Git、命令历史或客户端 TOML；既有库迁移需另行授权与备份。
- 客户端真实入口：规划仍走 `studio` 的 stdio relay，在原 `codex_client.py planning` 后增加 `--render-host <精确主机>`；`studio_working_agent` 参数保持 `working_agent`，仍在回环检查监听进程用户。Windows 首次由同一用户在受保护的既有安装目录运行 `python control/codex_client.py planning --render-host <精确主机> --provision-render-token`，交互输入独立规划令牌。专用 CurrentUser DPAPI 密文绑定角色与主机，不重用本地规划/执行令牌；既有密文拒绝覆盖，换域或轮换时先安全退役该专用文件。不要在工作端设置公网参数；只需本地执行端时用其专属启动角色。
- 验证配置：`python control/check_clients.py <private-config.toml> --render-host <精确主机> --project <已授权项目>`。验证远端规划初始化、工具与只读工作台；同时单独核回环工作端。没有定时探测或自动重试写操作；冷启超时/回包丢失先读回业务状态。独立测试使用合成数据；本地测试不代表托管域名、Render 闲置/唤醒、Neon 配额/连接策略、Windows 账号 DPAPI 或宿主上线已经验证。

参考：[Render Web 服务](https://render.com/docs/web-services)、[Blueprint 字段](https://render.com/docs/blueprint-spec)、[Secret Files](https://render.com/docs/configure-environment-variables)、[Neon 连接](https://neon.com/docs/connect/connect-from-any-app)。不凭该模板宣称免费配额、账单状态或部署成功。Cloud Run 的原有独立模式仍在 [原说明](cloud-planning.md) 中。

### 在隔离 Linux 环境复核

在已安装规划依赖和支持 TLS 的 PostgreSQL 工具（`initdb`、`pg_ctl`）及 `openssl` 的环境中，先运行 `python -B -m unittest discover -s tests -p test_render_ingress.py -v`。再用 `STUDIO_TEST_RENDER_RESTART=1 python -B -m unittest discover -s tests -p test_render_cold_restart.py -v`：专用随机凭据、全新临时 PG 集群、验证证书的 PostgreSQL/HTTP 两段 TLS、真实两个不同的 planner 进程。它不会接受已有 DSN 或复用业务库。Windows DPAPI 的实际用户边界须在独立 Windows 验收环境验证。
