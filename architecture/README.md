# Nano Studio 架构检查

[架构设计](../docs/studio-design.md#运行时依赖方向)解释模块职责。[依赖规则](dependencies.toml)声明允许的直接导入。[顶层依赖图](generated/layers.md)、[一级模块图](generated/modules.md)和[V8 历史回归：Service 二级模块图](generated/services.md)展示代码实际使用的依赖。规则变更需要评审，生成器不会根据已有导入自动放宽规则。

[部署和交付](../docs/studio-design.md#部署和交付)说明规划、Working Agent和 Repository 的交互。图中 `Runtime` 展示运行时依赖，`Processes` 展示两个角色如何独立部署，`StoredContracts` 与 `Workspace` 区分时间线和执行者的工作现场。代码模块索引包含 V8 回归库与离线迁移代码，不作为第三个进程部署。

## 在仓库根目录运行

Python 3.11 及以上版本可直接执行静态检查，无需启动 MCP 或读取工程。运行测试还需要安装仓库依赖。安装 Node.js 可执行工作台组装检查。

```powershell
# 只读检查。违规、缺少声明、存在环或图表过期时返回非零状态。
python -B -m architecture

# 通过依赖检查后更新图表
python -B -m architecture --write

# 用独立进程检查入口实际加载的模块，并验证业务隔离
python -B -m unittest discover -s tests -p test_boundaries.py -v
python -B -m unittest discover -s tests -p 'test_business*.py' -v
```

## 如何修改依赖

1. 先确定模块职责。新增顶层包或脚本时登记到 `layers`。在 `temporal`、`spatial`、`application`、`domain` 或 `infrastructure` 下新增一级模块时，在对应的 `siblings` 表中声明允许直接导入的同层模块。在受约束的包内增加二级模块时，更新 `internal` 表。`public` 列出外部可直接导入的入口。`grants` 只授权明确的导入边。Working Agent 只使用自己的工作槽与操作系统文件锁；新运行时不导入 V8 服务注册表。
2. 检查权限范围。例如 `domain.pipelines` 可以依赖 `domain.acceptance`，但 `only` 限定它只能使用 `capabilities`。如果入口只需要读取历史证据，应复用 `application.previews.evidence`，避免加载实时渲染和服务。需要完全禁止的依赖在 `forbidden` 中声明。
3. 检查输出中的文件、行号和导入路径。先解决越界或循环依赖，再用 `--write` 刷新图表。提交前查看 `git diff -- architecture`。若职责边界有变化，同步更新架构设计并记录[架构决策](decisions/0001-dependency-checks.md)。

静态分析覆盖显式导入、相对导入、别名与函数内导入。按文件、受约束的二级模块、一级模块和层分别检测循环。V8 Service 的 Run 和 Session 仅供包内使用，不能相互导入或反向依赖适配器。公开入口仅限注册表、服务派发和加密凭证操作。应用层不能导入 `vault`、`store` 或适配器。详见[决策 0002](decisions/0002-service-runtime.md)与[凭证边界](decisions/0003-service-configuration.md)。动态注册、运行时插件和浏览器通信由隔离测试及集成测试覆盖。图中的 `mcp/` 是 Python 导入根目录，代码中导入的 `mcp` SDK 属于外部依赖。

## Structurizr 与持续集成

[workspace.dsl](workspace.dsl) 维护人员、调度者、工作台、MCP 和外部系统的关系。组件视图引用由规则生成的 `generated/components.dsl` 和 `generated/views.dsl`，展示顶层、两个运行时内部、三个原有分层内部以及 `infrastructure_services` 视图中允许的导入。每条边还受接口范围和禁止规则约束。

可用 [Structurizr](https://docs.structurizr.com/) 加载整个目录。以下命令只进行校验，无需启动服务。

```powershell
docker run --rm --network none -v "${PWD}/architecture:/work:ro" structurizr/structurizr:2026.09.19-noble validate -w /work/workspace.dsl
```

[GitHub Actions](../.github/workflows/architecture.yml) 在拉取请求及推送到 main 时检查规则、图表、Structurizr 模型和业务隔离。是否强制阻止合并由仓库的分支规则决定。

## 双进程的验证入口

| 边界 | 实现 | 反例 |
|---|---|---|
| 规划 | `temporal.models`、`store`、`lifecycle` | 即使已修订 Plan，历史提交继续按原版验收。降低人工门槛需要本机操作员 |
| 共享协议 | `exchange` | 请求拒绝未知属性，版本引用不能携带本机绝对路径 |
| Working Agent | `spatial.provider`、`editor` | 不得调用任务审批。只能复用已重置的现场。旧租约失效 |
| 仓库 | `spatial.repository` | 不能用新版本或指针替代缺失的 Git LFS 对象 |
| 迁移 | `transition` | 未定级的旧资源阻断导入。旧判定不授权新任务 |

运行 `python -B -m unittest discover -s tests -v`。设置 `STUDIO_TEST_BLENDER` 后，`test_split_mcp.py` 除了文本和 LFS 也会验证原生场景。配置 Host、Playwright 与 Chrome 后使用 `tests/verify_planning_host.py` 复验新工作台。旧版隔离夹具 `tests/v8_fixture.py` 只注册在回归测试中。

## V8 回归参照

Project Plan 与跨 Project Review 都通过现有 application.projects 模块实现；Plan 复用 Pipeline Schema 和编译器，Review 投影复用领域层 Task 转移、CheckResult 及依赖解析。Plan 与 Review 本身不依赖运行实例、调度器或资源注册表。

Plan 定义使用既有 infrastructure.storage.versions 的隔离索引和版本引用保存 virtual Plan.json；project_manifest 负责 Plan 归档与当前清单关联，Task 的 Validation 仅记录历史 commit 与 Checkpoint IDs，不增加运行环境或审计账本。


## Workspace Instance：源码与检查点

| 要核对的事实 | 权威位置 | 反例 |
|---|---|---|
| Task 的源基线 | `Schema/project.py`、`application/tasks/lifecycle.py`；`fileId + gitCommit` | 开关实例不应改写 Task；B 选择 V2 不得改变 C 的 V1 |
| 编辑现场与名额 | `infrastructure/services/sessions/` 持实例；`infrastructure/services/resources.py` 仲裁实际容量；`dispatch.py` 只选技术路由 | 多个 Endpoint 指向同一台机器不能多占，旧 token 不能改动新租约 |
| Save 与交付 | `application/source_saves.py` 固化源，`application/tasks/validation.py` 固化送验文件 | Save 不是发布；未保存状态不是交付 |
| 回收后审核 | `application/previews/artifact.py` 的 `read_submission` 按 Validation 读原字节；`application/export.py` 下载已发布版本 | 审核不能打开 Editor、切到当前 Plan 或依赖临时目录 |

在隔离环境中运行 `tests/test_blender_instances.py`、`tests/test_resource_leases.py` 和 `tests/test_workspace_source_delivery.py`；真实 Host 入口由 `STUDIO_REVIEW_ONLY=1` 的 `tests/test_ui.py` 覆盖。配置迁移和手工复验参见[服务配置](../docs/service-configuration.md#resource-注册和旧目录迁移)。

**真实原生复验（单独运行）。** `python -B tests/verify_blender_workspace_native.py --dry-run` 只校验临时工程与测试 Plan。允许使用本机 Blender 时，改传 `--run-native --blender-exe <blender.exe> --community-source <已有社区插件目录>`。它使用测试方块和原生 OBJ 导出，不渲染：A 保存 V2、导出 E1；B 选择 V2 并产生未保存修改；C 固定 V1。销毁实例、删除暂存输出后，检查 E1 原字节、哈希、提交时的 Plan/Checkpoint、发布下载，以及 Editor 启动次数。不要传入生产项目目录。
