"""Test-only independent text worker: no model, no Muse, no network beyond loopback."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import hmac
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Actor, Decision, ExportProof, HandoffContext, Inspection, SessionRef, WorkRequest, sign_attestation
from spatial.actions import Inspect, WriteText
from spatial.provider import Provider
from spatial.repository import GitRepository


class UnreadableThread(ValueError):
    pass


class Jobs:
    def __init__(self, root, mode):
        self.root = root
        self.mode = mode
        self.provider = "fixture-worker" if mode == "work" else "validator"
        self.agent = "work-agent" if mode == "work" else "review-agent"
        self.actor_key = Ed25519PrivateKey.from_private_bytes((root/"actor.key").read_bytes())
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.db = sqlite3.connect(root/"jobs.db", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, digest TEXT, handoff TEXT, state TEXT, proofs TEXT)")
        self.db.execute("UPDATE jobs SET state='failed' WHERE state IN ('queued','running')")
        self.db.commit()
        self.signing_key = Ed25519PrivateKey.from_private_bytes((root/"worker.key").read_bytes())
        self.editor = Provider(self.provider, root/"private-workspace", {"assets": GitRepository(root/"repo")},
                               None, self.signing_key, {"writing":2}, read_only=mode=="validation")

    def resolve(self, handoff):
        # Explicitly seeded fixture-only native thread library. Resolve by exact
        # Harness/scope/session, never by a raw session ID or user-supplied summary.
        try:
            library = json.loads((self.root/"threads.json").read_text(encoding="utf-8"))
            if not isinstance(library, list):
                raise ValueError("expected a thread library")
            for entry in library:
                if not isinstance(entry, dict) or set(entry) != {"context", "content"}:
                    raise ValueError("malformed thread")
                SessionRef.model_validate(entry["context"])
                if not isinstance(entry["content"], str) or not entry["content"].strip():
                    raise ValueError("unreadable thread")
        except (OSError, ValueError) as exc:
            raise UnreadableThread("native thread library unavailable or invalid") from exc
        texts = []
        for thread in handoff.threads:
            found = [entry["content"] for entry in library if entry["context"] == thread.model_dump()]
            if len(found) != 1 or not isinstance(found[0], str) or not found[0]:
                raise UnreadableThread("required thread missing or inaccessible")
            texts.append(found[0])
        return texts

    def run(self, job, req, handoff, texts):
        with self.lock:
            if self.db.execute("SELECT state FROM jobs WHERE id=?", (job,)).fetchone()[0] != "queued":
                return
            state, proofs = "failed", []
            lease = None
            try:
                lease = self.editor.open(req)
                if self.mode == "validation":
                    inspected = self.editor.call(lease["instance"], Inspect(kind="inspect"), lease["revision"])
                    receipt = Inspection.model_validate(inspected["receipt"])
                    # Deterministic fixture judgment over measured bytes, not a real model.
                    decisions = [Decision(criterion=c, passed=all(f.bytes > 0 for f in receipt.files),
                                          reason="Measured nonempty frozen text in independent replica")
                                 for c in req.criteria]
                    proofs = dict(receipt=receipt.model_dump(), attestation=sign_attestation(
                        self.actor_key, self.agent, req, self.actor(job), handoff=handoff,
                        receipt=receipt, decisions=decisions))
                    state = "succeeded"
                    return
                if req.goal == "fixture:fail":
                    raise ValueError("requested test failure")
                if req.goal == "fixture:exit-zero":
                    subprocess.run([sys._base_executable, "-I", "-B", "-c", "pass"], check=True, timeout=10,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    state = "succeeded"  # Broken integration: command exit is NOT delivery.
                    return
                # Test-only interpretation of a resolved native instruction. Do
                # not copy discussion or scheduling text into the work product.
                if "Keep it short." not in texts:
                    raise ValueError("fixture requires the resolved brevity instruction")
                text = "Field note.\n"
                lease = self.editor.call(lease["instance"], WriteText(kind="write_text", text=text), lease["revision"])
                lease = self.editor.save(lease["instance"], lease["revision"])
                for dest in req.outputs if req.file else req.outputs[1:]:
                    base = next((r for r in req.file if r.key() == dest.key()), None)
                    lease = self.editor.export(lease["instance"], lease["revision"], dest, base)
                    proofs.append(lease["proof"])
                state = "succeeded"
            except Exception:
                proofs = []
            finally:
                if lease:
                    self.editor.release(lease["instance"], lease["revision"], discard=True, retire=True)
                self.db.execute("UPDATE jobs SET state=?, proofs=? WHERE id=?", (state,json.dumps(proofs),job))
                self.db.commit()

    def hold(self, job, req):
        with self.lock:
            if self.db.execute("SELECT state FROM jobs WHERE id=?", (job,)).fetchone()[0] != "queued":
                return
            lease = self.editor.open(req)
            self.cancel.clear()
            self.db.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))
            self.db.commit()
        cancelled = self.cancel.wait(timeout=30)
        with self.lock:
            self.editor.release(lease["instance"], lease["revision"], discard=True, retire=True)
            self.db.execute("UPDATE jobs SET state=? WHERE id=?", ("cancelled" if cancelled else "failed",job))
            self.db.commit()

    def actor(self, job):
        return Actor(selection="external", context=SessionRef(
            harness="fixture-antigravity" if self.mode == "validation" else "fixture-worker-harness",
            scope=self.agent, session=job))

    def invoke(self, data):
        op,job,rd = (data[k] for k in ("op","job","requestDigest"))
        assert data["protocol"] == 2
        assert set(data) == ({"protocol","op","job","requestDigest"} | ({"request","handoff"} if op=="start" else set()))
        with self.lock:
            handoff = HandoffContext.model_validate(data["handoff"]) if op == "start" else None
            handoff_json = handoff.model_dump_json() if handoff is not None else None
            row = self.db.execute("SELECT digest,handoff,state,proofs FROM jobs WHERE id=?", (job,)).fetchone()
            if row and (row[0] != rd or (op == "start" and row[1] != handoff_json)):
                raise ValueError("changed retry")
            if op == "start" and not row:
                req = WorkRequest.model_validate(data["request"])
                if req.mode != self.mode:
                    raise ValueError("wrong purpose")
                if self.db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running')").fetchone():
                    raise ValueError("busy")
                texts = self.resolve(handoff)
                self.db.execute("INSERT INTO jobs VALUES(?,?,?,'queued','[]')",(job,rd,handoff_json))
                self.db.commit()
                row = (rd,handoff_json,"queued","[]")
                if req.goal == "fixture:hold":
                    threading.Thread(target=self.hold,args=(job,req),daemon=True).start()
                else:
                    threading.Thread(target=self.run,args=(job,req,handoff,texts),daemon=True).start()
            if not row:
                raise ValueError("unknown")
            status,proofs = row[2],json.loads(row[3])
            if op == "cancel" and status == "queued":
                status = "cancelled"
                self.db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job,))
                self.db.commit()
            elif op == "cancel" and status == "running":
                self.cancel.set()
            result = dict(job=job,requestDigest=rd,status=status,proofs=proofs if isinstance(proofs, list) else [])
            if self.mode == "validation" and status == "succeeded":
                return dict(result, **proofs)
            if status == "succeeded" and proofs:
                req = WorkRequest.model_validate(proofs[0]["request"])
                result["attestation"] = sign_attestation(
                    self.actor_key, self.agent, req, self.actor(job), handoff=HandoffContext.model_validate_json(row[1]),
                    proofs=[ExportProof.model_validate(p) for p in proofs])
            return result


def main():
    root = Path(sys.argv[1])
    jobs = Jobs(root, sys.argv[3] if len(sys.argv)>3 else "work")
    token = os.environ.pop("FIXTURE_BRIDGE_TOKEN")
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/studio-harness/v2" or not hmac.compare_digest(
                    self.headers.get("Authorization",""), "Bearer "+token):
                self.send_error(403)
                return
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 4_194_304:
                self.send_error(400)
                return
            try:
                data = json.loads(self.rfile.read(size))
                result = jobs.invoke(data)
                if jobs.mode == "work" and data["op"] == "start" and data["request"]["goal"] == "Write a field note":
                    # Test-only packet-loss injection and dispatch counter, after durable acceptance.
                    count_file = root/"test-start-count"
                    count = int(count_file.read_text()) + 1 if count_file.exists() else 1
                    count_file.write_text(str(count))
                    if count == 1:
                        self.close_connection = True
                        return
            except UnreadableThread:
                self.send_error(422)
                return
            except (AssertionError, KeyError, ValueError):
                self.send_error(409)
                return
            raw = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    with closing(HTTPServer(("127.0.0.1", int(sys.argv[2])), Handler)) as server:
        (root/"port").write_text(str(server.server_port), encoding="ascii")
        server.serve_forever()


if __name__ == "__main__":
    main()
