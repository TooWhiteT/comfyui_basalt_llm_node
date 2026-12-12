# ComfyUI Basalt LLM Node

在一条 ComfyUI 工作流内启动 Basalt 0.7.2，从一张图片或一段视频反推提示词，释放 Basalt 占用的显存后再生图。

## 安装

1. 在运行 ComfyUI 后端的 GPU 主机上安装 Basalt 0.7.2 和相应的 `.basalt` 模型。视频需要模型支持视频输入，并且 Basalt 启动日志显示 `video on`。 [Basalt 0.7.2 发布包](https://github.com/jesdga95/basalt/releases/tag/v0.7.2) · [视频支持](https://github.com/jesdga95/basalt/blob/v0.7.2/docs/running.md#video)
2. 把整个 `comfyui_basalt_llm_node` 目录放到 `ComfyUI/custom_nodes/`。使用带 `VIDEO`、`Preview as Text` 和 `If/Else Switch` 节点的 ComfyUI 版本可打开所有示例。插件使用 ComfyUI 环境自带的 Python 依赖。
3. 保证 ComfyUI 能从 `PATH` 找到 `basalt`，或在启动 ComfyUI 前把环境变量 `BASALT_EXECUTABLE` 设为 `bin/basalt` 或 `bin/basalt.exe` 的绝对路径。Basalt 默认使用自己安装目录下的 Python 环境，需要指定解释器时设置 `BASALT_PYTHON`。
4. 重启 ComfyUI 后端并刷新网页，在节点菜单的 `Basalt` 分类中添加节点。

## 节点

**Basalt Start**

- `model` 模式点击「选择模型文件…」，从 ComfyUI 后端的 `models/LLM/` 目录及其子目录中选择 `.basalt` 文件，节点会自动填写 `model_path`。同卡图文工作流勾选 `enable_vision` 并选择 `dynamic`。
- `config` 模式填写 `config_path`，可用 `model_alias` 选择其中的模型。勾选的参数按 Basalt 的命令行优先级覆盖配置。未勾选的参数使用 Basalt 默认值或配置文件中的值。 [Basalt 0.7.2 启动参数](https://github.com/jesdga95/basalt/blob/v0.7.2/docs/configuration/index.md)
- 带值参数勾选后展开输入，恢复工作流时会恢复勾选状态和值。`port` 默认使用 Basalt 的端口 8080，可通过勾选 `enable_port` 修改。服务监听 `127.0.0.1`，插件为每个进程生成临时 API 密钥。
- `release_comfy_vram` 默认开启，启动 Basalt 前先卸载 ComfyUI 管理的驻留模型并回收空闲显存缓存。配置开启 `lazy` 时，服务注册完成即可输出句柄，第一次推理请求会加载模型。

**Basalt Media to Prompt**

- 把 Start 的 `server` 输出接进来，连接一张 `IMAGE` 或一段 `VIDEO`，填写 `system_prompt` 和 `prompt`。可以将生成的 `prompt`（`STRING`）直接送到 `Preview as Text` 或其他字符串预览节点。
- 「预设系统提示词」默认留空。选择生图模型会填入对应的图片反推 `system_prompt`，并一次设置下表中的三个开关。可继续手动编辑。切换为「不使用预设」保留当前内容和开关。已接线的开关由上游控制，`system_prompt` 已接线时禁用预设选择。
- `output_positive` 和 `output_negative` 分别控制 `positive_prompt` 和 `negative_prompt`。关闭的输出为空字符串。负面开关开启时，模型仍可在无须排除任何内容时返回空字符串。
- 每次只输出一种语言。`output_english` 开启时输出英文，关闭时输出简体中文，画内文字保留原文。节点在系统提示词末尾指定语言和格式。单独开启正面或负面时返回正文，两项同时开启时由节点解析 JSON 并分开输出。
- 正负面都有内容且两个专用输出口都未连线时，`prompt` 按正、负面分段合并输出。任一专用输出口已连线时，`prompt` 优先输出正面提示词。只有一项有内容时，`prompt` 直接输出该项。
- 直接加载且未剪裁的视频使用本机文件，其他视频按需写入临时 MP4。视频内容由 Basalt 抽帧理解。单次推理等待上限为 600 秒。

| 图片反推预设 | `output_positive` | `output_negative` | `output_english` |
| --- | --- | --- | --- |
| MiniMax-H3-Image | 开 | 关 | 开 |
| MOSS-Image-Base、MOSS-Image-SFT | 开 | 开 | 开 |
| FLUX.2 Klein、FLUX.3 Klein | 开 | 关 | 开 |
| Qwen-Image-2.1 Base、Qwen-Image-2.1 Turbo | 开 | 关 | 开 |
| Z-Image Base | 开 | 开 | 关 |
| Z-Image Turbo | 开 | 关 | 关 |
| Anima Base、Anima Preview | 开 | 开 | 开 |
| Krea2 Base | 开 | 开 | 开 |
| Krea2 Turbo | 开 | 关 | 开 |

节点会把输入图片的实际宽高和画幅方向告诉视觉模型。图片预设要求模型在一次请求中先核对构图、主体及遮挡，再检查五官、服装层次、动作、材质、光影、背景和画内文字，最后按目标模型组织自然语言或标签。

可在 `prompt` 中补充具体要求，例如“重点保留两人的手势和衣袖花纹，背景招牌保留原文”。指定篇幅时，预设要求优先保留主体、构图和关键文字。建议篇幅不代表编码器上限。

更新后重启 ComfyUI 后端并刷新网页，在旧工作流中重新选择预设以应用新版。重新选择会替换当前 `system_prompt` 并重设未接线的开关，请先保留手工修改的内容。预设不修改下游采样参数。模型名称和提示词内置于 [预设列表](web/image_prompt_presets.js)，运行时不依赖 Excel 文件。

**Basalt Release**

- 同时接入 Media to Prompt 的 `server` 和 `prompt`。默认 `shutdown`，等 Basalt 服务退出后返回 `prompt` 和 `ready`。`unload_model` 使用 Basalt 的卸载 API，保留 HTTP 服务供下轮复用。
- 同卡生图从 `Release.prompt` 接收提示词，用 `Release.ready` 驱动 `If/Else Switch`，把整个生图分支的图像结果接到 `on_true`。保存和预览生图结果时使用开关的输出，模型加载也随整条生图分支延迟。
- 双路连接可以同时预览提示词和关闭服务。支持任务结束钩子的 ComfyUI 也会回收未走到 `Release` 的服务。节点内部的启动超时、推理失败和取消会触发进程清理。

## 示例工作流

- `example_workflows/media_to_prompt.json` 包含图片反推、文本预览和服务释放。使用视频时，把 `Load Image` 替换为 `Load Video`，并把输出接到 `video`。
- `example_workflows/image_to_generation.json` 使用 `Load Checkpoint` 和 `KSampler` 演示同卡显存交接。按你的实际工作流替换生图分支，并保留 `If/Else Switch` 的依赖连接。

载入示例后，选择 Basalt 模型文件和输入素材。生图示例还需要选择对应的 ComfyUI checkpoint。
