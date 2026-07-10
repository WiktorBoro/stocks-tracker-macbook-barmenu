"""Infrastructure layer: durable configuration storage."""
from __future__ import annotations

from .config_store import ConfigSnapshot, ConfigStore

__all__ = ["ConfigSnapshot", "ConfigStore"]
