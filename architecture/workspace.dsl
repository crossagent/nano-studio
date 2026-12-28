workspace "Nano Studio" "项目时间线与工作现场分开部署" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部总调度 Agent" "选择执行者、上下文和资源，可先后使用同一或不同 Agent"
        harness = softwareSystem "Worker Harness" "外部执行 Agent 的宿主，直接使用 Editor MCP 与原生工具"
        editor = softwareSystem "Editor MCP" "Blender、Unreal 等专业编辑工具；由 Harness 直接调用"
        native = softwareSystem "本机原生编辑器与工具"
        ue = softwareSystem "本机 UE 引擎与录制器" "由 Validation Tools（MCP）进程内的 ue_level_validation 能力模块按 Windows Job 启停"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "独立 Project / Activity / Plan / Task 页面；各视图按授权投影" "MCP App / HTTPS GET"
            planning = container "规划 MCP" "管理标准和提交事实，调度在 Nano 外部" "Python / Streamable HTTP" {
                project = component "Project" "目标、逻辑仓库引用"
                activity = component "Activity" "沟通背景和原生 Thread 引用，可启动零或多个独立计划"
                membership = component "Activity–Thread 成员" "仅保存显式选择的讨论来源"
                thread = component "原生 Thread 引用" "仅活动引用，聊天留在宿主"
                profiles = component "Settings" "手工能力声明和 Preferred / Allowed / Forbidden 规则"
                templates = component "Pipeline" "可选模板和 JSON 导出"
                plan = component "Plan" "PostgreSQL 不可变历史版本"
                requirements = component "Checkpoint" "目标、制作与验收标准、文件用途与依赖；不绑定工具"
                tasks = component "Task" "实际文件、提交版本、签名结果与 Success / Fail"
            }
            storage = container "时间线" "Plan、Pipeline、Checkpoint、Task 管理事实唯一来源" "PostgreSQL"
            worker = container "Working Tools (MCP)" "Standard Git delivery workflow spine" "Python / MCP" {
                work = component "Work spine" "Describe, init, call/status, save, deliver or cancel"
                wi = component "Workspace instance" "Temporary detached worktree and editor lease"
                adapter = component "Repository access" "Pinned reads and immutable deliveries"
            }
            validator = container "Validation Tools (MCP)" "Standard observation/report spine with pluggable capability modules" "Python / MCP" {
                validation = component "Validation spine" "Describe, preflight, init, read_artifact, validate, deliver or cancel"
                reader = component "Artifact review" "Observe pinned bytes and read bounded UTF-8 excerpts"
                ue_cap = component "UE capability module" "In-process ue_level_validation evidence collector"
            }
            repository = container "Repository" "仅存创作文件与交付版本" "Git + LFS"
            api = container "代码模块索引" "只检查当前源码的显式导入，不单独部署" "Python" {
                !include generated/components.dsl
            }
        }
        operator -> client "查看版本和验收"
        operator -> scheduler "选择目标与交付"
        operator -> planning "本机确认人工门槛"
        scheduler -> planning "按角色读取标准，登记结果及文件版本" "MCP"
        scheduler -> harness "原生调用或直接交接任务；可由同一或不同 Agent 执行"
        harness -> editor "直接使用专业编辑器能力" "MCP"
        harness -> native "直接使用原生工具"
        harness -> worker "按角色调用标准 Working Tools（MCP）流程" "MCP"
        harness -> validator "按角色调用标准 Validation Tools（MCP）流程" "MCP"
        ue_cap -> ue "进程内直接启动与回收" "Windows Job"
        client -> planning "授权范围内的项目快照"
        operator -> work "使用工作端提供的编辑交互（若有）"
        operator -> validation "使用验收端提供的核验交互（若有）"
        work -> wi "制作端临时使用"
        validation -> reader "只读使用固定版本"
        validation -> ue_cap "按能力按需调用"
        planning -> storage "事务保存"
        worker -> native "仅在已配置的工作区能力中调用所需原生工具"
        worker -> repository "版本引用"
        activity -> plan "启动独立版本化计划"
        plan -> templates "选定已批准的版本"
        templates -> storage "保存可复用标准"
        scheduler -> profiles "只读查询角色能力"
        project -> activity "拥有 0..N 个 Activity"
        activity -> membership "一个 Activity 可有多个 Thread 成员"
        membership -> thread "引用讨论来源"
        tasks -> activity "通过 Plan 关联目的"
        plan -> requirements "定义"
        tasks -> plan "引用提交时版本"
        tasks -> requirements "按角色投影 WorkRequest，工作端仅制作标准，验收端仅提交版本的验收标准"
        tasks -> storage "保存提交、验收和人工结论"
        work -> adapter "读取输入、保存源和交付固定版本"
        reader -> repository "仅读取提交时固定的文件版本"
        wi -> adapter "固定输入和交付版本"
        wi -> native "编辑或只读检查"
        adapter -> repository "读取或发布"
        deploymentEnvironment "Isolated" {
            primaryCopy = deploymentGroup "Home local checkout"
            replicaCopy = deploymentGroup "Remote tools checkout"
            cloud = deploymentNode "Planning service" {
                containerInstance planning primaryCopy
            }
            db = deploymentNode "PostgreSQL service" {
                containerInstance storage primaryCopy
            }
            home = deploymentNode "Local role hosts" {
                containerInstance worker primaryCopy
                containerInstance validator primaryCopy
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
        component validator "Validation" {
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
