"""Start one loopback MCP process, or an explicitly configured HTTPS-ingress planner."""
import argparse
import asyncio
import base64
import hmac
import inspect
import os
import re
from functools import wraps
from pathlib import Path
from typing import Annotated, Literal

try:
    import uvicorn
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    from jsonschema import Draft202012Validator
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from pydantic import Field, StringConstraints, TypeAdapter, model_validator
    from starlette.responses import Response

    from exchange import Contract, HarnessConfig, HandoffContext, Id, Level, NativeId, SessionRef, WorkRequest
except (ImportError, OSError):
    if __name__ == "__main__":
        raise SystemExit("planner startup failed: stage=dependency_import") from None
    raise


class StartupError(ValueError):
    """Only fixed categories and explicitly allowed SQLSTATE may cross the CLI boundary."""


class Trust(Contract):
    publicKey: str
    modes: list[Literal["work", "validation"]] = Field(min_length=1)


class AttestorTrust(Trust):
    harness: Id
    scope: NativeId


class Profile(Contract):
    label: Annotated[str, StringConstraints(pattern=r"^[\w .()-]{1,80}$")]
    harness: Id
    scope: NativeId
    entry: Literal["native_send", "native_call", "current_session"]
    capabilities: dict[Literal["work", "validation"], dict[Id, Level]] = Field(min_length=1, max_length=2)
    workspaces: list[Id] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def distinct(self):
        if any(not abilities for abilities in self.capabilities.values()):
            raise ValueError("declare only roles with an installed delivery MCP")
        if len(set(self.workspaces)) != len(self.workspaces):
            raise ValueError("duplicate workspace environment")
        return self


class Planning(Contract):
    role: Literal["planning"]
    databaseBackend: Literal["postgres"]
    repositories: list[Id]
    providers: dict[Id, Trust]
    profiles: dict[Id, Profile] = Field(default_factory=dict, max_length=128)
    attestors: dict[Id, AttestorTrust] = Field(default_factory=dict)


class WorkingAgent(Contract):
    role: Literal["working_agent"]
    agent: Id
    environment: Id | None = None
    repositories: dict[Id, str]


class ValidationGrant(Contract):
    signer: Id
    session: SessionRef
    request: WorkRequest
    handoff: HandoffContext


class NativeValidator(WorkingAgent):
    validationGrant: ValidationGrant
    level: Level


class LocalAgent(WorkingAgent):
    root: str
    readOnly: bool
    abilities: dict[Id, Level]
    blender: str | None = None
    cutlass: str | None = None


class HarnessAgent(WorkingAgent):
    harness: HarnessConfig


class StudioMCP(FastMCP):
    _database_error = ()

    def tool(self, *args, **kwargs):
        register = super().tool(*args, **kwargs)

        def decorate(fn):
            if inspect.iscoroutinefunction(fn):
                return register(fn)

            @wraps(fn)
            async def offload(*args, **kwargs):
                try:
                    return await asyncio.to_thread(fn, *args, **kwargs)
                except self._database_error:
                    raise ValueError("planning database operation failed") from None
            register(offload)
            return fn
        return decorate

    async def list_tools(self):
        exposed = await super().list_tools()
        for tool in exposed:
            tool.inputSchema["additionalProperties"] = False
        return exposed

    async def call_tool(self, name, arguments):
        tool = next((t for t in await self.list_tools() if t.name == name), None)
        if not tool or not Draft202012Validator(tool.inputSchema).is_valid(arguments):
            raise ValueError("unknown tool or invalid arguments")
        return await super().call_tool(name, arguments)


