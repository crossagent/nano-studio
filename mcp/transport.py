"""Authenticated MCP transport and strict tool invocation shared by all roles."""
import asyncio
import base64
import hmac
import inspect
import re
import secrets
import time
from http.cookies import SimpleCookie, CookieError
from urllib.parse import parse_qs
from functools import wraps
from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP
from pydantic import TypeAdapter
from starlette.responses import HTMLResponse, Response

from exchange import Id


class StudioMCP(FastMCP):
    _database_error = ()

    def tool(self, *args, **kwargs):
        register = super().tool(*args, **kwargs)

        def decorate(fn):
            if inspect.iscoroutinefunction(fn):
                return register(fn)

            @wraps(fn)
            async def offload(*args, **kwargs):
                try:
                    return await asyncio.to_thread(fn, *args, **kwargs)
                except self._database_error:
                    raise ValueError("planning database operation failed") from None
            register(offload)
            return fn
        return decorate

    async def list_tools(self):
        exposed = await super().list_tools()
        for tool in exposed:
            tool.inputSchema["additionalProperties"] = False
        return exposed

    async def call_tool(self, name, arguments):
        tool = next((t for t in await self.list_tools() if t.name == name), None)
        if not tool or not Draft202012Validator(tool.inputSchema).is_valid(arguments):
            raise ValueError("unknown tool or invalid arguments")
        return await super().call_tool(name, arguments)


VIEW_SESSION_AGE = 30 * 24 * 60 * 60
VIEW_SESSION_COOKIE = "__Secure-nano_studio_view"


def _viewer_login_page(failed=False):
    message = '<p role="alert">密码不正确，请重试。</p>' if failed else ''
    html = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nano Studio · 登录</title>
