"""Run one MCP application on explicit IPv4 interfaces with per-interface source limits."""
from contextlib import ExitStack
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import socket

import uvicorn

from core.files import BASE, jread


def listeners(config):
    routes = {"127.0.0.1": IPv4Network("127.0.0.0/8")}
    private = [IPv4Network(cidr) for cidr in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"
    )]
    for host, cidr in config.get("studioListeners", {}).items():
        network = IPv4Network(cidr)
        if IPv4Address(host) not in network or not any(network.subnet_of(n) for n in private):
            raise ValueError(f"Invalid Studio network: {host} / {network}")
        routes[host] = network
    return routes


def restrict(app, routes):
    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            network = routes.get(scope["server"][0])
            if not network or IPv4Address(scope["client"][0]) not in network:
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
