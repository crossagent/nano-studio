# 单次授权的云视频生成

项目工具仍为 `generate_video`。使用 `studio_service_list(project)` 查看 `slots.generate_video.runChoices`。未显式选择单次服务的请求继续走项目默认绑定。不要为了单个镜头切换项目服务。按当前[镜头资产授权](../pipelines/video/asset-types/shot.json)，仅限 video 流程中处于可编辑状态、显式目标包括 `shot_ready` 或 `shot_motion_ready` 的 shot 任务。

## 管理员接入

目前实现 [fal Queue](https://fal.ai/docs/documentation/model-apis/inference/queue) 和 [MAGI-2 Reference to Video](https://fal.ai/models/sand-ai/magi-2/reference-to-video/api)。Sand 原厂和 Batch 的地址、认证及费用规则尚未实现。模型按请求秒数估算美元费用，参考片余量不增加请求秒数。部署及付款前依据供应商页面核实单价。配置上限仅限制本机估价，供应商实际账单由账户管理者核对。

依次调用 `studio_service_manage`，每行是一次工具参数。先查注册表，已存在的同名记录须核对用途，避免覆盖其他配置。

```jsonl
{"action":"credential","key":"fal-rest","data":{"name":"fal 上传","kind":"dpapi"}}
{"action":"credential","key":"fal-queue","data":{"name":"fal 队列","kind":"dpapi"}}
{"action":"endpoint","key":"fal-rest","data":{"name":"fal 上传授权","kind":"api","address":"https://rest.fal.ai","credential":"fal-rest"}}
{"action":"endpoint","key":"fal-queue","data":{"name":"fal 视频队列","kind":"api","address":"https://queue.fal.run","credential":"fal-queue"}}
{"action":"service","key":"fal-magi2","data":{"name":"MAGI-2","endpoint":"fal-queue","capability":"video/generate_video","operation":"fal.queue.video","model":"sand-ai/magi-2/reference-to-video","runtime":{"uploadEndpoint":"fal-rest","usdCentsPerSecond":10,"maxCostCents":70}}}
```

通过 [Studio MCP 凭证表单](service-configuration.md#用户直接填写-api-key)录入密钥。Agent 分别调用 `studio_workbench_open` 打开以下两个表单。

```jsonl
{"credential_form":{"credential":"fal-rest","endpoint":"fal-rest"}}
{"credential_form":{"credential":"fal-queue","endpoint":"fal-queue"}}
```

用户核对地址后在各自表单中分别为 `fal-rest` 和 `fal-queue` 录入有相应权限的 fal API Key。可以用同一把 Key，两个主机分别授权。上传端向 REST 申请短时令牌，令牌仅用于发往 `v3.fal.media` 的文件上传。生成和查询使用队列凭证，下载不带凭证。服务不跟随重定向。宿主不支持加密表单时停止，改用支持安全表单的可信 MCP 宿主。

`configured` 仅表示存在对应的本机授权。模型输入将离开本机，[fal CDN](https://fal.ai/docs/documentation/model-apis/fal-cdn) 的媒体链接可能允许持链接者访问。确认素材可以上传并核实账户保留设置。不要把私密链接、密钥或客户敏感资料放进提示词。

## 预检与绑定

同一次生成始终沿用同一 32 位小写十六进制 `request_id`。下例的项目、任务、请求 ID 和相对路径需要替换。没有凭证也可以通过 `studio_service_dispatch` 本机预检。

```json
{
  "project": "film",
  "key": "generate_video",
  "inputs": {
    "service_key": "fal-magi2",
    "task_id": "T-0123456789abcdef",
    "request_id": "6e766b55449643f589b9e560bc526443",
    "action": "preflight",
    "videos": ["Work/shot/previs.mp4"],
    "images": ["Work/shot/first-frame.png"],
    "params": {"duration": 7, "aspect_ratio": "21:9", "generate_audio": false}
  }
}
```

- 只接受本任务 `Work/` 下的工作媒体，或已锁定、已提取并校验过的 `Inputs/` 文件。不接受绝对路径、外部 URL、链接或任意上游目录。工作媒体标为 `working`，不代表上游已验收。
- 当前接入限定 1 至 5 段 MP4/MOV 和 1 至 10 张 PNG、JPEG 或 WebP。单段视频至少 2 秒，合计最多 30 秒。输入总量上限 64 MiB。参考图不保证精确锁定首帧。
- `params` 必须显式给出 duration、aspect_ratio 和 generate_audio。可选 prompt、seed。模型支持 4 至 30 秒，示例服务上限为 70 美分。只要修改参数、输入、服务或请求 ID，就应重新预检。不要在预检之后追加提示词。
- 检查 `plan.media` 中每个文件的 SHA-256、来源和解码规格，核对 `plan.cost_cents` 与授权金额。缺少外部批准时停在这里。预检不锁定云端价格。

确认授权后调用 `studio_service_bind`，`plan_sha256` 必须替换为刚才的预检结果。绑定本身不上传、排队或更改项目清单。

```json
{"project":"film","slot":"generate_video","service_key":"fal-magi2","task_id":"T-0123456789abcdef","request_id":"6e766b55449643f589b9e560bc526443","plan_sha256":"<预检返回的64位摘要>","max_cost_cents":70}
```

## 提交、查询与取回

**付费操作**只需把预检的 `action` 改为 `submit`，其余参数原样传入 `studio_service_dispatch`。服务对即将上传的同一份内存字节重新校验，预先记录请求状态，向队列发送一次 POST，并用 `X-Fal-No-Retry` 关闭供应商自动重试。

预检返回的 `plan_sha256` 覆盖内部完整计划，包括凭证引用。公开的 `plan` 省略凭证引用，请直接使用服务返回的摘要。单次绑定、提交和查询返回 Studio 的 `request_id`、状态和适用的结果或错误。远程请求编号、完整计划及内部版本留在本机记录。

提交后用相同工具分次查询。每次只查一次状态，完成时下载原片。不依赖长连接或后台轮询。

```json
{"project":"film","key":"generate_video","inputs":{"service_key":"fal-magi2","task_id":"T-0123456789abcdef","request_id":"6e766b55449643f589b9e560bc526443","action":"status"}}
```

| 状态 | 后续动作 |
|---|---|
| authorized | 仅已授权，尚未上传 |
| uploading | 正在上传。长时间不变时检查本机状态，禁止自动另建请求 |
| submission_unknown | 已进入提交阶段且尚未持久化远程编号。先查原请求，再核对供应商控制台和账单。不能推断未扣费 |
| queued、in_queue、in_progress | 稍后继续 status。遇到 check_error 时核实服务端情况，只重查原运行 |
| upload_failed、rejected、failed | 查看失败阶段与 HTTP 状态。重新生成需要另行授权 |
| invalid_output | 下载结果无法解码或格式异常，保留运行记录，不登记候选 |
| spec_mismatch | 原片可以解码，实际规格与请求不一致。查看 mismatches 并人工复核 |
| completed | 已将原片取回并记录摘要，可明确选取候选范围 |

`studio.local.db` 保存单次授权、远程请求 ID 与状态。不要清除运行记录来重试。任务 `Work/<request_id>/cloud.json` 保存溯源副本。输入摘要、上游版本、模型、参数、估价、输出实际帧数、时长、帧率和尺寸均可查。清单不保存密钥和临时媒体链接。预设的 1080p 表示模型档位，实际像素以回读为准。技术检查包括逐帧解码、时长偏差约一帧、宽高比偏差 4%、短边至少 720 像素和音轨有无。下载上限为 256 MiB。

## 选择候选

`original.mp4` 始终保留。按输出原片的实际帧率和帧数决定取用范围，不能直接套用参考片的余量。将查询参数的 action 改为 `candidate`，另传从 0 开始的 `start_frame` 和整数 `frame_count`。完整范围按原字节复制，部分范围仅支持无音轨视频，按帧取出后重新编码并解码核对。再次选择不同范围不会覆盖已有文件。

结果位于同一运行目录的 `candidate.mp4`，可通过 `studio_video_candidates` 查看。候选不会自动登记为正式源、触发验收或发布。
