"""VirtualLab Unity driver plugin for sim.

The plugin is discovered through sim entry points. Vendor SDK imports are
deferred until a live session is launched so `sim check vlu` and plugin tests
remain safe on machines without VirtualLab Unity installed.
"""
from importlib.resources import files

from .driver import VluDriver

skills_dir = files(__name__) / "_skills"


plugin_info = {
    "name": "vlu",
    "summary": "VirtualLab Unity driver plugin for sim.",
    "homepage": "https://github.com/svd-ai-lab/sim-plugin-vlu",
    "license_class": "commercial",
    "solver_name": "vlu",
}

__all__ = ["VluDriver", "skills_dir", "plugin_info"]
