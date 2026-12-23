"""fal CDN v3 + queue REST. Only fixed origins receive credentials. No POST replay."""
import json
import re
from urllib.parse import urlsplit

import httpx

from infrastructure.services.vault import resolve

QUEUE = "https://queue.fal.run"
REST = "https://rest.fal.ai"
CDN = "https://v3.fal.media"
MODELS = {
    "sand-ai/magi-2/reference-to-video": {
        "usdCentsPerSecond": 10, "resolution": "1080p", "seconds": (4, 30),
        "ratios": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
        "maxImages": 10, "maxVideos": 5, "referenceSeconds": (2, 30),
    }
}


class RemoteError(Exception):
    """Never include headers, signed URLs, service payloads or raw exceptions."""

    def __init__(self, stage, code=0):
        self.stage = stage
        self.code = code
        super().__init__(stage)


def _media_url(value):
    if isinstance(value, str) and len(value) <= 4096 and re.fullmatch(
            r"https://v[0-9]+[a-z]?\.fal\.media/files/[^\s\\#]+", value):
        return value
    raise RemoteError("media_origin")


def _check(response, stage):
    if not 200 <= response.status_code < 300:
        raise RemoteError(stage, response.status_code)


def _bytes(response, maximum):
    buf = bytearray()
    for chunk in response.iter_bytes(65536):
        if len(buf) + len(chunk) > maximum:
            raise RemoteError("size_limit")
        buf.extend(chunk)
    return bytes(buf)


class Queue:
    def __init__(self, unit):
        self.model = unit["model"]
        self.queue_key = resolve(unit["effectiveCredential"], QUEUE)
        self.upload_id = unit["upload"]["credential"]
        self.client = httpx.Client(timeout=httpx.Timeout(90, connect=10), trust_env=False,
                                   follow_redirects=False, headers={"Accept-Encoding": "identity"})

    def close(self):
        self.client.close()

    def _json(self, stage, method, url, auth, **kwargs):
        headers = {"Authorization": auth, **kwargs.pop("headers", {})}
        try:
            with self.client.stream(method, url, headers=headers, **kwargs) as response:
                _check(response, stage)
                body = _bytes(response, 1024 * 1024)
                if auth.split(" ", 1)[1].encode() in body or self.queue_key.encode() in body:
                    raise RemoteError("credential_echo")
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise RemoteError(stage)
                return data
        except (httpx.HTTPError, ValueError, UnicodeError, RecursionError):
            raise RemoteError(stage) from None

    def upload(self, media):
        auth = self._json("token", "POST", REST + "/storage/auth/token?storage_type=fal-cdn-v3",
                          "Key " + resolve(self.upload_id, REST), json={})
        scheme, token = auth.get("token_type"), auth.get("token")
        if not (isinstance(scheme, str) and re.fullmatch("[a-zA-Z]{1,32}", scheme)
                and isinstance(token, str) and re.fullmatch("[!-~]{1,16384}", token)):
            raise RemoteError("token")
        urls = {"image": [], "video": []}
        for info, raw in media:
            name = info["sha256"] + info["extension"]
            data = self._json("upload", "POST", CDN + "/files/upload", f"{scheme} {token}",
                              content=raw, headers={"Content-Type": info["mime"], "X-Fal-File-Name": name})
            urls[info["role"]].append(_media_url(data.get("access_url")))
        return urls

    def submit(self, params, urls):
        body = dict(params, reference_image_urls=urls["image"], reference_video_urls=urls["video"])
        result = self._json("submit", "POST", QUEUE + "/" + self.model, "Key " + self.queue_key,
                            json=body, headers={"X-Fal-No-Retry": "1"})
        rid = result.get("request_id")
        if not isinstance(rid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", rid):
            raise RemoteError("submit")
        return rid

    def poll(self, rid, limit):
        # Queue status/result routes omit the model subpath. Ignore links supplied in responses.
        app = "/".join(self.model.split("/")[:2])
        url = f"{QUEUE}/{app}/requests/{rid}"
        auth = "Key " + self.queue_key
        status = self._json("status", "GET", url + "/status", auth)
        if status.get("request_id", rid) != rid:
            raise RemoteError("request_mismatch")
        state = status.get("status")
        if state in ("IN_QUEUE", "IN_PROGRESS"):
            return state.lower(), None, None
        if state in ("FAILED", "CANCELLED") or status.get("error"):
            return "failed", None, None
        if state != "COMPLETED":
            raise RemoteError("status")
        result = self._json("result", "GET", url, auth)
        video = result.get("video")
        if not isinstance(video, dict) or result.get("request_id", rid) != rid:
            raise RemoteError("result")
        source = _media_url(video.get("url"))
        try:
            with self.client.stream("GET", source) as response:
                _check(response, "download")
                raw = _bytes(response, limit)
        except (httpx.HTTPError, ValueError):
            raise RemoteError("download") from None
        if type(video.get("file_size")) is int and video["file_size"] != len(raw):
            raise RemoteError("incomplete")
        return "completed", raw, urlsplit(source).hostname
