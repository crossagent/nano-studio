"""Local stdio transport for one pinned Nano Studio MCP port. Only this user can decrypt the bearer."""
import ctypes as ct, http.client, json, socket, struct, sys
from pathlib import Path
import win32api,win32crypt,win32security
BASE=Path(__file__).resolve().parents[1]
PORTS={'planning':19251,'working_agent':19252}
def owner(port):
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
def secret(role):
    if role not in PORTS:raise ValueError()
    label,value=win32crypt.CryptUnprotectData((BASE/'private'/(role+'.dpapi')).read_bytes(),None,None,None,1)
    if label!=role:raise ValueError()
    return value.decode('ascii')
def post(role,message,protocol=None,credential='same',origin=False):
    port=PORTS[role]
    c=http.client.HTTPConnection('127.0.0.1',port,timeout=300)
    try:
        c.connect()
        owner(port)
        headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
        if protocol:headers['MCP-Protocol-Version']=protocol
        if origin:headers['Origin']='http://127.0.0.1'
        if credential:headers['Authorization']='Bearer '+secret(role if credential=='same' else credential)
        c.request('POST','/mcp',json.dumps(message,ensure_ascii=False,separators=(',',':')).encode(),headers)
        r=c.getresponse()
        raw=r.read()
        return r.status,json.loads(raw) if raw else None
    finally:c.close()
def run():
    role=sys.argv[1]
    if role not in PORTS:raise ValueError()
    version=None
    for line in sys.stdin.buffer:
        msg=None
        try:
            msg=json.loads(line)
            code,out=post(role,msg,version)
            if code not in (200,202,204):raise ValueError()
            if msg.get('method')=='initialize' and out and 'result' in out:version=out['result']['protocolVersion']
        except Exception:
            if not isinstance(msg,dict) or 'id' not in msg:continue
            out={'jsonrpc':'2.0','id':msg['id'],'error':{'code':-32603,'message':'Local Nano Studio endpoint unavailable'}}
        if out is not None:
            sys.stdout.buffer.write(json.dumps(out,ensure_ascii=False,separators=(',',':')).encode()+b'\n')
            sys.stdout.buffer.flush()
if __name__=='__main__':run()
