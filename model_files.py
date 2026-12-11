"""List existing Basalt models on the ComfyUI host for the file picker."""

import asyncio
import os
from pathlib import Path


def list_model_files():
    import folder_paths

    directory = (Path(folder_paths.models_dir) / "LLM").expanduser().absolute()
    files = []
    for root, _, filenames in os.walk(directory):
        for filename in filenames:
            path = Path(root) / filename
            if path.suffix.lower() == ".basalt" and path.is_file():
                files.append({"name": str(path.relative_to(directory)), "path": str(path)})
    files.sort(key=lambda file: file["name"].casefold())
    return {"directory": str(directory), "files": files}


def register_model_file_route():
    try:
        from server import PromptServer
    except ImportError:
        return

    from aiohttp import web

    @PromptServer.instance.routes.get("/basalt-llm/model-files")
    async def model_files(_request):
        return web.json_response(await asyncio.to_thread(list_model_files))
