"""No Blender/ComfyUI/status query/submission. Verify clean MCP SDK surface and no website."""
import asyncio,json,os,sys
from pathlib import Path
import httpx
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
HERE=Path(__file__).resolve().parent
async def main():
    import nano_v2 as n
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=n.mcp.streamable_http_app()),base_url='http://127.0.0.1:'+str(n.PORT)) as hc:
        assert (await hc.get('/')).status_code==404
        assert (await hc.get('/health')).json()['status']=='ok'
    async with stdio_client(StdioServerParameters(command=sys.executable,args=[str(HERE/'nano_v2.py'),'--stdio'],env=dict(os.environ))) as (r,w):
        async with ClientSession(r,w) as c:
            await c.initialize()
            ls=await c.list_tools()
            assert {x.name for x in ls.tools}=={'nano_open','nano_artifact_edit','nano_artifact_manage','nano_save_settings','nano_integrations'}
            res=await c.list_resources()
            assert len(res.resources)==1 and res.resources[0].mimeType=='text/html;profile=mcp-app'
            x=(await c.read_resource(res.resources[0].uri)).contents[0]
            assert 'ui/initialize' in x.text and '__NANO_ORIGIN__' not in x.text
            b=await c.call_tool('nano_artifact_manage',{'operation':'browse'})
            assert not b.isError
            assert not (b.structuredContent or json.loads(b.content[0].text))['story_candidates']
    print('PASS isolated stdio MCP + ASGI /404; no production job or browser launched')
asyncio.run(main())
