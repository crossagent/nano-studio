"""Optional offline verifier evidence. Never serialize environments, lease tokens or signing keys."""
import json
import os
from pathlib import Path
import subprocess


def keep(mode, repo, content, request, proof, receipt, record):
    if path := os.environ.get("STUDIO_TEST_EVIDENCE"):
        root = Path(path)/mode
        root.mkdir(parents=True, exist_ok=False)
        (root/"export.txt").write_bytes(content)
        (root/"evidence.json").write_text(json.dumps(dict(mode=mode,request=request,proof=proof,
            inspection=receipt,record=record),indent=2),encoding="utf8")
        subprocess.run(["git","-C",str(repo),"bundle","create",str((root/"deliveries.bundle").resolve()),
                        "refs/heads/studio-deliveries"],check=True,capture_output=True,timeout=60)
