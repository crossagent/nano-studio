"""Synchronous Blender operations with an optional temporary Workspace Instance lease."""

from Schema.common import TASK_ID

ACTIONS = {
    "begin": ([], ["source"]),
    "status": ([], []),
    "execute": (["session", "revision", "code"], ["data"]),
    "read": (["session", "result_id", "offset"], ["revision"]),
    "inspect": (["session"], ["revision", "mesh", "offset", "limit"]),
    "capture": (["session", "revision"], ["yaw"]),
    "save": (["session", "revision", "candidate"], []),
    "release": (["session", "revision"], []),
    "discard": (["session", "revision"], []),
    "destroy": (["workspace_instance_id"], []),
}
BLENDER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["task_id"],
    "description": "省略 action 为单次脚本。begin 打开任务场景，status 查询。execute 修改，inspect 分页读网格，"
                   "capture 原生预览当前状态，save 持久化源版本并继续。release 解绑干净实例，discard 放弃修改。destroy 销毁空闲实例。",
    "properties": {
        "task_id": {"type": "string", "pattern": TASK_ID.pattern},
        "code": {"type": "string", "pattern": r"\S", "maxLength": 200000},
        "ephemeral": {"type": "boolean", "description": "单次脚本仅返回文本，临时文件不保留，不建立 Git 工作副本。"},
        "source": {"type": "string", "minLength": 1,
                   "description": "任务 .blend 源 ref 或 candidate:名称。省略时使用绑定源，无绑定时新建。"},
        "action": {"enum": list(ACTIONS)},
        "session": {"type": "string", "pattern": "^[a-f0-9]{32}$",
                    "description": "当前任务租约令牌；不等于可跨任务复用的 workspace_instance_id。"},
        "workspace_instance_id": {"type": "string", "pattern": "^[a-f0-9]{32}$",
                                  "description": "空闲 Workspace Instance 的标识，仅用于 destroy。"},
        "result_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
        "revision": {"type": "integer", "minimum": 0},
        "candidate": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
        "data": {"type": ["array", "object"], "description": "脚本变量 STUDIO_INPUT，JSON 上限 1 MiB"},
        "mesh": {"type": "string", "minLength": 1, "description": "网格对象名称，按本地坐标读取顶点"},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 1024},
        "yaw": {"type": "integer", "minimum": -180, "maximum": 180},
    },
    "if": {"properties": {"action": {"const": "inspect"}}},
    "then": {"dependentRequired": {"offset": ["mesh"], "limit": ["mesh"]}},
    "oneOf": [{"required": ["code"], "propertyNames": {"enum": ["task_id", "code", "source", "ephemeral"]}}] + [
        {"properties": {"action": {"const": action}}, "required": ["action", *required],
         "propertyNames": {"enum": ["action", "task_id", *required, *optional]}}
        for action, (required, optional) in ACTIONS.items()
    ],
}
