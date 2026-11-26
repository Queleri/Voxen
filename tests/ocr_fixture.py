"""Separate-process high-contrast target for native screen OCR smoke."""
import ctypes
import sys
import tkinter as tk

user32 = ctypes.windll.user32
if hasattr(user32, 'SetThreadDpiAwarenessContext'):
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
x, y = map(int, sys.argv[1:3])
root = tk.Tk()
root.geometry(f'600x180{x:+d}{y:+d}')
root.configure(bg='white')
root.attributes('-topmost', True)
tk.Label(root, text='VOXEN TEST 4827', font=('Arial', 36, 'bold'),
         fg='black', bg='white').pack(expand=True)
root.update()
print('READY', flush=True)
root.mainloop()
