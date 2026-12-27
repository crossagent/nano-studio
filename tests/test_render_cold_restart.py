"""Opt-in real planner processes behind a local TLS ingress; fresh disposable PostgreSQL only."""
import contextlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from psycopg.conninfo import make_conninfo
from test_render_ingress import HOST, ORIGIN, relay

ROOT = Path(__file__).resolve().parents[1]

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]


@unittest.skipUnless(os.getenv("STUDIO_TEST_RENDER_RESTART") == "1",
                     "opt in to disposable PG/TLS and two fresh planner processes")
class RenderColdRestart(unittest.TestCase):
    def test_saved_project_survives_new_process(self):
        for cmd in ("initdb", "pg_ctl", "openssl"):
            self.assertTrue(shutil.which(cmd), "requires "+cmd)
        with tempfile.TemporaryDirectory(prefix="nano-render-") as td, contextlib.ExitStack() as stack:
            root = Path(td)
            cert, key = root/"test.crt", root/"test.key"
            def run(*cmd):
                subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=90)
            run("openssl","req","-newkey","rsa:2048","-x509","-nodes","-days","1",
                "-subj","/CN="+HOST,"-addext","subjectAltName=DNS:"+HOST+",IP:127.0.0.1",
                "-keyout",key,"-out",cert)
            key.chmod(0o600)
            data, pwfile = root/"pg",root/"pw"
            pw = secrets.token_urlsafe(32); pwfile.write_text(pw);pwfile.chmod(0o600)
            run("initdb","-D",data,"--no-locale","-E","UTF8","-U","fixture","-A","scram-sha-256",
                "--pwfile="+str(pwfile))
            pwfile.unlink()
            pgport = port()
            (data/"postgresql.auto.conf").write_text(
                f"listen_addresses='127.0.0.1'\nunix_socket_directories=''\nport={pgport}\n"
                f"ssl=on\nssl_cert_file='{cert}'\nssl_key_file='{key}'\n")
            run("pg_ctl","-w","-D",data,"-l",root/"pg.log","start")
            stack.callback(run,"pg_ctl","-w","-D",data,"-m","fast","stop")
            dsn = make_conninfo(host="127.0.0.1",port=pgport,dbname="postgres",user="fixture",
                                password=pw,sslmode="verify-full",sslrootcert=str(cert),channel_binding="require")
            cfg=root/"plan.json"
            cfg.write_text(json.dumps(dict(role="planning",databaseBackend="postgres",
                                           repositories=["fixture"],providers={})))
            token=secrets.token_urlsafe(36); appport=port()
            # Do not inherit any real Studio DSN, tokens, destinations or signing keys.
            env={k:os.environ[k] for k in ("PATH","HOME","LANG","SYSTEMROOT") if k in os.environ}
            env.update(STUDIO_MCP_TOKEN=token,STUDIO_POSTGRES_DSN=dsn,STUDIO_CLOUD_HOST=HOST,
                       STUDIO_RENDER_ORIGIN=ORIGIN,PORT=str(appport))

            # Wrong credentials against this real, isolated SCRAM+TLS endpoint must
            # report the connection stage without leaking any libpq message or input.
            bad_pw=secrets.token_hex(20)
            rejected=subprocess.run([sys.executable,"-B",ROOT/"mcp/server.py","--render","--config",cfg],
                env={**env,"STUDIO_POSTGRES_DSN":make_conninfo(dsn,password=bad_pw)},
                capture_output=True,text=True,timeout=30)
            self.assertEqual(rejected.returncode,2)
            self.assertRegex(rejected.stderr,r"stage=db_connect sqlstate=(?:unreported hint=auth|28P01)\s*$")
            for private in (bad_pw,pw,dsn,token,str(root)):
                self.assertNotIn(private,rejected.stdout+rejected.stderr)

            # Both of these use the genuine local TLS server, without external DNS.
            alien=root/"untrusted.crt"
            run("openssl","req","-newkey","rsa:2048","-x509","-nodes","-days","1",
                "-subj","/CN=Other fixture CA","-keyout",root/"other.key","-out",alien)
            for hint,options in [
                ("tls_trust",{"sslrootcert":str(alien)}),
                ("tls_hostname",{"hostaddr":"127.0.0.1","host":"wrong.example.invalid"}),
            ]:
                result=subprocess.run([sys.executable,"-B",ROOT/"mcp/server.py","--render","--config",cfg],
                    env={**env,"STUDIO_POSTGRES_DSN":make_conninfo(dsn,**options)},
                    capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,2)
                self.assertIn("stage=db_connect sqlstate=unreported hint="+hint,result.stderr)
                for private in (pw,dsn,token,str(root),"wrong.example.invalid"):
                    self.assertNotIn(private,result.stdout+result.stderr)

            # A successful TLS login with no DDL permission gets a different stage.
            readonly=make_conninfo(dsn,options="-c default_transaction_read_only=on")
            denied=subprocess.run([sys.executable,"-B",ROOT/"mcp/server.py","--render","--config",cfg],
                env={**env,"STUDIO_POSTGRES_DSN":readonly},capture_output=True,text=True,timeout=30)
            self.assertEqual(denied.returncode,2)
            self.assertIn("stage=db_schema sqlstate=25006",denied.stderr)
            for private in (pw,dsn,token,str(root)):
                self.assertNotIn(private,denied.stdout+denied.stderr)

            @contextlib.contextmanager
            def planner():
                p=subprocess.Popen([sys.executable,"-B",ROOT/"mcp/server.py","--render","--config",cfg],
                                   env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    for _ in range(150):
                        if p.poll() is not None:self.fail("planner exited before listen")
                        try:
                            with socket.create_connection(("127.0.0.1",appport),.1):break
                        except OSError:time.sleep(.1)
                    else:self.fail("planner startup deadline")
                    yield p.pid
                finally:
                    if p.poll() is None:p.terminate()
                    p.wait(timeout=20)

            # Test stand-in for platform TLS termination. Forward exact headers to real /mcp.
            class Proxy(BaseHTTPRequestHandler):
                def log_message(self,*args):pass
                def do_POST(self):
                    body=self.rfile.read(int(self.headers["Content-Length"]))
                    c=http.client.HTTPConnection("127.0.0.1",appport,timeout=10)
                    try:
                        c.request("POST",self.path,body,dict(self.headers))
                        resp=c.getresponse(); reply=resp.read()
                        self.send_response(resp.status);self.send_header("Content-Length",str(len(reply)))
                        self.end_headers();self.wfile.write(reply)
                    finally:c.close()
            edge=ThreadingHTTPServer(("127.0.0.1",0),Proxy)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key)
            edge.socket=tls.wrap_socket(edge.socket,server_side=True)
            thread=threading.Thread(target=edge.serve_forever,daemon=True); thread.start()
            stack.callback(edge.server_close);stack.callback(thread.join,5);stack.callback(edge.shutdown)
            ordinary_connect=socket.create_connection
            def loopback_route(addr,*args,**kwargs):
                if addr==(HOST,443):addr=("127.0.0.1",edge.server_port)
                return ordinary_connect(addr,*args,**kwargs)
            stack.enter_context(patch.object(socket,"create_connection",loopback_route))
            stack.enter_context(patch.dict(os.environ,{"SSL_CERT_FILE":str(cert)}))
            # Windows DPAPI itself is not emulated/claimed; only replace the secret reader.
            stack.enter_context(patch.object(relay,"secret",return_value=token))

            def rpc(method,params):
                code,out=relay.post("planning",dict(jsonrpc="2.0",id=1,method=method,params=params),
                                    render_host=HOST)
                self.assertEqual(code,200)
                return out["result"]
            def call(name,**args):
                result=rpc("tools/call",dict(name=name,arguments=args))
                self.assertFalse(result["isError"],name)
                return result.get("structuredContent") or json.loads(result["content"][0]["text"])
            init=dict(protocolVersion="2025-03-26",capabilities={},clientInfo={"name":"fixture","version":"1"})
            with planner() as before_pid:
                self.assertTrue(rpc("initialize",init)["serverInfo"]["name"].endswith("planning"))
                self.assertTrue(rpc("tools/list",{})["tools"])
                def status(host,origin,credential):
                    c=http.client.HTTPSConnection(HOST,443,context=ssl.create_default_context(),timeout=10)
                    try:
                        headers={"Host":host,"Content-Type":"application/json",
                                 "Accept":"application/json, text/event-stream"}
                        if origin is not None:headers["Origin"]=origin
                        if credential is not None:headers["Authorization"]="Bearer "+credential
                        c.request("POST","/mcp",json.dumps(dict(jsonrpc="2.0",id=2,method="tools/list")),headers)
                        response=c.getresponse();response.read();return response.status
                    finally:c.close()
                self.assertEqual(status(HOST,ORIGIN,token),200)
                self.assertEqual(status("other.onrender.com",ORIGIN,token),403)
                self.assertEqual(status(HOST,"https://other.onrender.com",token),403)
                self.assertEqual(status(HOST,ORIGIN,"incorrect-fixture"),401)
                self.assertEqual(status(HOST,None,None),401)
                src={"repository":"fixture","file":"Source/demo.txt"}
                out={"repository":"fixture","file":"Exports/demo.txt"}
                req={"ability":"writing","abilityLevel":1}
                cp=dict(id="fixture",goal="Synthetic",executionRequirement=dict(req,criteria=["Use plain text"]),
                        validationRequirement=dict(req,criteria=["Readable"]),outputs=[dict(slot="text",purpose="Copy")],human=False)
                call("project_start",project="demo",goal="Synthetic only",repositories=["fixture"])
                call("activity_create",project="demo",activity="qa",purpose="Restart fixture")
                call("plan_start",project="demo",planId="main",activity="qa",plan={"checkpoints":[cp]})
                saved=call("project_get",project="demo")
            with planner() as after_pid:
                self.assertNotEqual(before_pid,after_pid)
                self.assertTrue(rpc("initialize",init)["serverInfo"]["name"].endswith("planning"))
                self.assertEqual(call("project_get",project="demo"),saved)
                self.assertEqual(call("studio_workbench_open",project="demo")["activities"],saved["activities"])
