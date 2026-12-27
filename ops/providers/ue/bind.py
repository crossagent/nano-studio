"""Bind the operator's exact Validation request through the installed Nano preflight. CPU only."""
import argparse
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str((root / "app" if (root / "app").is_dir() else root) / "mcp"))
from delivery import local
from spatial.repository import GitRepository
from validation.config import ReportValidator
from validation.report import Review


def bind(station, request, out):
    cfg = json.loads(station.read_bytes())
    if "validationGrant" in cfg:
        raise ValueError("station must not contain an old grant")
    cfg["validationGrant"] = dict(request=json.loads(request.read_bytes()))
    config = ReportValidator.model_validate(cfg)
    if config.provider != "ue_validation" or not config.stage or not config.stage.buildManifest:
        raise ValueError("expected an approved native station")
    repos = {k: GitRepository(local(v)) for k, v in config.repositories.items()}
    review = Review(config, repos, None)
    status = review.preflight()
    with out.open("x", encoding="utf8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return dict(status, requestDigest=review.request.digest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("station", "request", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    print(json.dumps(bind(**vars(parser.parse_args())), ensure_ascii=False))
