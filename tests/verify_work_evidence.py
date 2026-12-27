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
    keys = {n:Ed25519PublicKey.from_public_bytes(base64.b64decode(s,validate=True))
            for n,s in data["record"]["publicKeys"].items()}
    proof.verify(keys[proof.provider],work)
    receipt.verify(keys[receipt.provider],validation)
    assert proof.provider != receipt.provider and validation.mode == "validation"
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
            "refs/heads/studio-deliveries:refs/heads/studio-deliveries")
        for ref in (proof.source,proof.output.ref):
            git("merge-base","--is-ancestor",ref.version,"refs/heads/studio-deliveries")
            blob = git("show",ref.version+":"+ref.file)
            if ref == proof.source:
                assert blob == content  # These text fixtures export their exact saved source.
            else:
                assert blob == content or blob.decode("ascii").splitlines() == [
                    "version https://git-lfs.github.com/spec/v1","oid sha256:"+checksum,"size "+str(len(content))]
    print(folder.name, proof.provider, "->",receipt.provider, proof.output.ref.version, checksum, "verified")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O so evidence assertions execute.")
    verify(Path(sys.argv[1])/"local")
