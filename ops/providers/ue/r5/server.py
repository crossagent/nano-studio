"""Operator-launched local stdio MCP sidecar, pinned to a single prepared delivery."""
import argparse,asyncio,contextlib,sys
from typing import Any
from mcp.server.fastmcp import FastMCP
from ue_workspace import Provider,Refused

def serve(manifest):
    provider=Provider(manifest)
    app=FastMCP('UE Validation Workspace')
    def result(f,*args):
        try:return f(*args)
        except (Refused,OSError,ValueError,RuntimeError,KeyError,TimeoutError) as e:
            return {'state':'refused' if isinstance(e,Refused) else 'error','reason':str(e)[:350],'productVerdict':None}
        except Exception as e:
            return {'state':'error','reason':type(e).__name__,'productVerdict':None}
    @app.tool()
    async def workspace_init(freeze:str)->dict[str,Any]:
        """Claim the configured local slot for the exact operator-frozen delivery. Refusal is not a gameplay verdict."""
        return await asyncio.to_thread(result,provider.init,freeze)
    @app.tool()
    async def workspace_start(instance:str,access:str)->dict[str,Any]:
        """Start only the operator-selected original UE entry and its scoped recorder once."""
        return await asyncio.to_thread(result,provider.start,instance,access)
    @app.tool()
    async def workspace_observe(instance:str,access:str)->dict[str,Any]:
        """Get actual ownership/progress/available evidence. Never grade the game."""
        return await asyncio.to_thread(result,provider.observe,instance,access)
    @app.tool()
    async def workspace_release(instance:str,access:str)->dict[str,Any]:
        """Close owned jobs and leases only; report preserved artifacts, completion, silence or errors honestly."""
        return await asyncio.to_thread(result,provider.release,instance,access)
    try:app.run(transport='stdio')
    finally:provider.shutdown()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',required=True);a=p.parse_args();serve(a.profile)
