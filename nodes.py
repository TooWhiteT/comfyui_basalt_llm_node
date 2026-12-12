"""The three ComfyUI nodes exposed by this package."""

import json
from contextlib import ExitStack

from .basalt_server import BasaltHTTPError, SERVERS
from .launch_options import (
    boolean_widget,
    build_launch_options,
    integer_widget,
    launch_widgets,
    text_widget,
)
from .media import image_part, video_part


SERVER = "BASALT_SERVER"
CATEGORY = "Basalt"
REQUEST_TIMEOUT = 600
UNLOAD_TIMEOUT = 60

SYSTEM_PROMPT = "你是视觉提示词编写助手。只输出一段可直接用于生成的提示词。"
USER_PROMPT = "根据素材反推提示词，描述主体、构图、光线、色彩和风格。视频素材还要描述动作、镜头运动和画面变化。"

PROMPT_PAIR_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "visual_prompts",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "positive_prompt": {"type": "string"},
                "negative_prompt": {"type": "string"},
            },
            "required": ["positive_prompt", "negative_prompt"],
            "additionalProperties": False,
        },
    },
}


def prompt_output_rules(output_positive, output_negative, output_english):
    language = "英文" if output_english else "简体中文"
    rules = [
        "提示词的类型、语言和格式遵循以下要求，优先于前文的相关要求。",
        f"仅用{language}撰写本次选中的提示词，画面中需要复现的文字或台词保留原文。",
    ]
    if output_positive:
        rules.append("正面提示词描述素材中需要复现的画面、风格或镜头动作，内容不能为空。")
    if output_negative:
        rules.append(
            "是否需要负面词由目标模型的规则决定。若模型只用正面条件，负面内容必须为空字符串。"
            "否则只列确需排除的具体偏差，用半角逗号分隔。"
        )
    if output_positive and output_negative:
        rules.append(
            '只返回一个 JSON 对象，仅包含 "positive_prompt" 和 "negative_prompt" 两个字符串。'
            '无需负面词时将 "negative_prompt" 设为 ""。'
        )
    elif output_positive:
        rules.append("只输出正面提示词正文，不附加标题、负面词、JSON 或解释。")
    else:
        rules.append(
            '本次关闭正面输出，禁止复述画面。只用正面条件或无需排除时仅返回 ""。'
            "其余情况只输出负面短语，不加标题、JSON 或解释。"
        )
    return "\n".join(rules)


def read_prompt_pair(
    output, *, output_positive=True, output_negative=True, output_english=False
):
    if not isinstance(output, str):
        raise RuntimeError("Basalt 返回的提示词为空，请调整提示词或检查模型配置。")
    output = output.strip()
    fence, _, body = output.partition("\n")
    if fence.strip().lower() in ("```json", "```") and body.endswith("\n```"):
        output = body.removesuffix("\n```").strip()

    # Older workflows may still request bilingual JSON even in single-output mode.
    prompt_json = output.startswith("{") and (
        '"positive_prompt' in output or '"negative_prompt' in output
    )
    if not (output_positive and output_negative) and not prompt_json:
        if output_positive:
            if not output or output == '""':
                raise RuntimeError("Basalt 返回的正面提示词为空，请检查回复长度设置。")
            return output, ""
        return "", "" if output == '""' else output

    message = "Basalt 未返回完整的提示词 JSON，请检查模型和回复长度设置。"
    try:
        pair = json.loads(output)
    except json.JSONDecodeError as error:
        raise RuntimeError(message) from error
    if not isinstance(pair, dict):
        raise RuntimeError(message)

    suffix = ""
    if "positive_prompt" not in pair and "negative_prompt" not in pair:
        suffix = "_en" if output_english else "_zh"
    positive = pair.get("positive_prompt" + suffix) if output_positive else ""
    negative = pair.get("negative_prompt" + suffix) if output_negative else ""
    if not isinstance(positive, str) or not isinstance(negative, str):
        raise RuntimeError(message)
    if output_positive and not positive.strip():
        raise RuntimeError("Basalt 返回的正面提示词为空，请检查回复长度设置。")
    return positive.strip(), negative.strip()


def prompt_owner():
    try:
        from comfy_execution.utils import get_executing_context
    except ImportError:
        return None
    return getattr(get_executing_context(), "prompt_id", None)


def check_interrupt():
    from comfy.model_management import throw_exception_if_processing_interrupted

    throw_exception_if_processing_interrupted()


