"""stdio → owner-checked loopback, or explicitly pinned Render HTTPS for planning only."""
import argparse, ctypes as ct, getpass, http.client, json, re, socket, ssl, struct, sys
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
PORTS={'planning':19251,'working_agent':19252}
def owner(port):
    import win32api, win32security
    size=ct.c_ulong()
    table=ct.windll.iphlpapi.GetExtendedTcpTable
    if table(None,ct.byref(size),False,2,3,0)!=122:raise OSError('TCP table')
    data=ct.create_string_buffer(size.value+4096)
    size.value=len(data)
    if table(data,ct.byref(size),False,2,3,0):raise OSError('TCP table')
    rows=[struct.unpack_from('<6I',data,4+24*j) for j in range(struct.unpack_from('<I',data)[0])]
    pids=[pid for state,addr,p,_,_,pid in rows if state==2 and addr==0x0100007f and socket.ntohs(p&65535)==port]
    if len(pids)!=1:raise OSError('untrusted Studio listener')
    def user(handle):
        token=win32security.OpenProcessToken(handle,8)
        try:
            return win32security.GetTokenInformation(token,win32security.TokenUser)[0]
        finally:token.Close()
    proc=win32api.OpenProcess(0x1000,False,pids[0])
    try:
        if user(proc)!=user(win32api.GetCurrentProcess()):raise OSError('wrong Studio account')
    finally:proc.Close()
    return pids[0]
def render_target(role, host):
    if role != 'planning' or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com', host):
        raise ValueError('expected the exact lowercase Render host for planning only')
    return host

def secret(role, render_host=None):
    import win32crypt
    if role not in PORTS:raise ValueError()
    expected, name = role, role
    if render_host is not None:
        expected, name = 'planning-render:'+render_target(role, render_host), 'planning-render'
    label,value=win32crypt.CryptUnprotectData((BASE/'private'/(name+'.dpapi')).read_bytes(),None,None,None,1)
    if label!=expected:raise ValueError()
    return value.decode('ascii')

def provision(role, host):
    import win32crypt
    host = render_target(role, host)
    if not sys.stdin.isatty() or not sys.stderr.isatty():raise ValueError('interactive terminal required')
    token = getpass.getpass('Render planning bearer for '+host+': ')
    if not re.fullmatch(r'[a-zA-Z0-9_=-]{32,}',token):raise ValueError('invalid bearer')
    ciphertext = win32crypt.CryptProtectData(token.encode('ascii'),'planning-render:'+host,None,None,None,1)
    # Use the installation's existing private directory/ACL. Never replace an existing token.
    with (BASE/'private/planning-render.dpapi').open('xb') as file:file.write(ciphertext)

def post(role,message,protocol=None,credential='same',origin=False,*,render_host=None):
    port=PORTS[role]
    if render_host is not None:
        host=render_target(role,render_host)
        if credential not in ('same',None):raise ValueError('local credentials cannot go to Render')
        c=http.client.HTTPSConnection(host,443,timeout=300,context=ssl.create_default_context())
    else:
        c=http.client.HTTPConnection('127.0.0.1',port,timeout=300)
    try:
        c.connect()
        if render_host is None:owner(port)
        headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
        if protocol:headers['MCP-Protocol-Version']=protocol
        if origin:headers['Origin']='http://127.0.0.1'
        if credential:headers['Authorization']='Bearer '+secret(role if credential=='same' else credential,render_host)
        c.request('POST','/mcp',json.dumps(message,ensure_ascii=False,separators=(',',':')).encode(),headers)
        r=c.getresponse()
        raw=r.read()
        return r.status,json.loads(raw) if raw else None
    finally:c.close()
def run():
    parser=argparse.ArgumentParser()
    parser.add_argument('role',choices=PORTS)
    parser.add_argument('--render-host')
    parser.add_argument('--provision-render-token',action='store_true')
    a=parser.parse_args()
    role=a.role
    if a.render_host is not None:render_target(role,a.render_host)
    if a.provision_render_token:
        if not a.render_host:parser.error('expected --render-host')
        return provision(role,a.render_host)
    version=None
    for line in sys.stdin.buffer:
        msg=None
        try:
            msg=json.loads(line)
            code,out=post(role,msg,version,render_host=a.render_host)
            if code not in (200,202,204):raise ValueError()
            if msg.get('method')=='initialize' and out and 'result' in out:version=out['result']['protocolVersion']
        except Exception:
            if not isinstance(msg,dict) or 'id' not in msg:continue
            out={'jsonrpc':'2.0','id':msg['id'],'error':{'code':-32603,'message':'Nano Studio endpoint unavailable'}}
        if out is not None:
            sys.stdout.buffer.write(json.dumps(out,ensure_ascii=False,separators=(',',':')).encode()+b'\n')
            sys.stdout.buffer.flush()
if __name__=='__main__':run()
