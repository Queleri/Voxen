"""Windows shell identity for the Python-hosted Voxen window."""
import ctypes
from ctypes import wintypes as w
from pathlib import Path
import uuid

APP_ID = 'Voxen.Desktop'
ROOT = Path(__file__).resolve().parents[1]

class GUID(ctypes.Structure):
    _fields_ = [('data', ctypes.c_ubyte * 16)]
    def __init__(self, text):
        super().__init__((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))

class PropertyKey(ctypes.Structure):
    _fields_ = [('format', GUID), ('pid', w.DWORD)]

class VariantData(ctypes.Union):
    _fields_ = [('pointer', ctypes.c_void_p), ('alignment', ctypes.c_longlong), ('space', ctypes.c_byte * 16)]

class PropVariant(ctypes.Structure):
    _anonymous_ = ('value',)
    _fields_ = [('vt', w.USHORT), ('reserved', w.USHORT * 3), ('value', VariantData)]

def _check(code):
    if code < 0:
        raise OSError(f'Windows shell property failed (HRESULT {code & 0xffffffff:08x}).')

def _method(store, index, result, *arguments):
    table = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(table[index])

def set_process_identity():
    call = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    call.argtypes = [w.LPCWSTR]
    call.restype = ctypes.c_long
    _check(call(APP_ID))

def properties(hwnd, values=None):
    """Read or write only Voxen's AppUserModel properties; no global shell changes."""
    store = ctypes.c_void_p()
    iid = GUID('886d8eeb-8cf2-4446-8d02-cdba1dbdcf99')
    get = ctypes.windll.shell32.SHGetPropertyStoreForWindow
    get.argtypes = [w.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    get.restype = ctypes.c_long
    _check(get(hwnd, ctypes.byref(iid), ctypes.byref(store)))
    names = {'command': 2, 'icon': 3, 'name': 4, 'app_id': 5}
    result = {}
    try:
        for name, pid in names.items():
            key = PropertyKey(GUID('9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3'), pid)
            variant = PropVariant()
            if values is not None:
                buffer = ctypes.create_unicode_buffer(values[name])
                variant.vt = 31  # VT_LPWSTR, copied by IPropertyStore.SetValue.
                variant.pointer = ctypes.cast(buffer, ctypes.c_void_p)
                _check(_method(store, 6, ctypes.c_long, ctypes.POINTER(PropertyKey), ctypes.POINTER(PropVariant))(
                    store, ctypes.byref(key), ctypes.byref(variant)))
            else:
                _check(_method(store, 5, ctypes.c_long, ctypes.POINTER(PropertyKey), ctypes.POINTER(PropVariant))(
                    store, ctypes.byref(key), ctypes.byref(variant)))
                try:
                    result[name] = ctypes.wstring_at(variant.pointer) if variant.vt == 31 and variant.pointer else ''
                finally:
                    ctypes.windll.ole32.PropVariantClear(ctypes.byref(variant))
    finally:
        _method(store, 2, w.ULONG)(store)
    return result

def apply_window(window):
    window.native.ShowIcon = True
    properties(window.native.Handle.ToInt64(), {
        'command': '"' + str(ROOT / 'Voxen.exe') + '"',
        'icon': str(ROOT / 'voxen.ico') + ',0',
        'name': 'Voxen',
        'app_id': APP_ID,
    })
