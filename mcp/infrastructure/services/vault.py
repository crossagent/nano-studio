"""Local provisioning only. The MCP surface never accepts or returns secrets."""
import ctypes
from ctypes import wintypes
import os
import re

from infrastructure.services.registry import catalog, check_url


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


def provision(cid, address, value, expected, *, endpoint=None):
    check_url(address)
    if not address.startswith("https://"):
        raise ValueError("密钥只允许发送至 HTTPS 地址")
    with catalog() as (state, db):
        c = state["credentials"].get(cid)
        if endpoint is not None:
            ep = state["endpoints"].get(endpoint)
            if not ep or ep["kind"] != "api" or ep["address"] != address:
                raise ValueError("接入点已变更，请刷新后重试")
        if not c or c != expected:
            raise ValueError("凭证已变更，请重新录入")
        if c["kind"] == "dpapi":
            if not re.fullmatch(r"[!-~]{1,4096}", value):
                raise ValueError("请输入有效的 API Key")
            secret = protect(value.encode())
        else:
            secret = None
        db.execute("INSERT OR REPLACE INTO vault VALUES (?,?,?)", (cid, address.rstrip("/"), secret))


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
