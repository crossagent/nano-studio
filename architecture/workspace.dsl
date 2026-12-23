workspace "Nano Studio" "生产工具、状态维护和外部决策的边界" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部调度者与 Agent" "选择任务、输入版本与交付时机"
        native = softwareSystem "原生制作工具与外部服务"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "Editor View 展示 Task 可编辑源、可用操作与原生预览" "MCP App"
            api = container "Studio MCP" "Pipeline 声明 AssetType，Task 引用 Editable Source，按类型和文件汇总进度" "Python" {
                !include generated/components.dsl
            }
            storage = container "工程与历史版本" "保存 Project Manifest、按 fileId 和 gitCommit 固定的任务源、候选和交付版本" "文件系统与 Git"
        }
        operator -> client "查看工程和验收依据"
        operator -> scheduler "安排生产与确认交付"
        scheduler -> api "选择 Task 和 Service" "MCP"
        client -> api "读取 Task 的可编辑源并请求原生预览" "MCP"
        api -> storage "读写工程状态与文件版本，本机 Adapter 按需检出 Git 工作副本"
        api -> native "Service 选择接入点，Adapter 按需准备 Workspace 并调用工具"
    }
    views {
        systemContext studio "Context" {
            include *
            autoLayout lr
        }
        container studio "Runtime" {
            include *
            autoLayout lr
        }
        !include generated/views.dsl
    }
}
