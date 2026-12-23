"""Single-use browser uploads. Never put plaintext into the MCP protocol."""
import base64
import os
import re
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import monotonic

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .store import catalog, check_url
from .vault import protect

_pending = {}
_lock = Lock()


def _target(state, credential, endpoint):
    credential_def = state["credentials"].get(credential)
    ep = state["endpoints"].get(endpoint)
    if not credential_def or not ep or ep["kind"] != "api" or not ep["address"].startswith("https://"):
        raise ValueError("请选择有效凭证和 HTTPS API 接入点")
    check_url(ep["address"])
    if ep["credential"] != credential and not any(
        s["endpoint"] == endpoint and s["credential"] == credential for s in state["services"].values()
    ):
        raise ValueError("凭证未关联此接入点，或关联已变更")
    return credential_def, ep


def check_target(credential, endpoint):
    with catalog() as (state, _):
        _target(state, credential, endpoint)


def begin(credential, endpoint):
    with catalog() as (state, _):
        c, ep = _target(state, credential, endpoint)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    ticket = token_urlsafe(32)
    with _lock:
        now = monotonic()
        for key in list(_pending):
            if _pending[key][0] <= now:
                del _pending[key]
        if len(_pending) >= 32:
            raise ValueError("待处理表单过多，请稍后再试")
        _pending[ticket] = (now + 120, private, credential, c, endpoint, ep)
    return dict(ticket=ticket, address=ep["address"], kind=c["kind"], ref=c["ref"],
                publicKey=base64.b64encode(public).decode())


def save(ticket, wrapped, iv, ciphertext):
    with _lock:
        entry = _pending.pop(ticket, None)
    if not entry or entry[0] <= monotonic():
        raise ValueError("表单已过期或已使用，请重新录入")
    _, private, cid, expected, eid, expected_ep = entry
    if len(wrapped) > 400 or len(iv) != 16 or len(ciphertext) > 5600:
        raise ValueError("无效的密文长度")
    try:
        key = private.decrypt(base64.b64decode(wrapped, validate=True), padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
        value = AESGCM(key).decrypt(base64.b64decode(iv, validate=True),
                                     base64.b64decode(ciphertext, validate=True), ticket.encode()).decode()
    except (ValueError, InvalidTag):
        raise ValueError("无法验证加密表单，请重新录入") from None
    if not re.fullmatch(r"[!-~]{1,4096}", value):
        raise ValueError("请输入有效的 API Key")
    with catalog() as (state, db):
        c, ep = _target(state, cid, eid)
        if c != expected or ep != expected_ep:
            raise ValueError("凭证或接入点已变更，请刷新后重试")
        if c["kind"] == "dpapi":
            secret = protect(value.encode())
        else:
            # A remote client must not grant itself access to an arbitrary server variable by name.
            if c["kind"] != "env" or not compare_digest(os.getenv(c["ref"], "").encode(), value.encode()):
                raise ValueError("服务器环境变量不可用或授权值不匹配")
            secret = None
        db.execute("INSERT OR REPLACE INTO vault VALUES (?,?,?)", (cid, ep["address"], secret))
    return {"saved": True}
