"""Load the Parts Reuse matcher without starting its web app or network clients."""

import sys
from functools import cache
from importlib import import_module, util
from pathlib import Path


@cache
def reuse_catalog():
    root = Path(__file__).resolve().parents[2] / "parts-reuse" / "app"
    if not (root / "__init__.py").is_file():
        return None
    name = "_lazarus_parts_reuse"
    spec = util.spec_from_file_location(name, root / "__init__.py", submodule_search_locations=[str(root)])
    if spec is None or spec.loader is None:
        return None
    module = util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return import_module(f"{name}.catalog"), import_module(f"{name}.matching")
