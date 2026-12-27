"""Register one finite local UE instance type. Nothing is installed, launched, fetched or inferred online."""
import argparse,hashlib,json,os,re,subprocess
from pathlib import Path
from ue_workspace import sha,git

def freeze(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
def main(args=None):
    p=argparse.ArgumentParser()
    for k in ('registry','out'):p.add_argument('--'+k,type=Path,required=True)
    a=p.parse_args(args)
    c=json.loads(a.registry.read_text('utf-8-sig'))
    # The registry is private to the local operator. It may not be substituted with call arguments.
    for k in ('runs','receipts'):
        q=Path(c[k]).resolve();q.mkdir(parents=True,exist_ok=True);c[k]=str(q)
    for r in c['repositories']:
        r['path']=str(Path(r['path']).resolve(strict=True))
        actual=git(r['path'],'rev-parse','HEAD')
        if not re.fullmatch('[0-9a-f]{40}',r['commit']) or actual!=r['commit']:raise RuntimeError('unexpected pre-deployment revision for '+r['path'])
    c['pins']={k:{'path':str(Path(v).resolve(strict=True)),'sha256':sha(Path(v))} for k,v in c.pop('files').items()}
    # A declared frozen file SHA (particularly a binary from a different build) must agree; do not bless it on mismatch.
    expected=c.pop('expectedHashes')
    for k,h in expected.items():
        if c['pins'][k]['sha256']!=h:raise RuntimeError('registered bytes do not match authorized '+k)
    if 'recorder' not in expected or 'map' not in expected:raise ValueError('operator must pin known actual recorder and candidate map identities')
    if c['entry']['kind']=='native':
        from native_entry import validate
        if 'buildManifest' not in expected:raise ValueError('missing trusted build manifest digest')
        validate(c)
    c['freeze']=freeze(c)
    with a.out.open('x',encoding='utf-8') as f:json.dump(c,f,ensure_ascii=False,indent=2)
    print(c['freeze'])
if __name__=='__main__':main()
