"""Run one MCP application on explicit IPv4 interfaces with per-interface source limits."""
from contextlib import ExitStack
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import socket

import uvicorn

from core.storage.files import BASE, jread


def listeners(config):
    local = "127.0.0.1"
    routes = {local: (IPv4Network(local),)}
    entries = config.get("studioListeners", {})
    if not isinstance(entries, dict):
        raise ValueError("studioListeners 必须是监听地址到来源白名单的映射")
    for host, sources in entries.items():
        address = IPv4Address(host)
        if address.is_unspecified or address.is_multicast:
            raise ValueError(f"请指定本机网卡地址：{host}")
        # Accept existing single-CIDR configurations as well as lists.
        if isinstance(sources, str):
            sources = [sources]
        if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
            raise ValueError(f"{host} 的来源白名单应为 IPv4 地址或 CIDR 数组")
        networks = tuple(IPv4Network(s) for s in sources)
        if any(n.prefixlen == 0 or n.is_multicast for n in networks):
            raise ValueError(f"{host} 的白名单不能包含全网或组播网段")
        if address.is_loopback and any(not n.is_loopback for n in networks):
            raise ValueError("回环监听地址只能允许本机来源")
        if networks:
            routes[host] = tuple(dict.fromkeys(routes.get(host, ()) + networks))
    return routes


def restrict(app, routes):
    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            networks = routes.get(scope["server"][0], ())
            client = IPv4Address(scope["client"][0])
            if not any(client in network for network in networks):
                await send({"type": "http.response.start", "status": 403, "headers": []})
                await send({"type": "http.response.body", "body": b"Forbidden"})
                return
        await app(scope, receive, send)
    return guarded


def serve(app):
    config = jread(Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).absolute())
    routes = listeners(config)
    port = app.settings.port
    security = app.settings.transport_security
    security.allowed_hosts.extend(f"{host}:{port}" for host in routes)
    http = restrict(app.streamable_http_app(), routes)
    server = uvicorn.Server(uvicorn.Config(http, proxy_headers=False, ws="none"))
    with ExitStack() as stack:
        sockets = []
        for host in routes:
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            sock.bind((host, port))
            sockets.append(sock)
        server.run(sockets=sockets)