def authorize(app, port, token, *, cloud_host=None, cloud_origin=None,
              viewer=None, view_token=None, view_project=None):
    if cloud_origin is not None and (not cloud_host or cloud_origin != "https://" + cloud_host):
        raise ValueError("origin must match the configured cloud service")
    allowed_origin = [cloud_origin.encode("ascii")] if cloud_origin else []
    credential = b"Bearer " + token.encode("ascii")
    host = (cloud_host or f"127.0.0.1:{port}").encode("ascii")

    if view_token or view_project:
        if (not viewer or not view_token or not re.fullmatch(r"[a-zA-Z0-9_=-]{32,}", view_token)
                or token == view_token or not view_project):
            raise ValueError("require a separate view credential and one project")
        TypeAdapter(Id).validate_python(view_project)
        browser_auth = b"Basic " + base64.b64encode(("studio:" + view_token).encode("ascii"))

    async def restricted(scope, receive, send):
        if scope["type"] == "http":
            headers = scope["headers"]
            auth = [v for k, v in headers if k.lower() == b"authorization"]
            hosts = [v for k, v in headers if k.lower() == b"host"]
            origins = [v for k, v in headers if k.lower() == b"origin"]
            if ((cloud_host is None and scope["client"][0] != "127.0.0.1") or hosts != [host]
                    or (origins and origins != allowed_origin)):
                return await Response(status_code=403)(scope, receive, send)
            if view_token and scope["path"] == "/workbench":
                if scope["method"] != "GET" or scope.get("query_string"):
                    return await Response(status_code=404)(scope, receive, send)
                if len(auth) != 1 or not hmac.compare_digest(auth[0], browser_auth):
                    return await Response(status_code=401, headers={
                        "WWW-Authenticate": 'Basic realm="Studio viewer"', "Cache-Control":"no-store"})(scope, receive, send)
                try:
                    result = await asyncio.to_thread(viewer, view_project)
                except Exception:
                    result = Response(status_code=404, headers={"Cache-Control":"no-store"})
                return await result(scope, receive, send)
            if len(auth) != 1 or not hmac.compare_digest(auth[0], credential):
                return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            if cloud_host is not None and scope["path"] != "/mcp":
                return await Response(status_code=404)(scope, receive, send)
        await app(scope, receive, send)
    return restricted


def local(value):
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(("//", chr(92)*2)):
        raise ValueError("expected a local absolute operator path")
    return path.resolve()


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


def bootstrap(config, port, *, cloud_host=None, cloud_origin=None):
    if cloud_host is not None and not isinstance(config, Planning):
        raise ValueError("cloud mode is planning-only")
    server = StudioMCP("Nano Studio · " + config.role, host="127.0.0.1", port=port,
                       stateless_http=True, json_response=True,
                       transport_security=TransportSecuritySettings(
                           allowed_hosts=[cloud_host or f"127.0.0.1:{port}"], allowed_origins=[cloud_origin] if cloud_origin else []))
    if isinstance(config, Planning):
        from temporal.store import Store, StoreStartupError, UnsupportedProjectMetadata
        from psycopg import Error
        server._database_error = Error
        from temporal.tools import register
        def trust_roots(specs):
            return {signer: (Ed25519PublicKey.from_public_bytes(
                base64.b64decode(spec.publicKey, validate=True)), spec.modes)
                for signer, spec in specs.items()}
        try:
            trust = trust_roots(config.providers)
            attestors = {signer: (Ed25519PublicKey.from_public_bytes(
                base64.b64decode(spec.publicKey, validate=True)),
                spec.modes, spec.harness, spec.scope) for signer, spec in config.attestors.items()}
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
        server.studio_view = register(server, store, config.repositories, trust, attestors, config.profiles)
    elif isinstance(config, NativeValidator):
        from spatial.repository import GitRepository
        from spatial.validator import register
        keys = [Ed25519PrivateKey.from_private_bytes(base64.b64decode(os.environ.pop(name), validate=True))
                for name in ("STUDIO_SIGNING_KEY", "STUDIO_VALIDATOR_KEY")]
        repos = {name: GitRepository(local(path)) for name, path in config.repositories.items()}
        register(server, config, repos, *keys)
    elif isinstance(config, LocalAgent):
        from spatial.provider import Provider
        from spatial.repository import GitRepository
        from spatial.tools import register, register_toolbox
        key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(
            os.environ.pop("STUDIO_SIGNING_KEY"), validate=True))
        root = local(config.root)
        repos = {name: local(path) for name, path in config.repositories.items()}
        if any(root == repo or root in repo.parents or repo in root.parents for repo in repos.values()):
            raise ValueError("workspace and repository roots must be disjoint")
        agent = Provider(config.agent, root, {name: GitRepository(path) for name, path in repos.items()},
                         local(config.blender) if config.blender else None, key, config.abilities,
                         config.readOnly, environment=config.environment,
                         cutlass=local(config.cutlass) if config.cutlass else None)
        register(server, agent)
        register_toolbox(server, agent)
    else:
        from spatial.harness import Harness
        from spatial.tools import register
        harness = Harness(config.agent, config.harness, config.repositories,
                          os.environ.pop("STUDIO_HARNESS_TOKEN", ""), environment=config.environment)
        register(server, harness)
    return server


