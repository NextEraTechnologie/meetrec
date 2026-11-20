"""Raccourcis clavier globaux sur macOS : Carbon RegisterEventHotKey.

Contrairement à un écouteur de clavier, cette API ne demande aucune autorisation (ni Accessibilité, ni Surveillance
de l'entrée) : macOS réserve la combinaison à MeetRec et le prévient quand elle est pressée. Les rappels arrivent sur
le fil principal, dans la boucle d'événements de Qt.
"""
from __future__ import annotations

import ctypes
from typing import Callable

from .hotkey_parse import parse_hotkey, to_mac

CARBON = "/System/Library/Frameworks/Carbon.framework/Carbon"
SIGNATURE = 0x4D525243  # « MRRC »
K_EVENT_CLASS_KEYBOARD = 0x6B657962  # 'keyb'
K_EVENT_HOT_KEY_PRESSED = 5
K_EVENT_PARAM_DIRECT_OBJECT = 0x2D2D2D2D  # '----'
TYPE_EVENT_HOT_KEY_ID = 0x686B6964  # 'hkid'


class EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class HotkeyManager:
    def __init__(self) -> None:
        self._carbon = None
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._refs: dict[int, ctypes.c_void_p] = {}
        self._next_id = 1
        self._handler = _HANDLER(self._on_event)  # gardé en vie : Carbon garde un pointeur dessus
        self._installed = False

    def _load(self):
        if self._carbon is None:
            c = ctypes.cdll.LoadLibrary(CARBON)
            c.GetApplicationEventTarget.restype = ctypes.c_void_p
            c.InstallEventHandler.argtypes = [ctypes.c_void_p, _HANDLER, ctypes.c_uint32, ctypes.POINTER(EventTypeSpec),
                                              ctypes.c_void_p, ctypes.c_void_p]
            c.InstallEventHandler.restype = ctypes.c_int32
            c.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p,
                                              ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
            c.RegisterEventHotKey.restype = ctypes.c_int32
            c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
            c.UnregisterEventHotKey.restype = ctypes.c_int32
            c.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                            ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
            c.GetEventParameter.restype = ctypes.c_int32
            self._carbon = c
        return self._carbon

    def install(self, app) -> None:  # rien à brancher : Carbon passe par la boucle d'événements de l'application
        pass

    def _ensure_handler(self) -> bool:
        if self._installed:
            return True
        c = self._load()
        spec = EventTypeSpec(K_EVENT_CLASS_KEYBOARD, K_EVENT_HOT_KEY_PRESSED)
        status = c.InstallEventHandler(c.GetApplicationEventTarget(), self._handler, 1, ctypes.byref(spec), None, None)
        self._installed = status == 0
        return self._installed

    def register(self, text: str, callback: Callable[[], None]) -> bool:
        """Réserve le raccourci. False s'il est invalide ou déjà pris par une autre application."""
        parsed = parse_hotkey(text)
        mac = to_mac(*parsed) if parsed else None
        if mac is None or not self._ensure_handler():
            return False
        flags, code = mac
        ref = ctypes.c_void_p()
        hk_id = self._next_id
        status = self._load().RegisterEventHotKey(code, flags, EventHotKeyID(SIGNATURE, hk_id),
                                                  self._load().GetApplicationEventTarget(), 0, ctypes.byref(ref))
        if status != 0:
            return False
        self._next_id += 1
        self._callbacks[hk_id] = callback
        self._refs[hk_id] = ref
        return True

    def unregister_all(self) -> None:
        if self._carbon is not None:
            for ref in self._refs.values():
                self._carbon.UnregisterEventHotKey(ref)
        self._refs.clear()
        self._callbacks.clear()

    def _on_event(self, _next_handler, event, _user_data) -> int:
        hk = EventHotKeyID()
        status = self._load().GetEventParameter(event, K_EVENT_PARAM_DIRECT_OBJECT, TYPE_EVENT_HOT_KEY_ID, None,
                                                ctypes.sizeof(hk), None, ctypes.byref(hk))
        callback = self._callbacks.get(hk.id) if status == 0 and hk.signature == SIGNATURE else None
        if callback is not None:
            try:
                callback()
            except Exception:  # noqa: BLE001 — une erreur dans un rappel ne doit pas casser la boucle d'événements
                import traceback

                traceback.print_exc()
        return 0