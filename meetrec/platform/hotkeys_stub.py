"""Raccourcis globaux indisponibles sur cette plateforme (Linux : tests et serveur)."""
from __future__ import annotations

from typing import Callable


class HotkeyManager:
    def install(self, app) -> None:
        pass

    def register(self, text: str, callback: Callable[[], None]) -> bool:
        return False

    def unregister_all(self) -> None:
        pass