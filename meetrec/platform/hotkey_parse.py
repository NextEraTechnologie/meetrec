"""Lecture d'un raccourci « Ctrl+Alt+R » : partie commune à toutes les plateformes (sans API système)."""
from __future__ import annotations

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000

_MODS = {"CTRL": MOD_CONTROL, "CONTROL": MOD_CONTROL, "ALT": MOD_ALT, "OPTION": MOD_ALT, "SHIFT": MOD_SHIFT,
         "MAJ": MOD_SHIFT, "WIN": MOD_WIN, "CMD": MOD_WIN, "COMMAND": MOD_WIN, "META": MOD_WIN}
_KEYS = {"SPACE": 0x20, "ESPACE": 0x20, "PAUSE": 0x13, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23}
_KEY_NAMES = {0x20: "<space>", 0x13: "<pause>", 0x2D: "<insert>", 0x24: "<home>", 0x23: "<end>"}


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """« Ctrl+Alt+R » → (modificateurs, code de touche virtuelle Windows). None si invalide.

    Ce codage sert de forme commune : Windows l'utilise tel quel, macOS le convertit (voir to_pynput).
    """
    mods, vk = 0, 0
    for part in (p.strip().upper() for p in text.split("+") if p.strip()):
        if part in _MODS:
            mods |= _MODS[part]
        elif len(part) == 1 and (part.isalpha() or part.isdigit()):
            vk = ord(part)
        elif part.startswith("F") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif part in _KEYS:
            vk = _KEYS[part]
        else:
            return None
    if not vk or not mods:
        return None
    return mods, vk


def to_pynput(mods: int, vk: int) -> str:
    """(modificateurs, touche) → combinaison pynput, ex. « <ctrl>+<alt>+r » (macOS : Ctrl et Option)."""
    parts = []
    for bit, name in ((MOD_CONTROL, "<ctrl>"), (MOD_ALT, "<alt>"), (MOD_SHIFT, "<shift>"), (MOD_WIN, "<cmd>")):
        if mods & bit:
            parts.append(name)
    if 0x70 <= vk <= 0x87:
        parts.append(f"<f{vk - 0x70 + 1}>")
    elif vk in _KEY_NAMES:
        parts.append(_KEY_NAMES[vk])
    else:
        parts.append(chr(vk).lower())
    return "+".join(parts)