class BasaltNode:
    CATEGORY = CATEGORY

    @classmethod
    def IS_CHANGED(cls, **_inputs):
        # ComfyUI must not reuse a cached result holding an already released process.
        return float("nan")


class BasaltStart(BasaltNode):
    FUNCTION = "start"
    RETURN_TYPES = (SERVER,)
    RETURN_NAMES = ("server",)
    DESCRIPTION = "按勾选的参数启动本机 Basalt 0.7.2，并等待选中的模型就绪。"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source": (
                    ["model", "config"],
                    {
                        "tooltip": "model 直接选模型，config 使用已有的 Basalt 配置文件。"
                    },
                ),
                "release_comfy_vram": boolean_widget(
                    True, "启动前卸载 ComfyUI 管理的驻留模型，腾出同卡显存。"
                ),
                "startup_timeout_s": integer_widget(
                    300, 1, 3600, "等待 Basalt 服务及模型就绪的超时（秒）。"
                ),
            },
            "optional": {
                "model_path": text_widget(
                    tooltip="ComfyUI 后端的 .basalt 模型路径。可点击「选择模型文件…」。"
                ),
                "config_path": text_widget(
                    tooltip="已有 Basalt version 2 配置文件路径。"
                ),
                "model_alias": text_widget(
                    tooltip="配置中的模型别名。留空使用 Basalt 当前选中的模型。"
                ),
                **launch_widgets(),
            },
        }

    @classmethod
    def VALIDATE_INPUTS(cls, **_inputs):
        # Validate active options at execution time, including values supplied on input links.
        return True

    def start(
        self,
        source,
        release_comfy_vram,
        startup_timeout_s,
        model_path="",
        config_path="",
        model_alias="",
        **flags,
    ):
        if type(startup_timeout_s) is not int or not 1 <= startup_timeout_s <= 3600:
            raise ValueError("startup_timeout_s 需要 1 到 3600 之间的整数。")
        options = build_launch_options(
            source, model_path, config_path, model_alias, flags
        )

        def before_start():
            if release_comfy_vram is True:
                from comfy.model_management import soft_empty_cache, unload_all_models

                unload_all_models()
                soft_empty_cache()

        server = SERVERS.start(
            options, prompt_owner(), startup_timeout_s, before_start, check_interrupt
        )
        return (server,)


