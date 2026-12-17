"""No network; synthetic scoped task and both ComfyUI option formats."""
import hashlib,json,struct,tempfile,unittest,zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import h3_preparation as p

def sha(q):return hashlib.sha256(q.read_bytes()).hexdigest()
def get(q,*_):return json.loads(q.read_text('utf8'))
def safe(q,root,*_):
 x=q.resolve(strict=True)
 assert x.is_relative_to(root.resolve())
 return x
def write(q,obj):
 with q.open('x',encoding='utf8') as h:json.dump(obj,h)
class Preparation(unittest.TestCase):
 def test_cases(self):
    self.assertEqual(p.combo({'N':{'input':{'required':{'x':[['a'],{}]}}}},'N','x'),['a'])
    self.assertEqual(p.combo({'N':{'input':{'required':{'x':['COMBO',{'options':['b']}]}}}},'N','x'),['b'])
    with self.assertRaises(ValueError):p.combo({'N':{'input':{'required':{'x':['COMBO',{}]}}}},'N','x')
    with tempfile.TemporaryDirectory() as d:
     root=Path(d); official=Path(__file__).resolve().parents[1]/'comfyui/workflows'
     graph=root/'platform/comfyui/workflows/minimax-h3-previs-firstframe.api.json';graph.parent.mkdir(parents=True)
     definition=graph.with_name('minimax-h3-previs-firstframe.definition.json')
     for q in (graph,definition):q.write_bytes((official/q.name).read_bytes())
     task='configured-test-shot'; shot='S01-020'; t=root/'tasks/comfyui'/task;work=t/'work'
     work.mkdir(parents=True);(t/'inputs').mkdir();write(t/'task.json',{'schema':1,'domain':'clip'})
     files=p.names(shot,90)
     def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
     png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',608,256,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(bytes((608*3+1)*256)))+chunk(b'IEND',b'')
     for k,v in {'first_frame':png,'clay_f0':b'gray','video':b'guide','prompt':b'test sealed prompt'}.items():(t/files[k]).write_bytes(v)
     native=root/'blender/output/r6';native.mkdir(parents=True)
     (native/'s01-020-h3-clay-f0.png').write_bytes(b'gray')
     (native/'s01-020-h3-clay-090f.mp4').write_bytes(b'guide')
     write(work/'first-frame-approval.json',dict(schema=1,shot=shot,revision='R6',verdict='approved',source='local-reviewed-first-frame',
             approved_first_frame=files['first_frame'],sha256=sha(t/files['first_frame']),clay_f0_sha256=sha(t/files['clay_f0'])))
     remote={};seen=[]
     def ask(_,url):
      seen.append(url);assert url.startswith('/object_info/')
      node=url.rsplit('/',1)[-1];field='file' if node=='LoadVideo' else 'image'
      spec=['COMBO',{'options':list(remote)}] if node=='LoadVideo' else [list(remote),{}]
      return {node:{'input':{'required':{field:spec}}}}
     def verify(s,verify_upload):
      self.assertEqual(s,shot)
      a=get(work/'input-receipt.json')
      self.assertEqual(get(work/'batch.json')['jobs'][0]['parameters']['first_frame'],a['first_frame'])
      if verify_upload:self.assertEqual(a['approved_first_frame_sha256'],remote[a['first_frame']])
     def upload(g,source,name,h,ext):
      self.assertEqual(h,sha(source));remote[name]=h;return True
     g=SimpleNamespace(COMFY='http://127.0.0.1:8188',FINAL_TASKS={shot:task},SLOTS={shot:(84,90,102)},
            ROOT=root,TASKROOT=root/'tasks',BTASK=root/'blender',GRAPH=graph,DEFINITION=definition,safe_dir=lambda p,_:p,
            local_file=safe,atomic_exclusive_json=write,call=ask,final_frame_record=verify)
     args=g,{'comfy':g.COMFY},{'sha256':'a'*64,'shots':[{'id':shot,'frames':84}]},shot
     # Truncate valid, approved-by-digest synthetic PNG; full decoder must still fail closed.
     look=t/files['first_frame']; approval_file=work/'first-frame-approval.json'; approval=get(approval_file)
     look.write_bytes(png[:32]);bad={**approval,'sha256':sha(look)}
     approval_file.write_text(json.dumps(bad),encoding='utf8')
     with self.assertRaises(ValueError):p.prepare(*args,False,get,safe,sha)
     look.write_bytes(png);approval_file.write_text(json.dumps(approval),encoding='utf8')
     with patch.object(p,'upload',side_effect=upload) as u:
      stat=p.prepare(*args,False,get,safe,sha)
      self.assertEqual(stat['status'],'ready-for-confirmation');self.assertFalse((work/'input-receipt.json').exists());self.assertEqual(u.call_count,0)
      stat=p.prepare(*args,True,get,safe,sha)
      self.assertEqual(stat['status'],'prepared-verified');self.assertEqual(u.call_count,2)
      baseline=sha(work/'batch.json')
      self.assertEqual(p.prepare(*args,True,get,safe,sha)['status'],'already-prepared-verified')
      self.assertEqual(sha(work/'batch.json'),baseline);self.assertEqual(u.call_count,2)
      self.assertEqual(seen,['/object_info/LoadImage','/object_info/LoadVideo'])
      (work/'batch.json').unlink()
      with self.assertRaisesRegex(ValueError,'Partial preparation'):p.prepare(*args,True,get,safe,sha)
if __name__=='__main__':unittest.main()
