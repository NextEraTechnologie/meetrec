"""Exclusion de capture indisponible sur cette plateforme (Linux : tests et serveur)."""
from __future__ import annotations


def set_excluded(widget, excluded: bool) -> bool:
    return False


def is_excluded(widget) -> bool:
    return False


def round_corners(widget) -> None:
    pass