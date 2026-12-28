workspace "Nano Studio" "项目时间线与工作现场分开部署" {
    model {
        operator = person "制作与验收人员"
        harness = softwareSystem "Task Agent" "按当前阶段操作，直接使用 Editor MCP 与原生工具"
        editor = softwareSystem "Editor MCP" "Blender、Unreal 等专业编辑工具；由 Task Agent 直接调用"
        native = softwareSystem "本机原生编辑器与工具"
        ue = softwareSystem "本机 UE 引擎与录制器" "独立的 UE 与录像工具"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "独立 Project / Activity / Plan / Task 页面；各视图按授权投影" "MCP App / HTTPS GET"
            planning = container "规划 MCP" "记录标准、文件、状态和结果" "Python / Streamable HTTP" {
                project = component "Project" "目标、逻辑仓库引用"
                activity = component "Activity" "沟通背景和原生 Thread 引用，可启动零或多个独立计划"
                membership = component "Activity–Thread 成员" "仅保存显式选择的讨论来源"
                thread = component "原生 Thread 引用" "仅活动引用，聊天留在宿主"
                profiles = component "Settings" "手工能力声明和 Preferred / Allowed / Forbidden 规则"
                templates = component "Pipeline" "可选模板和 JSON 导出"
                plan = component "Plan" "PostgreSQL 不可变历史版本"
                requirements = component "Checkpoint" "目标、制作与验收标准、文件用途与依赖；不绑定工具"
                tasks = component "Task" "Working / Validating / Success / Fail / Cancelled，文件绑定与签名结果"
            }
            storage = container "时间线" "Plan、Pipeline、Checkpoint、Task 管理事实唯一来源" "PostgreSQL"
            workflow = container "Task Workflow" "统一阶段切换、提交、收尾与取消" "Python / MCP" {
                wi = component "Workspace Instance" "Git task 分支与稀疏 worktree"
                adapter = component "Repository access" "Pinned reads and immutable deliveries"
            }
            repository = container "Repository" "仅存创作文件与交付版本" "Git + LFS"
            api = container "代码模块索引" "只检查当前源码的显式导入，不单独部署" "Python" {
                !include generated/components.dsl
            }
        }
        operator -> client "查看版本和验收"
        operator -> harness "选择目标与交付"
        operator -> planning "本机确认人工门槛"
        harness -> planning "按任务状态读取标准，登记结果及文件版本" "MCP"
        harness -> editor "直接使用专业编辑器能力" "MCP"
        harness -> native "直接使用原生工具"
        harness -> workflow "按当前阶段使用同一入口" "MCP"
        harness -> ue "直接录制并核验"
        harness -> repository "原生读取固定版本" "Git / LFS"
        client -> planning "授权范围内的项目快照"
        planning -> storage "事务保存"
        workflow -> repository "版本引用"
        activity -> plan "启动独立版本化计划"
        plan -> templates "选定已批准的版本"
        templates -> storage "保存可复用标准"
        client -> profiles "显示手工填写的偏好"
        project -> activity "拥有 0..N 个 Activity"
        activity -> membership "一个 Activity 可有多个 Thread 成员"
        membership -> thread "引用讨论来源"
        tasks -> activity "通过 Plan 关联目的"
        plan -> requirements "定义"
        tasks -> plan "引用提交时版本"
        tasks -> requirements "按状态读取制作标准或提交时的验收标准"
        tasks -> storage "保存提交、验收和人工结论"
        wi -> adapter "固定输入和交付版本"
        adapter -> repository "读取或发布"
        deploymentEnvironment "Isolated" {
            cloud = deploymentNode "Planning service" {
                containerInstance planning
            }
            db = deploymentNode "PostgreSQL service" {
                containerInstance storage
            }
            home = deploymentNode "Local Task Workflow" {
                containerInstance workflow
                containerInstance repository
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
        component workflow "Workspace" {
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
