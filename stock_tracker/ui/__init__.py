"""Presentation layer: menu-bar controller and local web settings UI."""
from __future__ import annotations

__all__ = ["MenuBarController", "SettingsServer"]


def __getattr__(name: str):
    # Lazy imports so pure-logic modules (formatting, renderers) can be tested
    # without importing rumps / AppKit.
    if name == "MenuBarController":
        from .menubar_app import MenuBarController

        return MenuBarController
    if name == "SettingsServer":
        from .settings_server import SettingsServer

        return SettingsServer
    raise AttributeError(name)
