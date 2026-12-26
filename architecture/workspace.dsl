workspace "Nano Studio" "项目时间线与工作现场分开部署" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部调用 Agent" "选择任务、工作者、复核人和交付时机"
        native = softwareSystem "本机原生编辑器"
        harness = softwareSystem "外部 Agent Harness" "独立推理、工作环境、额度和签名交付；云是其部署细节"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "只读项目、验收和交付版本" "MCP App"
            planning = container "规划与验收 MCP" "Pipeline 实例化 Plan，Checkpoint 产生 Task" "Python / Streamable HTTP" {
                plan = component "Project 与 Plan" "起止目标、多仓库绑定、可变 Plan 的不可变版本"
                requirements = component "Checkpoint" "Goal 与 Criteria。执行需求和验收需求共享 File、Ability、Ability Level"
                tasks = component "Task" "目标、版本化交付和历次验收。固定提交时 Plan，不持有工作区"
            }
            storage = container "时间线" "Plan、任务和判定记录" "SQLite"
            worker = container "Working Agent MCP" "接受需求、报告状态、取消和交付；工作者持有工作现场" "Python / Streamable HTTP" {
                wi = component "Workspace Instance" "临时承接、版本、原生编辑器、资源租约"
                adapter = component "Repository 端口" "读取固定版本，Save 和 Export 各自产生版本"
            }
            repository = container "Repository" "独立于 Project 的持久文件和版本" "Git + LFS"
            api = container "代码模块索引" "用于静态导入检查，含离线迁移与回归库，不单独部署" "Python" {
                !include generated/components.dsl
            }
        }
        operator -> client "查看版本和验收"
        operator -> scheduler "选择目标与交付"
        operator -> planning "本机确认人工门槛"
        scheduler -> planning "请求需求，提交版本和外部判定" "MCP"
        scheduler -> worker "选择提供者并调用语义能力" "MCP"
        client -> planning "请求项目快照"
        planning -> storage "事务保存"
        worker -> native "工作现场拥有原生工具；调用者可在当前会话操作"
        worker -> harness "独立部署可委托自己的 Harness，同一执行契约"
        harness -> repository "发布自己的源和导出版本"
        worker -> repository "版本引用"
        plan -> requirements "定义"
        tasks -> plan "引用提交时版本"
        tasks -> requirements "投影 WorkRequest"
        tasks -> storage "保存审核历史"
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
