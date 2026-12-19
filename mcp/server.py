"""Studio MCP App. No production runtime or external service is required."""
from pathlib import Path
import os
import sys
from mcp.server.fastmcp import FastMCP
import pipeline

app = FastMCP('Studio', host='127.0.0.1', port=int(os.getenv('MH_MCP_PORT','14658')),
              stateless_http=True, json_response=True)
URI = 'ui://studio/workbench.html'
visibility = {'ui':{'visibility':['app','model']}}


@app.resource(URI,name='项目工作台',mime_type='text/html;profile=mcp-app',meta={'ui':{'prefersBorder':False}})
def workbench()->str:return (Path(__file__).parent/'workbench.html').read_text(encoding='utf-8')
@app.tool(meta={'ui':{'resourceUri':URI,'visibility':['model','app']},'ui/resourceUri':URI},structured_output=False)
def studio_open(project:str="")->dict:
    """按项目标识直接打开项目，留空时显示项目列表。"""
    return pipeline.catalog(project)

@app.tool(meta=visibility,structured_output=False)
def studio_list(project:str='')->dict:
    """列出项目或读取指定项目的流程、任务与发布记录。"""
    return pipeline.catalog(project)

@app.tool(meta=visibility,structured_output=False)
def studio_project(name:str, template:str, prefix:str='', enabled:list[str]|None=None, description:str="")->dict:
    """按 studio_list 返回的模板、目录前缀与可选节点创建项目。"""
    return pipeline.create(name, template, prefix, enabled or [], description)


@app.tool(meta=visibility,structured_output=False)
def studio_task(project:str, step:int, action:str, issue:str='', task_id:str='')->dict:
    """节点任务 create / prepare / submit / approve / reject / publish。提交时冻结文件，通过后单独发布。"""
    return pipeline.change(project,step,action,issue,task_id)

@app.tool(meta={'ui':{'visibility':['app']}},structured_output=False)
def studio_preview(project:str, task_id:str, key:str)->dict:
    return pipeline.preview(project,task_id,key)

if __name__ == '__main__':
    app.run(transport='streamable-http' if '--http' in sys.argv else 'stdio')
