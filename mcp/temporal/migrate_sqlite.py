"""The retired single-plan importer cannot target an Activity-based schema."""
from .store import UnsupportedProjectMetadata


def migrate(source, dsn, *, apply=False):
    raise UnsupportedProjectMetadata(
        "SQLite single-plan import disabled. Preserve the source and decide offline cutover first.")


if __name__ == "__main__":
    raise SystemExit("Single-plan migration is disabled. See docs/activity-cutover.md.")
