"""Mythic+ Warcraft Logs Coach (`mplus_coach`) ADK package."""

from __future__ import annotations

from typing import Any

__all__ = ["agent", "app", "root_agent"]


def __getattr__(name: str) -> Any:
  """Lazily exposes ADK `app` and `root_agent` so stdlib utilities stay importable."""
  if name == "agent":
    from mplus_coach import agent as agent_module

    return agent_module
  if name in {"app", "root_agent"}:
    from mplus_coach import agent as agent_module

    return getattr(agent_module, name)
  raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
