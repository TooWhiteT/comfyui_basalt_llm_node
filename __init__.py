from .model_files import register_model_file_route
from .nodes import (
    NODE_CLASS_MAPPINGS,
    NODE_DISPLAY_NAME_MAPPINGS,
    register_prompt_cleanup,
)


WEB_DIRECTORY = "./web"

register_model_file_route()
register_prompt_cleanup()

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
