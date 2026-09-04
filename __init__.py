from .ais.node import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from . import ais as _ais_pkg  # noqa: F401
from .ais import api as _ais_api  # noqa: F401 — register /ais/promote

WEB_DIRECTORY = "./js"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
