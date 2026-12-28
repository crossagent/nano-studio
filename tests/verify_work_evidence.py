"""Recheck a saved offline test bundle in an empty temp Git repository (no fetch from network)."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"mcp"))
from exchange import DeliveryProof, Inspection, WorkRequest


def verify(folder):
    data = json.loads((folder/"evidence.json").read_text(encoding="utf8"))
    work, proof, receipt = (c.model_validate(data[k]) for c,k in
                            [(WorkRequest,"request"),(DeliveryProof,"proof"),(Inspection,"inspection")])
    task = data["record"]["task"]
    validation = WorkRequest.model_validate(data["record"]["validation"])
    keys = [Ed25519PublicKey.from_public_bytes(base64.b64decode(s,validate=True))
            for s in data["record"]["publicKeys"]]
    for fact, request in [(proof, work), (receipt, validation)]:
        for key in keys:
            try:
                fact.verify(key, request)
                break
            except ValueError:
                continue
        else:
            raise ValueError("untrusted evidence")
    assert validation.state == "validating"
    assert task["state"] == "success" and work.task == task["id"] == validation.task
    last = task["submission"]
    assert work.planVersion == validation.planVersion == last["planVersion"]
    assert validation.attempt == last["id"] and last["source"] == proof.source.model_dump()
    assert [proof.output.ref.model_dump()] == last["outputs"]
    observed, = receipt.files
    assert observed.ref == proof.output.ref and observed.sha256 == proof.output.sha256
    content = (folder/"export.txt").read_bytes()
    checksum = hashlib.sha256(content).hexdigest()
    assert checksum == observed.sha256 and len(content) == observed.bytes == proof.output.bytes
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args):
            return subprocess.check_output(["git","-c","protocol.allow=never","-c","protocol.file.allow=always",
                                            "-C",tmp,*args],stderr=subprocess.PIPE)
        git("init","-q")
        git("fetch","--no-tags",str((folder/"deliveries.bundle").resolve()),
            "refs/heads/main:refs/remotes/fixture/main")
        for ref in (proof.source,proof.output.ref):
            git("merge-base","--is-ancestor",ref.version,"refs/remotes/fixture/main")
            blob = git("show",ref.version+":"+ref.file)
            if ref == proof.source:
                assert blob == content  # These text fixtures export their exact saved source.
            else:
                assert blob == content or blob.decode("ascii").splitlines() == [
                    "version https://git-lfs.github.com/spec/v1","oid sha256:"+checksum,"size "+str(len(content))]
    print(folder.name, proof.output.ref.version, checksum, "verified")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O so evidence assertions execute.")
    verify(Path(sys.argv[1])/"local")
