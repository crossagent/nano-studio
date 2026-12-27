"""Run the owner-authorized fixture, with no non-loopback network or deployment environment files."""
import os,sys,ipaddress,runpy,socket
from pathlib import Path
def guard(event,args):
    if event=='open' and isinstance(args[0],(bytes,str)):
        n=Path(os.fsdecode(args[0])).name.lower()
        if n=='.env' or n.startswith('.env.'):raise PermissionError('no deployment env file')
    if event in ('socket.bind','socket.connect','socket.sendto'):
        dest=args[1]
        if isinstance(dest,tuple) and not ipaddress.ip_address(dest[0]).is_loopback:raise PermissionError('loopback only')
    if event=='socket.getaddrinfo' and args[0] not in (None,'localhost','127.0.0.1','::1','causal-stage.test'):raise PermissionError('nonlocal name')
if __name__=='__main__':
    log,script,*args=sys.argv[1:]
    with open(log,'x',encoding='utf8',buffering=1) as out:
        sys.stdout=sys.stderr=out;sys.argv=[script,*args];sys.path.insert(0,str(Path(script).parent));sys.addaudithook(guard)
        try:runpy.run_path(script,run_name='__main__')
        except BaseException:
            import traceback
            traceback.print_exc();raise
