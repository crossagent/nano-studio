workspace "Nano Studio" "生产工具、状态维护和外部决策的边界" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部调度者与 Agent" "选择任务、输入版本与交付时机"
        native = softwareSystem "原生制作工具与外部服务"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "Editor View 展示 Task Workspace 中的 Target 与原生预览" "MCP App"
            api = container "Studio MCP" "执行请求、校验规则和维护状态" "Python" {
                !include generated/components.dsl
            }
            storage = container "工程与历史版本" "保存 Project Manifest、任务源、候选和交付版本" "文件系统与 Git"
        }
        operator -> client "查看工程和验收依据"
        operator -> scheduler "安排生产与确认交付"
        scheduler -> api "选择 Task 和 Service" "MCP"
        client -> api "读取任务工作区和编辑对象并请求预览" "MCP"
        api -> storage "读写状态和版本"
        api -> native "Service 选择接入点并通过 Adapter 调用原生工具"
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
