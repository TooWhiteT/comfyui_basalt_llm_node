"""The three ComfyUI nodes exposed by this package."""

from contextlib import ExitStack

from .basalt_server import SERVERS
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
    RETURN_TYPES = ("STRING", SERVER)
    RETURN_NAMES = ("prompt", "server")
    DESCRIPTION = "从一张图片或一段视频反推提示词。prompt 输出可直接连接文本预览节点。"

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
            "optional": {"image": ("IMAGE",), "video": ("VIDEO",)},
        }

    def generate(self, server, system_prompt, prompt, image=None, video=None):
        # A failed request stops Basalt before deleting a temporary video it may still be reading.
        with ExitStack() as media_files, SERVERS.using(server):
            check_interrupt()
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
            content = [{"type": "text", "text": prompt}] if prompt.strip() else []
            content.append(part)
            messages = (
                [{"role": "system", "content": system_prompt}]
                if system_prompt.strip()
                else []
            )
            messages.append({"role": "user", "content": content})
            payload = {"model": server.model, "messages": messages, "stream": False}
            result = server.post_interruptible(
                "/v1/chat/completions", payload, REQUEST_TIMEOUT, check_interrupt
            )
            try:
                output = result["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as error:
                raise RuntimeError("Basalt 返回了缺少助手文本的响应。") from error
            if not isinstance(output, str) or not output.strip():
                raise RuntimeError(
                    "Basalt 返回的提示词为空，请调整提示词或检查模型配置。"
                )
            return (output.strip(), server)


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
