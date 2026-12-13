"""Kitchen Display: a modular e-paper dashboard renderer.

Public API for module authors:

    from kitchen import Module, register, SetupNeeded, Box, Canvas, fetch
"""
from . import fetch
from .module import FetchContext, Module, RenderContext, SetupNeeded
from .registry import register
from .render.canvas import Box, Canvas
from .render.theme import BLACK, WHITE

__all__ = ["Module", "register", "SetupNeeded", "FetchContext", "RenderContext", "Box", "Canvas", "fetch",
           "BLACK", "WHITE"]
