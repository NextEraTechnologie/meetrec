"""Lecture d'un raccourci « Ctrl+Alt+R » : partie commune à toutes les plateformes (sans API système)."""
from __future__ import annotations

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000

_MODS = {"CTRL": MOD_CONTROL, "CONTROL": MOD_CONTROL, "ALT": MOD_ALT, "OPTION": MOD_ALT, "SHIFT": MOD_SHIFT,
         "MAJ": MOD_SHIFT, "WIN": MOD_WIN, "CMD": MOD_WIN, "COMMAND": MOD_WIN, "META": MOD_WIN}
_KEYS = {"SPACE": 0x20, "ESPACE": 0x20, "PAUSE": 0x13, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23}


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


# Codes de touche virtuels macOS (kVK_ANSI_*, kVK_F*) : disposition des touches, pas des caractères
_MAC_LETTERS = {"A": 0, "S": 1, "D": 2, "F": 3, "H": 4, "G": 5, "Z": 6, "X": 7, "C": 8, "V": 9, "B": 11, "Q": 12, "W": 13,
                "E": 14, "R": 15, "Y": 16, "T": 17, "O": 31, "U": 32, "I": 34, "P": 35, "L": 37, "J": 38, "K": 40,
                "N": 45, "M": 46}
_MAC_DIGITS = {"1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29}
_MAC_FKEYS = {1: 122, 2: 120, 3: 99, 4: 118, 5: 96, 6: 97, 7: 98, 8: 100, 9: 101, 10: 109, 11: 103, 12: 111,
              13: 105, 14: 107, 15: 113, 16: 106, 17: 64, 18: 79, 19: 80, 20: 90}
_MAC_OTHERS = {0x20: 49, 0x24: 115, 0x23: 119, 0x2D: 114}  # espace, début, fin, insertion (aide)
MAC_CMD, MAC_SHIFT, MAC_OPTION, MAC_CONTROL = 0x100, 0x200, 0x800, 0x1000


def to_mac(mods: int, vk: int) -> tuple[int, int] | None:
    """(modificateurs, touche) → (modificateurs Carbon, code de touche macOS), pour RegisterEventHotKey. None si sans équivalent."""
    flags = 0
    for bit, mac in ((MOD_CONTROL, MAC_CONTROL), (MOD_ALT, MAC_OPTION), (MOD_SHIFT, MAC_SHIFT), (MOD_WIN, MAC_CMD)):
        if mods & bit:
            flags |= mac
    if 0x70 <= vk <= 0x87:
        code = _MAC_FKEYS.get(vk - 0x70 + 1)
    elif vk in _MAC_OTHERS:
        code = _MAC_OTHERS[vk]
    elif chr(vk) in _MAC_LETTERS:
        code = _MAC_LETTERS[chr(vk)]
    else:
        code = _MAC_DIGITS.get(chr(vk))
    return (flags, code) if code is not None else None