workspace "Nano Studio" "生产工具、状态维护和外部决策的边界" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部调度者与 Agent" "选择任务、输入版本与交付时机"
        native = softwareSystem "原生制作工具与外部服务"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "在宿主中展示工程状态和预览" "MCP App"
            api = container "Studio MCP" "执行请求、校验规则和维护状态" "Python" {
                !include generated/components.dsl
            }
            storage = container "工程与历史版本" "保存工程、任务和文件版本" "文件系统与 Git"
        }
        operator -> client "查看工程和验收依据"
        operator -> scheduler "安排生产与确认交付"
        scheduler -> api "发起明确操作" "MCP"
        client -> api "请求数据和预览" "MCP"
        api -> storage "读写状态和版本"
        api -> native "执行指定的服务调用与原生渲染"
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
