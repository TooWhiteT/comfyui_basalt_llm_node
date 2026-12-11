"""Basalt 0.7.2 startup widgets and their command-line arguments."""

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path


HOST = "127.0.0.1"
DEFAULT_PORT = 8080


def text_widget(default="", tooltip="", *, multiline=False):
    return (
        "STRING",
        {
            "default": default,
            "tooltip": tooltip,
            "multiline": multiline,
            "dynamicPrompts": False,
        },
    )


def integer_widget(default, minimum, maximum, tooltip=""):
    return (
        "INT",
        {"default": default, "min": minimum, "max": maximum, "tooltip": tooltip},
    )


def boolean_widget(default, tooltip=""):
    return ("BOOLEAN", {"default": default, "tooltip": tooltip})


VALUE_FLAGS = {
    "vision": (
        ["dynamic", "cpu", "off"],
        {"tooltip": "使用带视觉投影器的模型。默认建议 dynamic。"},
    ),
    "port": integer_widget(DEFAULT_PORT, 1, 65535, "Basalt 的本地 HTTP 端口。"),
    "gpu": text_widget("0", "GPU 序号，例如 0、0,1，或 all。"),
    "gpu_mode": (
        ["peer", "split", "tensor", "pool"],
        {"tooltip": "选择多张 GPU 时使用。"},
    ),
    "max_context": integer_widget(
        8192, 1, 1048576, "上下文 token 上限，具体上限取决于模型。"
    ),
    "kv": text_widget("int8", "KV 缓存格式，例如 fp16、fp8 或 int8，取决于模型。"),
    "vram_reserve_mib": integer_widget(
        1024, 0, 2147483647, "Basalt 运行时预留的显存（MiB）。"
    ),
    "ram_reserve_mib": integer_widget(
        2048, 0, 2147483647, "Basalt 运行时预留的系统内存（MiB）。"
    ),
    "max_running": integer_widget(1, 1, 64, "Basalt 推理槽位数。"),
    "video_max_tokens": integer_widget(
        8192, 64, 262144, "每次视频输入所用的视觉 token 上限。"
    ),
    "spec": integer_widget(
        8, 0, 2147483647, "推测解码长度，模型支持的值以 Basalt 为准。"
    ),
}

SWITCH_FLAGS = {
    "request_lines": "在 Basalt 日志中记录每次请求摘要。",
    "fit_max_tokens": "把输出 token 上限限制在剩余上下文内。",
}

GPU_LIST = re.compile(r"[0-9]+(?:,[0-9]+)*")
KV_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")


@dataclass(frozen=True)
class LaunchOptions:
    argv: tuple[str, ...]
    port: int
    model_alias: str
    lazy: bool
    source_mtime_ns: int


def launch_widgets():
    fields = {}
    for name, widget in VALUE_FLAGS.items():
        flag = name.replace("_", "-")
        fields[f"enable_{name}"] = boolean_widget(False, f"传入 --{flag}。")
        fields[name] = widget
    for name, tooltip in SWITCH_FLAGS.items():
        fields[name] = boolean_widget(False, tooltip)
    return fields


def read_config(path):
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"无法读取 Basalt 配置 {path}\n{error}") from error
    if not isinstance(config, dict) or config.get("version", 2) != 2:
        raise ValueError(
            "配置文件需要遵循 Basalt 0.7.2 的 version 2 格式，并包含 models 数组。"
        )
    models = config.get("models")
    if (
        not isinstance(models, list)
        or not models
        or not all(isinstance(entry, dict) for entry in models)
    ):
        raise ValueError("Basalt 配置的 models 需要至少包含一个模型对象。")
    server = config.get("server", {})
    if not isinstance(server, dict):
        raise ValueError("Basalt 配置中的 server 必须是一个对象。")
    return {
        key.strip().lower().replace("_", "-").removeprefix("--"): value
        for key, value in server.items()
    }


def require_file(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"请填写 {label}。")
    # Basalt resolves paths in a symlinked config against the directory containing the symlink.
    path = Path(value.strip()).expanduser().absolute()
    if not path.is_file():
        raise ValueError(f"找不到 {label} 文件 {path}。")
    return path


def require_executable(value, label):
    executable = shutil.which(os.path.expanduser(value))
    if not executable:
        raise ValueError(f"找不到 {label} 可执行文件，请检查环境变量和 PATH。")
    return str(Path(executable).absolute())


def enabled_values(values):
    selected = {}
    for name, (kind, options) in VALUE_FLAGS.items():
        if values.get(f"enable_{name}") is not True:
            continue
        flag = name.replace("_", "-")
        value = values.get(name)
        if kind == "INT":
            if type(value) is not int or not options["min"] <= value <= options["max"]:
                raise ValueError(
                    f"--{flag} 需要 {options['min']} 到 {options['max']} 之间的整数。"
                )
        elif kind == "STRING":
            value = value.strip() if isinstance(value, str) else ""
            if name == "gpu" and value != "all" and not GPU_LIST.fullmatch(value):
                raise ValueError("--gpu 需要 GPU 序号（如 0 或 0,1）或 all。")
            if name == "kv" and not KV_NAME.fullmatch(value):
                raise ValueError("--kv 需要一个 KV 缓存格式，例如 int8。")
        elif value not in kind:
            raise ValueError(f"--{flag} 的可用值为 {', '.join(kind)}。")
        selected[name] = value
    return selected


def build_launch_options(source, model_path, config_path, model_alias, values):
    selected = enabled_values(values)
    server = {}
    if source == "model":
        path = require_file(model_path, "Basalt 模型")
        source_flag = "--model"
        model_alias = ""
        gpu = selected.get("gpu", "0")
        if "," in gpu and "gpu_mode" not in selected:
            raise ValueError("使用多张 GPU 时请勾选并填写 gpu_mode。")
        if gpu.isdigit() and "gpu_mode" in selected:
            raise ValueError(
                "gpu_mode 用于多张 GPU，请选择多张 GPU 或取消勾选 gpu_mode。"
            )
    elif source == "config":
        path = require_file(config_path, "Basalt 配置")
        source_flag = "--config"
        server = read_config(path)
        model_alias = model_alias.strip() if isinstance(model_alias, str) else ""
    else:
        raise ValueError(f"未知的 Basalt 启动方式 {source!r}。")

    port = selected.get("port", server.get("port", DEFAULT_PORT))
    if isinstance(port, str) and port.isascii() and port.isdigit():
        port = int(port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Basalt server.port 需要 1 到 65535 之间的整数。")
    executable = require_executable(
        os.environ.get("BASALT_EXECUTABLE", "basalt"), "Basalt"
    )
    argv = [executable, "serve", source_flag, str(path), "--host", HOST]
    if python := os.environ.get("BASALT_PYTHON"):
        argv.extend(("--python", require_executable(python, "Basalt Python")))
    for name, value in selected.items():
        argv.extend((f"--{name.replace('_', '-')}", str(value)))
    for name in SWITCH_FLAGS:
        if values.get(name) is True:
            argv.append(f"--{name.replace('_', '-')}")
    return LaunchOptions(
        tuple(argv),
        port,
        model_alias,
        server.get("lazy") is True,
        path.stat().st_mtime_ns,
    )
