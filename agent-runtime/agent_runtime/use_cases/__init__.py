"""Use cases are found by folder. Adding one never touches the runtime core.

Create use_cases/<name>/__init__.py that defines USE_CASE.
"""

import importlib
import pkgutil

from agent_runtime.agent.use_case import UseCase


def discover() -> dict[str, UseCase]:
    found: dict[str, UseCase] = {}
    for module in pkgutil.iter_modules(__path__):
        use_case = importlib.import_module(f"{__name__}.{module.name}").USE_CASE
        if use_case.name in found:
            raise RuntimeError(f"duplicate use case: {use_case.name}")
        found[use_case.name] = use_case
    return found
