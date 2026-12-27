import base64
import os
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from transport import StartupError


def validate_cloud_dsn(dsn):
    from psycopg.conninfo import conninfo_to_dict
    # Do not accept a DSN that may silently downgrade to plaintext.
    try:
        options = conninfo_to_dict(dsn)
    except Exception:
        raise StartupError("stage=dsn_parse") from None
    if options.get("sslmode") != "verify-full":
        raise StartupError("stage=dsn_policy expected sslmode=verify-full")
    return options


def unreadable_ca(options):
    # Diagnose only after a connection failure: keep libpq's normal defaults and
    # "system" trust-store semantics. Never report the operator's supplied path.
    name = options.get("sslrootcert")
    if not name or name == "system":
        return False
    try:
        return not Path(name).is_file() or not os.access(name, os.R_OK)
    except (OSError, ValueError):
        return True


def configure(server, config, cloud_host):
    from planning.store import Store, StoreStartupError, UnsupportedProjectMetadata
    from psycopg import Error
    server._database_error = Error
    from planning.tools import register
    def trust_roots(specs):
        return {signer: (Ed25519PublicKey.from_public_bytes(
            base64.b64decode(spec.publicKey, validate=True)), spec.modes)
            for signer, spec in specs.items()}
    try:
        trust = trust_roots(config.providers)
    except ValueError:
        raise StartupError("stage=config_trust") from None
    dsn = os.environ.pop("STUDIO_POSTGRES_DSN", "")
    if not dsn:
        raise StartupError("stage=dsn_missing")
    options = validate_cloud_dsn(dsn) if cloud_host is not None else {}
    try:
        store = Store(dsn)
    except StoreStartupError as err:
        if err.phase == "db_connect" and unreadable_ca(options):
            raise StartupError("stage=ca_file_unreadable") from None
        hint = f" hint={err.hint}" if err.hint else ""
        raise StartupError(f"stage={err.phase} sqlstate={err.sqlstate}{hint}") from None
    except UnsupportedProjectMetadata:
        raise StartupError("stage=db_schema category=unsupported_metadata") from None
    except Exception:
        raise StartupError("stage=db_init") from None
    server.studio_view = register(server, store, config.repositories, trust, config.profiles)
