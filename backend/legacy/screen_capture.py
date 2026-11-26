"""Interactive Windows region selection and dependency-free PNG capture."""
import ctypes
import struct
import zlib
from ctypes import wintypes
from pathlib import Path


def _png_chunk(kind,data):
    return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)


def capture_png(path,left,top,width,height):
    if width<2 or height<2:raise ValueError('Выделите область побольше.')
    user32,gdi32=ctypes.windll.user32,ctypes.windll.gdi32
    handle=getattr(wintypes,'HGDIOBJ',wintypes.HANDLE)
    user32.GetDC.argtypes=[wintypes.HWND]; user32.GetDC.restype=wintypes.HDC
    user32.ReleaseDC.argtypes=[wintypes.HWND,wintypes.HDC]; user32.ReleaseDC.restype=ctypes.c_int
    gdi32.CreateCompatibleDC.argtypes=[wintypes.HDC]; gdi32.CreateCompatibleDC.restype=wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes=[wintypes.HDC,ctypes.c_int,ctypes.c_int]; gdi32.CreateCompatibleBitmap.restype=wintypes.HBITMAP
    gdi32.SelectObject.argtypes=[wintypes.HDC,handle]; gdi32.SelectObject.restype=handle
    gdi32.BitBlt.argtypes=[wintypes.HDC,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,
                          wintypes.HDC,ctypes.c_int,ctypes.c_int,wintypes.DWORD]; gdi32.BitBlt.restype=wintypes.BOOL
    gdi32.GetDIBits.argtypes=[wintypes.HDC,wintypes.HBITMAP,wintypes.UINT,wintypes.UINT,
                             ctypes.c_void_p,ctypes.c_void_p,wintypes.UINT]; gdi32.GetDIBits.restype=ctypes.c_int
    gdi32.DeleteObject.argtypes=[handle]; gdi32.DeleteObject.restype=wintypes.BOOL
    gdi32.DeleteDC.argtypes=[wintypes.HDC]; gdi32.DeleteDC.restype=wintypes.BOOL
    screen=user32.GetDC(0); memory=gdi32.CreateCompatibleDC(screen); bitmap=gdi32.CreateCompatibleBitmap(screen,width,height)
    old=gdi32.SelectObject(memory,bitmap)
    try:
        if not gdi32.BitBlt(memory,0,0,width,height,screen,left,top,0x00CC0020):raise ctypes.WinError()
        class Header(ctypes.Structure):
            _fields_=[('size',wintypes.DWORD),('width',ctypes.c_long),('height',ctypes.c_long),('planes',wintypes.WORD),
                      ('bits',wintypes.WORD),('compression',wintypes.DWORD),('image_size',wintypes.DWORD),
                      ('xppm',ctypes.c_long),('yppm',ctypes.c_long),('colors',wintypes.DWORD),('important',wintypes.DWORD)]
        header=Header(ctypes.sizeof(Header),width,-height,1,32,0,width*height*4,0,0,0,0)
        pixels=(ctypes.c_ubyte*(width*height*4))()
        if not gdi32.GetDIBits(memory,bitmap,0,height,pixels,ctypes.byref(header),0):raise ctypes.WinError()
        data=bytes(pixels); rows=[]
        for y in range(height):
            bgra=data[y*width*4:(y+1)*width*4]; rgb=bytearray(width*3)
            rgb[0::3]=bgra[2::4]; rgb[1::3]=bgra[1::4]; rgb[2::3]=bgra[0::4]
            rows.append(b'\0'+bytes(rgb))
        png=(b'\x89PNG\r\n\x1a\n'+_png_chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+
             _png_chunk(b'IDAT',zlib.compress(b''.join(rows),6))+_png_chunk(b'IEND',b''))
        path=Path(path); path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(png); return path
    finally:
        gdi32.SelectObject(memory,old); gdi32.DeleteObject(bitmap); gdi32.DeleteDC(memory); user32.ReleaseDC(0,screen)


def select_region(root, cancel=None, on_ready=None):
    """Select physical virtual-desktop coordinates without taking a screenshot."""
    import tkinter as tk
    user32=ctypes.windll.user32
    x,y=user32.GetSystemMetrics(76),user32.GetSystemMetrics(77)
    width,height=user32.GetSystemMetrics(78),user32.GetSystemMetrics(79)
    overlay=tk.Toplevel(root); overlay.overrideredirect(True); overlay.geometry(f'{width}x{height}{x:+d}{y:+d}')
    overlay.configure(bg='black'); overlay.attributes('-topmost',True); overlay.attributes('-alpha',.32)
    canvas=tk.Canvas(overlay,bg='black',highlightthickness=0,cursor='crosshair'); canvas.pack(fill='both',expand=True)
    hint=canvas.create_text(24,24,anchor='nw',fill='white',font=('Segoe UI Semibold',16),
                            text='Выделите область мышью · затем подтвердите снимок в Voxen · Esc — отмена')
    result={'start':None,'rect':None,'box':None,'accepted':False}
    def press(event):
        result['start']=(event.x_root,event.y_root); result['rect']=None
        canvas.itemconfigure(hint,text='Выделяю область…')
        if result['box']:canvas.delete(result['box'])
        result['box']=canvas.create_rectangle(event.x,event.y,event.x,event.y,outline='#e4e4e7',width=4)
    def move(event):
        if result['start']:
            sx,sy=result['start']; canvas.coords(result['box'],sx-overlay.winfo_rootx(),sy-overlay.winfo_rooty(),event.x,event.y)
    def release(event):
        if result['start']:
            sx,sy=result['start']; w,h=abs(event.x_root-sx),abs(event.y_root-sy)
            result['start']=None
            if w>=8 and h>=8:
                result['rect']=(min(sx,event.x_root),min(sy,event.y_root),w,h)
                result['accepted']=True; overlay.after_idle(overlay.destroy)
            else:
                result['rect']=None; canvas.itemconfigure(hint,text='Область слишком мала. Выделите её ещё раз.')
    canvas.bind('<ButtonPress-1>',press); canvas.bind('<B1-Motion>',move); canvas.bind('<ButtonRelease-1>',release)
    def watch_cancel():
        if cancel is not None and cancel.is_set():overlay.destroy()
        elif overlay.winfo_exists():overlay.after(100,watch_cancel)
    overlay.bind('<Escape>',lambda event:overlay.destroy()); overlay.focus_force(); overlay.grab_set()
    if cancel is not None:overlay.after(100,watch_cancel)
    if on_ready is not None:on_ready()
    root.wait_window(overlay)
    return result['rect'] if result['accepted'] else None


