"""Windows DPAPI helpers for locally protected service credentials."""
import base64
import ctypes
from ctypes import wintypes


class DATA_BLOB(ctypes.Structure):
    _fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_byte))]


def _blob(data):
    buffer=ctypes.create_string_buffer(data)
    return DATA_BLOB(len(data),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_byte))),buffer


def protect(secret):
    if not secret:return ''
    source,keep=_blob(secret.encode('utf-8')); target=DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source),None,None,None,None,0,ctypes.byref(target)):
        raise ctypes.WinError()
    try:return base64.b64encode(ctypes.string_at(target.pbData,target.cbData)).decode('ascii')
    finally:ctypes.windll.kernel32.LocalFree(target.pbData)


def unprotect(value):
    if not value:return ''
    try:raw=base64.b64decode(value)
    except Exception:return ''
    source,keep=_blob(raw); target=DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source),None,None,None,None,0,ctypes.byref(target)):
        return ''
    try:return ctypes.string_at(target.pbData,target.cbData).decode('utf-8')
    finally:ctypes.windll.kernel32.LocalFree(target.pbData)
