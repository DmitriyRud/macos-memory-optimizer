"""macos-memory-optimizer (mmo).

Observes memory pressure, estimates LLM sizes, inventories launchd services and evaluates a
LOCAL_AI admission window. Only `plan --apply` and `rollback` change system state, after a
preview and a confirmation (mmo.executor).
See docs/spec/ for the contracts this code implements.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("macos-memory-optimizer")
except PackageNotFoundError:
    __version__ = "0.2.0"
