"""Private DPAPI operations and address-bound credential resolution for adapters."""
import ctypes
from ctypes import wintypes
import os
import re

from infrastructure.services.store import catalog


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def protect(content, *, decrypt=False):
    if os.name != "nt":
        raise ValueError("本机加密需要 Windows DPAPI")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    func = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    func.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    func.restype = wintypes.BOOL
    buf = ctypes.create_string_buffer(content)
    source = Blob(len(content), ctypes.addressof(buf))
    output = Blob()
    if not func(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ValueError("DPAPI 操作失败，请检查 Windows 用户或重新录入密钥")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(output.data, 0, output.size)
        kernel.LocalFree(output.data)


def resolve(cid, address):
    with catalog() as (state, db):
        row = db.execute("SELECT secret FROM vault WHERE id=? AND address=?", (cid, address)).fetchone()
        if not row or not address.startswith("https://"):
            raise ValueError("请在本机为该 HTTPS 接入地址配置凭证")
        c = state["credentials"][cid]
        value = protect(row[0], decrypt=True).decode() if c["kind"] == "dpapi" else os.getenv(c["ref"], "")
        if not re.fullmatch(r"[!-~]{1,4096}", value):
            raise ValueError("凭证不可用，请检查执行环境")
        return value