class BasaltMediaToPrompt(BasaltNode):
    FUNCTION = "generate"
    RETURN_TYPES = ("STRING", SERVER, "STRING", "STRING")
    RETURN_NAMES = ("prompt", "server", "positive_prompt", "negative_prompt")
    DESCRIPTION = (
        "从图片或视频反推中英文正、负面提示词。"
        "两个专用输出口都未连线时，prompt 会合并已开启的提示词。"
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "server": (SERVER,),
                "system_prompt": text_widget(
                    SYSTEM_PROMPT, "输出规则和格式要求。", multiline=True
                ),
                "prompt": text_widget(
                    USER_PROMPT, "这次要从素材中提取的内容。", multiline=True
                ),
            },
            "optional": {
                "image": ("IMAGE",),
                "video": ("VIDEO",),
                "output_positive": boolean_widget(True, "生成正面提示词。"),
                "output_negative": boolean_widget(False, "按需生成负面提示词，无须排除时输出为空。"),
                "output_english": boolean_widget(False, "开启后输出英文，关闭后输出简体中文。"),
            },
            "hidden": {"prompt_graph": "PROMPT", "unique_id": "UNIQUE_ID"},
        }

    def preview_prompt(self, positive, negative, output_english, prompt_graph, unique_id):
        if not positive or not negative:
            return positive or negative

        dedicated_links = (
            [str(unique_id), self.RETURN_NAMES.index("positive_prompt")],
            [str(unique_id), self.RETURN_NAMES.index("negative_prompt")],
        )
        if unique_id is not None and any(
            value in dedicated_links
            for node in (prompt_graph or {}).values()
            for value in node.get("inputs", {}).values()
        ):
            return positive

        if output_english:
            return f"Positive prompt\n{positive}\n\nNegative prompt\n{negative}"
        return f"正面提示词\n{positive}\n\n负面提示词\n{negative}"

    def generate(
        self,
        server,
        system_prompt,
        prompt,
        image=None,
        video=None,
        output_positive=True,
        output_negative=False,
        output_english=False,
        prompt_graph=None,
        unique_id=None,
    ):
        # A failed request stops Basalt before deleting a temporary video it may still be reading.
        with ExitStack() as media_files, SERVERS.using(server):
            check_interrupt()
            if not output_positive and not output_negative:
                return ("", server, "", "")
            if (image is None) == (video is None):
                raise ValueError("请在 image 和 video 之间选择一个输入。")
            modality = "image" if image is not None else "video"
            if server.modalities and modality not in server.modalities:
                raise ValueError(
                    f"Basalt 模型 {server.model} 未启用 {modality} 输入。"
                    "请检查模型的视觉能力和 vision 设置。视频需要 Basalt 能调用 FFmpeg。"
                )
            part = (
                image_part(image)
                if image is not None
                else video_part(video, media_files)
            )
            paired = output_positive and output_negative
            rules = prompt_output_rules(output_positive, output_negative, output_english)
            if image is not None:
                height, width = image.shape[1:3]
                orientation = "横幅" if width > height else "竖幅" if height > width else "方形"
                rules = (
                    f"输入图片为{orientation}，宽 {width} 像素，高 {height} 像素。"
                    "尺寸用于核对构图，除非明确要求，无需输出像素数。\n"
                    f"{rules}"
                )
            messages = []
            if system_prompt.strip():
                messages.append({"role": "system", "content": f"{system_prompt}\n\n{rules}"})
                user_text = prompt
            else:
                user_text = f"{prompt}\n\n{rules}" if prompt.strip() else rules
            content = [{"type": "text", "text": user_text}] if user_text.strip() else []
            messages.append({"role": "user", "content": [*content, part]})
            payload = {"model": server.model, "messages": messages, "stream": False}
            request = {**payload, "response_format": PROMPT_PAIR_FORMAT} if paired else payload
            try:
                result = server.post_interruptible(
                    "/v1/chat/completions", request, REQUEST_TIMEOUT, check_interrupt
                )
            except BasaltHTTPError as error:
                if not paired or error.status != 400 or "grammar" not in str(error).lower():
                    raise
                # An entry configured with --no-grammar can still follow the JSON instruction.
                result = server.post_interruptible(
                    "/v1/chat/completions", payload, REQUEST_TIMEOUT, check_interrupt
                )
            try:
                output = result["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as error:
                raise RuntimeError("Basalt 返回了缺少助手文本的响应。") from error
            positive, negative = read_prompt_pair(
                output,
                output_positive=output_positive,
                output_negative=output_negative,
                output_english=output_english,
            )
            preview = self.preview_prompt(
                positive, negative, output_english, prompt_graph, unique_id
            )
            return (preview, server, positive, negative)


class BasaltRelease(BasaltNode):
    FUNCTION = "release"
    RETURN_TYPES = ("STRING", "BOOLEAN")
    RETURN_NAMES = ("prompt", "ready")
    OUTPUT_NODE = True
    DESCRIPTION = (
        "关闭 Basalt 或卸载模型，确认释放后透传提示词。ready 可用来延迟整条生图分支。"
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "server": (SERVER,),
                "prompt": ("STRING", {"forceInput": True}),
                "action": (
                    ["shutdown", "unload_model"],
                    {"tooltip": "shutdown 结束整个服务，unload_model 留下 HTTP 服务。"},
                ),
            },
        }

    def release(self, server, prompt, action):
        if action == "shutdown":
            SERVERS.stop(server)
        elif action == "unload_model":
            with SERVERS.using(server):
                server.unload(UNLOAD_TIMEOUT, check_interrupt)
                server.owner = None
        else:
            raise ValueError(f"未知的 Basalt 释放方式 {action!r}。")
        return (prompt, True)


NODE_CLASS_MAPPINGS = {
    "BasaltStart": BasaltStart,
    "BasaltMediaToPrompt": BasaltMediaToPrompt,
    "BasaltRelease": BasaltRelease,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "BasaltStart": "Basalt Start",
    "BasaltMediaToPrompt": "Basalt Media to Prompt",
    "BasaltRelease": "Basalt Release",
}


def register_prompt_cleanup():
    try:
        from comfy_execution.cache_provider import (
            CacheProvider,
            register_cache_provider,
        )
    except ImportError:
        return

    class BasaltPromptCleanup(CacheProvider):
        def should_cache(self, context, value=None):
            return context.class_type not in NODE_CLASS_MAPPINGS

        async def on_lookup(self, context):
            return None

        async def on_store(self, context, value):
            pass

        def on_prompt_end(self, prompt_id):
            SERVERS.prompt_ended(prompt_id)

    register_cache_provider(BasaltPromptCleanup())
