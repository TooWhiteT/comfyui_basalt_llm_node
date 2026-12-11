"""Convert ComfyUI media objects into Basalt's OpenAI-compatible input parts."""

import base64
import io
import tempfile
from pathlib import Path


IMAGE_LIMIT = 32 * 1024 * 1024
VIDEO_LIMIT = 1024 * 1024 * 1024


def image_part(image):
    import numpy as np
    from PIL import Image

    if image.ndim != 4 or image.shape[0] != 1 or image.shape[-1] not in (1, 3, 4):
        raise ValueError(
            "请连接一张 IMAGE。若输入是批次，先用 Image From Batch 选取一张。"
        )
    height, width = image.shape[1:3]
    if not height or not width or height * width > 64 * 1024 * 1024:
        raise ValueError("图片需要有效尺寸，且不能超过 Basalt 的 64 兆像素限制。")
    values = image[0].detach().cpu().float().numpy()
    pixels = np.rint(np.clip(np.nan_to_num(values), 0, 1) * 255).astype(np.uint8)
    if pixels.shape[-1] == 1:
        pixels = pixels[..., 0]
    with io.BytesIO() as image_buffer:
        Image.fromarray(pixels).convert("RGB").save(image_buffer, format="PNG")
        if image_buffer.tell() > IMAGE_LIMIT:
            raise ValueError("图片编码后超过 Basalt 的 32 MiB 限制，请缩小图片后重试。")
        encoded = base64.b64encode(image_buffer.getbuffer()).decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": f"data:image/png;base64,{encoded}"},
    }


def video_part(video, stack):
    from comfy_api.latest import InputImpl, Types

    path = None
    if isinstance(video, InputImpl.VideoFromFile):
        trim = getattr(video, "get_active_trim_window", None)
        crop = getattr(video, "get_active_crop_rect", None)
        if (
            trim is not None
            and trim() == (0.0, 0.0)
            and (crop is None or crop() is None)
        ):
            source = video.get_stream_source()
            if isinstance(source, (str, Path)):
                candidate = Path(source).resolve()
                if not candidate.drive.startswith("\\\\") and candidate.is_file():
                    path = candidate
    if path is None:
        directory = stack.enter_context(
            tempfile.TemporaryDirectory(prefix="comfyui-basalt-video-")
        )
        path = Path(directory) / "input.mp4"
        video.save_to(
            str(path), format=Types.VideoContainer.MP4, codec=Types.VideoCodec.H264
        )
    size = path.stat().st_size
    if not 0 < size <= VIDEO_LIMIT:
        raise ValueError("Basalt 需要非空的视频文件，单段视频最大为 1 GiB。")
    return {"type": "video_url", "video_url": {"url": path.as_uri()}}