<style>body{font:16px system-ui,sans-serif;background:#101218;color:#f1f2f6;margin:0;min-height:100dvh;display:grid;place-items:center}
main{box-sizing:border-box;width:min(92vw,380px);padding:32px;background:#1b202b;border:1px solid #353d4e;border-radius:16px}h1{margin:0 0 12px}p{color:#bdc6d5;line-height:1.5}label{display:block;margin:20px 0 8px}input,button{box-sizing:border-box;width:100%;font:inherit;padding:12px;border-radius:8px}input{background:#101218;color:#fff;border:1px solid #566078}button{margin-top:20px;background:#bdd8ff;color:#162339;border:0;font-weight:600}a{color:#bdd8ff}</style>
<main><h1>Nano Studio</h1><p>让 AI 持续交付。</p><p>登录后，本设备 30 天内无需重新输入密码。</p>''' + message + '''
<form method="post" action="/workbench/login" autocomplete="on">
<label for="username">账号</label><input id="username" name="username" value="studio" autocomplete="username" readonly>
<label for="password">密码</label><input id="password" name="password" type="password" autocomplete="current-password" required>
<button type="submit">登录工作台</button></form><p><a href="/">返回首页</a></p></main></html>'''
    return HTMLResponse(html, status_code=401, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex, nofollow",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    })


def _viewer_session_key(view_token, cloud_host, view_project):
    # Separate the cookie signing purpose from the Basic credential and bind scope.
    return hmac.digest(view_token.encode("ascii"),
                       f"nano-studio-view-v1:{cloud_host}:{view_project}".encode("ascii"), "sha256")


def _new_view_session(key):
    payload = f"{int(time.time()) + VIEW_SESSION_AGE}.{secrets.token_hex(16)}"
    return payload + "." + hmac.digest(key, payload.encode("ascii"), "sha256").hex()


def _valid_view_session(headers, key):
    cookies = [v for k, v in headers if k.lower() == b"cookie"]
    if len(cookies) != 1:
        return False
    try:
        values = SimpleCookie()
        values.load(cookies[0].decode("ascii"))
        value = values[VIEW_SESSION_COOKIE].value
    except (UnicodeError, CookieError, KeyError):
        return False
    if not re.fullmatch(r"[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}", value):
        return False
    expiry, nonce, signature = value.split(".")
    now = int(time.time())
    if not now < int(expiry) <= now + VIEW_SESSION_AGE:
        return False
    expected = hmac.digest(key, f"{expiry}.{nonce}".encode("ascii"), "sha256").hex()
    return hmac.compare_digest(signature, expected)


async def _viewer_form(scope, receive):
    # Read only a small normal HTML form; never log or echo password contents.
    kinds = [v.split(b";",1)[0].strip().lower() for k,v in scope["headers"] if k.lower()==b"content-type"]
    if kinds != [b"application/x-www-form-urlencoded"]:
        return {}
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return {}
        body += message.get("body", b"")
        if len(body) > 4096:
            return {}
        if not message.get("more_body", False):
            break
    try:
        return parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True, max_num_fields=2)
    except (UnicodeError, ValueError):
        return {}


def authorize(app, port, token, *, cloud_host=None, cloud_origin=None,
              landing=None, viewer=None, view_token=None, view_project=None):
    if cloud_origin is not None and (not cloud_host or cloud_origin != "https://" + cloud_host):
        raise ValueError("origin must match the configured cloud service")
    allowed_origin = [cloud_origin.encode("ascii")] if cloud_origin else []
    credential = b"Bearer " + token.encode("ascii")
    host = (cloud_host or f"127.0.0.1:{port}").encode("ascii")

    if view_token or view_project:
        if (not viewer or not view_token or not re.fullmatch(r"[a-zA-Z0-9_=-]{32,}", view_token)
                or token == view_token or not view_project):
            raise ValueError("require a separate view credential and explicit project scope")
        if view_project != "*":
            TypeAdapter(Id).validate_python(view_project)
        browser_auth = b"Basic " + base64.b64encode(("studio:" + view_token).encode("ascii"))
    session_key = _viewer_session_key(view_token, cloud_host, view_project) if viewer and view_token and cloud_host else None
    session_origin = [("https://" + cloud_host).encode("ascii")] if session_key else []


    async def restricted(scope, receive, send):
        if scope["type"] == "http":
            headers = scope["headers"]
            auth = [v for k, v in headers if k.lower() == b"authorization"]
            hosts = [v for k, v in headers if k.lower() == b"host"]
            origins = [v for k, v in headers if k.lower() == b"origin"]
            session_route = session_key and scope["path"] in ("/workbench/login", "/workbench/logout")
            expected_origin = session_origin if session_route else allowed_origin
            if ((cloud_host is None and scope["client"][0] != "127.0.0.1") or hosts != [host]
                    or (origins and origins != expected_origin)):
                return await Response(status_code=403)(scope, receive, send)
            if cloud_host and landing is not None and scope["path"] == "/":
                if scope["method"] != "GET" or scope.get("query_string"):
                    return await Response(status_code=404)(scope, receive, send)
                if len(auth) > 1:
                    return await Response(status_code=403)(scope, receive, send)
                return await landing(scope, receive, send)
            if session_route:
                if scope["method"] != "POST" or scope.get("query_string"):
                    return await Response(status_code=404)(scope, receive, send)
                if origins != session_origin or len(auth) > 1:
                    return await Response(status_code=403)(scope, receive, send)
                response = Response(status_code=303, headers={"Location": "/workbench", "Cache-Control": "no-store"})
                if scope["path"] == "/workbench/logout":
                    response.delete_cookie(VIEW_SESSION_COOKIE, path="/workbench", secure=True, httponly=True, samesite="lax")
                else:
                    form = await _viewer_form(scope, receive)
                    password = form.get("password", [])
                    if (form.get("username") != ["studio"] or len(password) != 1 or
                            not hmac.compare_digest(password[0].encode("utf-8"), view_token.encode("ascii"))):
                        return await _viewer_login_page(failed=True)(scope, receive, send)
                    response.set_cookie(VIEW_SESSION_COOKIE, _new_view_session(session_key),
                                        max_age=VIEW_SESSION_AGE, path="/workbench", secure=True,
                                        httponly=True, samesite="lax")
                return await response(scope, receive, send)
            if viewer and scope["path"] == "/workbench":
                if scope["method"] != "GET" or scope.get("query_string"):
                    return await Response(status_code=404)(scope, receive, send)
                if len(auth) == 1 and hmac.compare_digest(auth[0], credential):
                    project = None
                elif view_token and len(auth) == 1 and hmac.compare_digest(auth[0], browser_auth):
                    project = None if view_project == "*" else view_project
                elif session_key and not auth and _valid_view_session(headers, session_key):
                    project = None if view_project == "*" else view_project
                else:
                    if session_key:
                        return await _viewer_login_page()(scope, receive, send)
                    challenge = 'Basic realm="Studio viewer"' if view_token else "Bearer"
                    return await Response(status_code=401, headers={
                        "WWW-Authenticate": challenge, "Cache-Control": "no-store"})(scope, receive, send)
                try:
                    result = await asyncio.to_thread(viewer, project)
                except Exception:
                    result = Response(status_code=404, headers={"Cache-Control":"no-store"})
                return await result(scope, receive, send)
            if len(auth) != 1 or not hmac.compare_digest(auth[0], credential):
                return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            if cloud_host is not None and scope["path"] != "/mcp":
                return await Response(status_code=404)(scope, receive, send)
        await app(scope, receive, send)
    return restricted


class StartupError(ValueError):
    """Only fixed categories and explicitly allowed SQLSTATE may cross the CLI boundary."""
