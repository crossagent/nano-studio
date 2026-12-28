"""CLI composition root: run exactly one configured role."""
import argparse
import json
import os
import re
from pathlib import Path

try:
    import uvicorn
    from pydantic import TypeAdapter
    from mcp.server.transport_security import TransportSecuritySettings
    from transport import StartupError, StudioMCP, authorize
except (ImportError, OSError):
    if __name__ == "__main__":
        raise SystemExit("planner startup failed: stage=dependency_import") from None
    raise


def bootstrap(config, port, *, cloud_host=None, cloud_origin=None):
    if cloud_host is not None and config.role != "planning":
        raise ValueError("cloud mode is planning-only")
    server = StudioMCP("Nano Studio · " + config.role, host="127.0.0.1", port=port,
                       stateless_http=True, json_response=True,
                       transport_security=TransportSecuritySettings(
                           allowed_hosts=[cloud_host or f"127.0.0.1:{port}"], allowed_origins=[cloud_origin] if cloud_origin else []))
    if config.role == "planning":
        from planning.config import Planning
        from planning.service import configure
        if not isinstance(config, Planning):
            raise ValueError("unsupported role")
        configure(server, config, cloud_host)
    elif hasattr(config, "validationGrant"):
        from validation.config import NativeValidator
        from validation.service import configure
        if not isinstance(config, NativeValidator):
            raise ValueError("unsupported role")
        configure(server, config)
    else:
        from working.config import LocalAgent
        from working.service import configure
        if not isinstance(config, LocalAgent):
            raise ValueError("unsupported role")
        configure(server, config)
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


def stdio(path, raw):
    """Local child process only. No planner, HTTP listener or transport credential."""
    try:
        kind = json.loads(raw)["provider"]
        if kind == "local_git":
            from working.config import LocalGit as Model
            from working.service import configure_git as configure
        elif kind in ("validation", "artifact_review", "ue_validation", "json_review"):
            from validation.config import ReportValidator as Model
            from validation.service import configure_report as configure
        else:
            raise ValueError
        config = Model.model_validate_json(raw)
    except (TypeError, KeyError, ValueError):
        raise SystemExit("local provider: invalid config or R2 grant") from None
    class LocalMCP(StudioMCP):
        async def call_tool(self, name, arguments):
            try:
                unchanged = path.read_bytes() == raw
            except OSError:
                unchanged = False
            if not unchanged:
                provider.close()
                raise ValueError("local grant changed or withdrawn, restart with a new grant")
            return await super().call_tool(name, arguments)

    app = LocalMCP("Nano Studio · " + kind)
    try:
        provider = configure(app, config)
    except (OSError, ValueError, KeyError):
        raise SystemExit("local provider: check role, signing environment and separate local roots") from None
    try:
        app.run(transport="stdio")
    finally:
        provider.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--port", type=int, help="loopback port")
    mode.add_argument("--stdio", action="store_true", help="private local execution provider only")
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
    if not args.stdio and (not 1024 <= port <= 65535 or not re.fullmatch(r"[a-zA-Z0-9_=-]{32,}", token)):
        parser.error("require a high port and a private 32+ character STUDIO_MCP_TOKEN")
    if cloud and any(k in os.environ for k in ("STUDIO_SIGNING_KEY", "STUDIO_HARNESS_TOKEN", "STUDIO_VALIDATOR_KEY")):
        parser.error("execution credentials are not allowed in a cloud planner")
    try:
        raw = args.config.read_bytes()
    except FileNotFoundError:
        parser.error("startup failed: stage=config_missing")
    except OSError:
        parser.error("startup failed: stage=config_read")
    if args.stdio:
        return stdio(args.config, raw)
    try:
        # Select only the role's installed code. Its complete strict model still
        # validates the original bytes: these hints never authorize a capability.
        hints = {} if cloud else json.loads(raw)
        if cloud or hints.get("role") == "planning":
            from planning.config import Planning
            model = Planning
        elif "validationGrant" in hints:
            from validation.config import NativeValidator
            model = NativeValidator
        else:
            from working.config import LocalAgent
            model = LocalAgent
        config = TypeAdapter(model).validate_json(raw)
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
        landing = None
        if cloud:
            from planning.workbench import landing_page
            landing = landing_page()
        endpoint = authorize(app.streamable_http_app(), port, token, cloud_host=cloud_host, cloud_origin=cloud_origin,
                             landing=landing,
                             viewer=getattr(app, "studio_view", None), view_token=os.environ.pop("STUDIO_VIEW_TOKEN", None),
                             view_project=os.environ.pop("STUDIO_VIEW_PROJECT", None))
    except ValueError:
        parser.error("startup failed: stage=view_configuration")
    uvicorn.run(endpoint,
                host="0.0.0.0" if cloud else "127.0.0.1", port=port,
                workers=1, proxy_headers=False, access_log=False, ws="none", log_level="warning")


if __name__ == "__main__":
    main()