def ingress(render, host, origin):
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    pattern = (label + r"\.onrender\.com" if render else
               label + r"(?:\." + label + r")*\.(?:run\.app|cloud\.run)")
    if not re.fullmatch(pattern, host) or len(host) > 253:
        raise ValueError("set the exact HTTPS service hostname in STUDIO_CLOUD_HOST")
    if origin is not None and (not render or origin != "https://" + host):
        raise ValueError("STUDIO_RENDER_ORIGIN must be absent or the exact service HTTPS origin")
    return host, origin


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--port", type=int, help="loopback port")
    mode.add_argument("--cloud-run", action="store_true", help="HTTPS ingress supplied by Cloud Run; planning only")
    mode.add_argument("--render", action="store_true", help="Render HTTPS ingress; planning only")
    args = parser.parse_args()
    cloud = args.cloud_run or args.render
    cloud_origin = None
    token = os.environ.pop("STUDIO_MCP_TOKEN", "")
    cloud_host = None
    port = args.port
    if cloud:
        try:
            cloud_host, cloud_origin = ingress(args.render, os.getenv("STUDIO_CLOUD_HOST", ""),
                                                os.getenv("STUDIO_RENDER_ORIGIN"))
        except ValueError as exc:
            parser.error(str(exc))
        try:
            port = int(os.getenv("PORT", ""))
        except ValueError:
            parser.error("cloud mode requires PORT")
    if not 1024 <= port <= 65535 or not re.fullmatch(r"[a-zA-Z0-9_=-]{32,}", token):
        parser.error("require a high port and a private 32+ character STUDIO_MCP_TOKEN")
    if cloud and any(k in os.environ for k in ("STUDIO_SIGNING_KEY", "STUDIO_HARNESS_TOKEN", "STUDIO_VALIDATOR_KEY")):
        parser.error("execution credentials are not allowed in a cloud planner")
    try:
        raw = args.config.read_bytes()
    except FileNotFoundError:
        parser.error("startup failed: stage=config_missing")
    except OSError:
        parser.error("startup failed: stage=config_read")
    try:
        adapter = TypeAdapter(Planning) if cloud else TypeAdapter(Planning | NativeValidator | LocalAgent | HarnessAgent)
        config = adapter.validate_json(raw)
    except Exception:
        parser.error("startup failed: stage=config_parse")
    try:
        app = bootstrap(config, port, cloud_host=cloud_host, cloud_origin=cloud_origin)
    except StartupError as err:
        parser.error("startup failed: " + str(err))
    except ImportError:
        parser.error("startup failed: stage=dependency_import")
    except Exception:
        parser.error("startup failed: stage=runtime_bootstrap")
    try:
        endpoint = authorize(app.streamable_http_app(), port, token, cloud_host=cloud_host, cloud_origin=cloud_origin,
                             viewer=getattr(app, "studio_view", None), view_token=os.environ.pop("STUDIO_VIEW_TOKEN", None),
                             view_project=os.environ.pop("STUDIO_VIEW_PROJECT", None))
    except ValueError:
        parser.error("startup failed: stage=view_configuration")
    uvicorn.run(endpoint,
                host="0.0.0.0" if cloud else "127.0.0.1", port=port,
                workers=1, proxy_headers=False, access_log=False, ws="none", log_level="warning")


if __name__ == "__main__":
    main()
