"""One authenticated loopback connection per Studio-owned session worker."""

import json
import secrets
import socket
import time
import uuid


class Channel:
    def __init__(self, prefix, fields):
        self.prefix = prefix
        self.fields = frozenset(fields)
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(2)
        self.secret = secrets.token_hex(32)
        self.connection = None
        self.buffer = bytearray()

    def environment(self):
        return {self.prefix + "_PORT": str(self.listener.getsockname()[1]),
                self.prefix + "_KEY": self.secret}

    def close(self):
        self.listener.close()
        if self.connection:
            self.connection.close()
            self.connection = None

    def accept(self, session, process, timeout=300):
        end = time.monotonic() + timeout
        while (remaining := end - time.monotonic()) > 0:
            if process.poll() is not None:
                raise RuntimeError("工作进程在会话握手前退出，请查看会话日志")
            self.listener.settimeout(min(remaining, 1))
            try:
                conn, _ = self.listener.accept()
            except TimeoutError:
                continue
            # A listener, PID or unrelated process is never proof of readiness.
            try:
                conn.settimeout(2)
                with conn.makefile("rb") as reader:
                    hello = json.loads(reader.readline(1024))
                if hello == {"session": session, "key": self.secret, "pid": process.pid}:
                    self.listener.close()
                    self.connection = conn
                    return
            except (ValueError, OSError):
                pass
            conn.close()
        raise TimeoutError("等待会话握手超时，请查看会话日志")

    def request(self, args, timeout):
        token = uuid.uuid4().hex
        command = {k: v for k, v in args.items() if k in self.fields}
        end = time.monotonic() + timeout
        self.connection.settimeout(timeout)
        self.connection.sendall(json.dumps(dict(command, token=token), allow_nan=False).encode() + b"\n")
        while (remaining := end - time.monotonic()) > 0:
            while b"\n" in self.buffer:
                line, _, self.buffer = self.buffer.partition(b"\n")
                data = json.loads(line)
                if data["token"] == token:
                    return data
                # A previous status ping can return after its short deadline.
            self.connection.settimeout(remaining)
            chunk = self.connection.recv(65536)
            if not chunk:
                raise ConnectionError("会话连接已断开")
            self.buffer.extend(chunk)
            if len(self.buffer) > 1024 * 1024:
                raise RuntimeError("会话返回数据过大")
        raise TimeoutError("会话响应超时")
