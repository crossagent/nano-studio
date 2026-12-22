"""Single-use browser uploads. Never put plaintext into the MCP protocol."""
import base64
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from infrastructure.services.registry import catalog
from infrastructure.services.vault import provision

_pending = {}
_lock = Lock()


def begin(credential, endpoint):
    with catalog() as (state, _):
        c = state["credentials"].get(credential)
        ep = state["endpoints"].get(endpoint)
        if not c or c["kind"] != "dpapi" or not ep or ep["kind"] != "api" or not ep["address"].startswith("https://"):
            raise ValueError("请选择 Windows 加密凭证和 HTTPS API 接入点")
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
        _pending[ticket] = (now + 120, private, credential, c, endpoint, ep["address"])
    return dict(ticket=ticket, address=ep["address"], publicKey=base64.b64encode(public).decode())


def save(ticket, wrapped, iv, ciphertext):
    with _lock:
        entry = _pending.pop(ticket, None)
    if not entry or entry[0] <= monotonic():
        raise ValueError("表单已过期或已使用，请重新录入")
    _, private, cid, expected, eid, address = entry
    if len(wrapped) > 400 or len(iv) != 16 or len(ciphertext) > 5600:
        raise ValueError("无效的密文长度")
    try:
        key = private.decrypt(base64.b64decode(wrapped, validate=True), padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
        value = AESGCM(key).decrypt(base64.b64decode(iv, validate=True),
                                     base64.b64decode(ciphertext, validate=True), ticket.encode()).decode()
    except (ValueError, InvalidTag):
        raise ValueError("无法验证加密表单，请重新录入") from None
    provision(cid, address, value, expected, endpoint=eid)
    return {"saved": True}
