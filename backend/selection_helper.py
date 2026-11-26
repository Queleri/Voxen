"""Run the reused Tk region selector outside the WebView2 process."""
import ctypes
import json
import tkinter as tk
from .legacy.screen_capture import select_region


def main():
    user32 = ctypes.windll.user32
    if hasattr(user32, 'SetThreadDpiAwarenessContext'):
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    root = tk.Tk()
    root.withdraw()
    try:
        rect = select_region(root, on_ready=lambda: print('READY', flush=True))
        print(json.dumps(rect), flush=True)
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
