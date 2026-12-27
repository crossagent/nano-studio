workspace "Nano Studio" "项目时间线与工作现场分开部署" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部调用 Agent" "选择任务、工作者、复核人和交付时机"
        native = softwareSystem "本机原生编辑器"
        harness = softwareSystem "外部 Agent Harness" "独立推理、工作环境、额度和签名交付；云是其部署细节"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "只读项目、验收和交付版本" "MCP App"
            planning = container "规划与验收 MCP" "管理标准和提交事实，调度在 Nano 外部" "Python / Streamable HTTP" {
                project = component "Project" "目标、逻辑仓库引用"
                activity = component "Activity" "明确目的，可启动多个独立计划"
                membership = component "Activity–Thread 成员" "仅保存显式选择的讨论来源"
                thread = component "原生 Thread 引用" "以 Harness、scope、session 标识；聊天留在宿主"
                profiles = component "Settings" "工作与验收共用静态 Profile"
                templates = component "Pipeline" "可选模板和 JSON 导出"
                plan = component "Plan" "PostgreSQL 不可变历史版本"
                requirements = component "Checkpoint" "目标、制作标准、验收标准、能力和文件逻辑用途"
                tasks = component "Task" "实际文件绑定、提交时计划版本、交付与验收"
                handoff = component "外部交接（冻结）" "冻结 requestDigest 与 contextDigest；可选 Thread 来源不要求可读；无正文"
            }
            storage = container "时间线" "Plan、Pipeline、Checkpoint、Task 管理事实唯一来源" "PostgreSQL"
            worker = container "Agent MCP：工作与验收" "共用 agent_* 工具；按已选角色处理冻结的 WorkRequest" "Python / Streamable HTTP" {
                work = component "Working Agent 角色" "制作、保存和导出固定文件版本；不批准验收"
                validation = component "Validation Agent 角色" "只读冻结的提交，按该次标准逐项判断；不写交付"
                wi = component "Workspace Instance" "临时承接、版本、原生编辑器、资源租约"
                adapter = component "Repository 端口" "读取固定版本，Save 和 Export 各自产生版本"
            }
            repository = container "Repository" "仅存创作文件与交付版本" "Git + LFS"
            api = container "代码模块索引" "用于静态导入检查，含离线迁移与回归库，不单独部署" "Python" {
                !include generated/components.dsl
            }
        }
        operator -> client "查看版本和验收"
        operator -> scheduler "选择目标与交付"
        operator -> planning "本机确认人工门槛"
        scheduler -> planning "请求需求、冻结交接摘要，提交版本和外部判定" "MCP"
        scheduler -> harness "原生 send / 调用直接递送 request、handoff 和独立正文"
        scheduler -> worker "分别选择 work 与 validation（Self / external），调用同一份工具协议" "MCP"
        client -> planning "请求项目快照"
        planning -> storage "事务保存"
        worker -> native "工作现场拥有原生工具；调用者可在当前会话操作"
        worker -> harness "接收方本机校验冻结任务与直接收到的正文摘要"
        harness -> repository "工作时发布源和导出版本；验收时只读指定提交"
        worker -> repository "版本引用"
        activity -> plan "启动独立版本化计划"
        plan -> templates "选定已批准的版本"
        templates -> storage "保存可复用标准"
        scheduler -> profiles "只读查询角色能力"
        project -> activity "拥有 0..N 个 Activity"
        activity -> membership "一个 Activity 可有多个 Thread 成员"
        membership -> thread "引用一个原生 Thread；同一 Thread 可参与多个 Activity"
        tasks -> activity "通过 Plan 关联目的"
        plan -> requirements "定义"
        tasks -> plan "引用提交时版本"
        tasks -> requirements "按角色投影 WorkRequest，工作端仅制作标准，验收端仅提交版本的验收标准"
        tasks -> handoff "外部角色按尝试冻结交接"
        handoff -> membership "可选来源引用须为选定 Activity 成员"
        tasks -> storage "保存审核历史"
        work -> adapter "读取输入；保存源、导出固定版本"
        validation -> adapter "仅读取提交时固定的文件版本"
        wi -> adapter "固定输入和导出版本"
        wi -> native "仅制作需要编辑器"
        adapter -> repository "读取或发布"
        deploymentEnvironment "Isolated" {
            primaryCopy = deploymentGroup "Home local checkout"
            replicaCopy = deploymentGroup "Provider local checkout"
            home = deploymentNode "Home" {
                containerInstance planning primaryCopy
                containerInstance storage primaryCopy
                containerInstance worker primaryCopy
                containerInstance repository primaryCopy
            }
            replica = deploymentNode "独立工作者" {
                containerInstance worker replicaCopy
                containerInstance repository replicaCopy
            }
        }
    }
    views {
        systemContext studio "Context" {
            include *
            autoLayout lr
        }
        container studio "Runtime" {
            include *
            exclude api
            autoLayout lr
        }
        component planning "StoredContracts" {
            include *
            autoLayout lr
        }
        component worker "Workspace" {
            include *
            autoLayout lr
        }
        deployment studio "Isolated" "Processes" {
            include *
            autoLayout lr
        }
        styles {
            element "Element" {
                color #16324c
                stroke #5281a3
                background #eef5fa
            }
            element "Software System" {
                background #214862
                color #ffffff
            }
            element "Person" {
                shape person
                background #1b6058
                color #ffffff
            }
            element "Deployment Node" {
                background #ffffff
                stroke #71859b
            }
        }
        !include generated/views.dsl
    }
}
