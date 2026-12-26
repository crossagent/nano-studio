workspace "Nano Studio" "生产工具、状态维护和外部决策的边界" {
    model {
        operator = person "制作与验收人员"
        scheduler = softwareSystem "外部调度者与 Agent" "选择任务、输入版本与交付时机"
        native = softwareSystem "原生制作工具与外部服务"
        studio = softwareSystem "Nano Studio" {
            client = container "工作台" "制作显示可编辑源；Review 读取独立交付版本与当时的 Plan，不重建 Editor" "MCP App"
            api = container "Studio MCP" "无状态 Service 执行当前请求；Task 固定 Source File 和交付条件，不持 Instance ID" "Python" {
                !include generated/components.dsl
            }
            storage = container "工程与历史版本" "Save 固化可编辑 Source File；Exporter 和 Validation 固定独立交付及 Plan / Checkpoint 关联" "文件系统与 Git"
            runtime = container "Workspace Instance" "临时编辑现场拥有当前 Task 关联、Resource 租约、打开的源版本和脏状态；可解绑、复用或回收" "原生编辑进程"
        }
        operator -> client "查看工程和验收依据"
        operator -> scheduler "安排生产与确认交付"
        scheduler -> api "选择 Task 和 Service" "MCP"
        client -> api "读取 Task 的可编辑源并请求原生预览" "MCP"
        api -> storage "Save 和交付固化版本；Review 直接读取当时的文件与 Plan"
        api -> runtime "申请实际 Resource，通过临时租约操作实例"
        runtime -> native "Endpoint 只负责认证与真实连接"
        api -> native "无常驻状态的操作不要求编辑器或 Git 工作副本"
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
