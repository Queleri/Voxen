"""A small Win32 global hotkey listener with no external dependencies."""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes


WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_CONTROL = 0x0002
MOD_ALT = 0x0001
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
VK_RETURN = 0x0D
VK_R = 0x52


class GlobalHotkey:
    """Register one Win32 hotkey and invoke a thread-safe callback."""

    def __init__(self, callback, modifiers=MOD_CONTROL | MOD_SHIFT, key=VK_SPACE, hotkey_id=0x56A1):
        self.callback = callback
        self.modifiers = modifiers
        self.key = key
        self.hotkey_id = hotkey_id
        self.thread = None
        self.thread_id = 0
        self.registered = False
        self._ready = threading.Event()
        self._lock = threading.Lock()

    def start(self):
        if os.name != 'nt':
            return False
        with self._lock:
            if self.thread and self.thread.is_alive():
                return self.registered
            self._ready.clear()
            self.thread = threading.Thread(target=self._run,name='VoxenHotkey',daemon=True)
            self.thread.start()
        self._ready.wait(.5)
        return self.registered

    def _run(self):
        user32=ctypes.windll.user32
        kernel32=ctypes.windll.kernel32
        self.thread_id=kernel32.GetCurrentThreadId()
        hotkey_id=self.hotkey_id
        self.registered=bool(user32.RegisterHotKey(None,hotkey_id,self.modifiers|MOD_NOREPEAT,self.key))
        self._ready.set()
        if not self.registered:
            self.thread_id=0
            return
        message=wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message),None,0,0)>0:
                if message.message==WM_HOTKEY and message.wParam==hotkey_id:
                    self.callback()
        finally:
            user32.UnregisterHotKey(None,hotkey_id)
            self.registered=False; self.thread_id=0

    def stop(self):
        thread_id=self.thread_id
        if thread_id and os.name=='nt':
            ctypes.windll.user32.PostThreadMessageW(thread_id,WM_QUIT,0,0)
        thread=self.thread
        if thread and thread.is_alive() and thread is not threading.current_thread():thread.join(.5)
        self.thread=None; self.registered=False; self.thread_id=0
