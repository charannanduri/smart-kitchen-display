"""Module discovery: built-ins in kitchen/modules, user plugins in ./plugins."""
from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import sys
from pathlib import Path
from typing import Callable, TypeVar

from .module import Module

REGISTRY: dict[str, type[Module]] = {}
T = TypeVar("T", bound=type[Module])


def register(name: str) -> Callable[[T], T]:
    """Class decorator: make a Module available as `type: <name>` in config.yaml."""
    def deco(cls: T) -> T:
        prev = REGISTRY.get(name)
        same = prev is not None and (prev.__module__, prev.__qualname__) == (cls.__module__, cls.__qualname__)
        if prev is not None and not same:
            raise ValueError(f"module type {name!r} registered twice ({REGISTRY[name].__module__}, {cls.__module__})")
        cls.type_name = name
        REGISTRY[name] = cls
        return cls
    return deco


def load_builtin() -> None:
    from . import modules as pkg
    for info in pkgutil.iter_modules(pkg.__path__):
        if not info.name.startswith("_"):
            importlib.import_module(f"{pkg.__name__}.{info.name}")


def load_plugins(directory: Path) -> list[str]:
    loaded = []
    if not directory.is_dir():
        return loaded
    for path in sorted(directory.glob("*.py")):
        if path.name.startswith(("_", ".")):
            continue
        name = f"kitchen_plugin_{path.stem}"
        if name in sys.modules:  # already loaded in this process
            continue
        spec = importlib.util.spec_from_file_location(name, path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            loaded.append(path.stem)
    return loaded
