import hashlib,json,sqlite3,struct,tempfile,unittest,zlib
from pathlib import Path
from unittest.mock import patch
import clip_handoff as h

def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def png():
 def chunk(k,s):return struct.pack('>I',len(s))+k+s+struct.pack('>I',zlib.crc32(k+s))
 return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0\0\0\0'))+chunk(b'IEND',b'')
def safe(p,root,require=False):
 if p.is_symlink():raise ValueError('test blocked link')
 p=p.resolve(strict=require)
 if not p.is_relative_to(root.resolve(strict=True)):raise ValueError('outside')
 if require and not p.is_file():raise ValueError('not a file')
 return p

class HandoffTests(unittest.TestCase):
 def test_distinct_entities_repeat_recovery_review_and_withdraw(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory); work=root/'inputs'; work.mkdir(); output=root/'out';output.mkdir()
   (work/'draft.blend').write_bytes(b'Synthetic editable fixture, not a video')
   (work/'shot.mp4').write_bytes(b'Synthetic encoded fixture; actual video test occurs in QA')
   (work/'f0.png').write_bytes(png())
   scope=dict(shot_id='S02-03',camera='safe-camera',fps=24,frames=24)
   source=dict(path='draft.blend',sha256=sha(work/'draft.blend'))
   row=dict(**scope,revision='draft-beta',source=source,exports={})
   for role,name in (('white_model_video','shot.mp4'),('rendered_first_frame','f0.png')):
    row['exports'][role]=dict(**scope,path=name,sha256=sha(work/name),source_revision='draft-beta',source_sha256=source['sha256'],render_frame=0)
   with sqlite3.connect(':memory:') as db, patch.object(h,'deployment_manifest',return_value=(work,{'S02-03':row},'a'*64)):
    db.row_factory=sqlite3.Row;db.execute('create table version(id, status)');db.execute("insert into version values ('old','approved')")
    h.init(db);h.init(db)
    opt=dict(output=output,revision=1)
    a,raw,_=h.inspection(root,safe,sha,'S02-03','testorigin')
    self.assertTrue(a['ready'])
    snapshot=h.snapshot_work(db,a,raw,Path,safe,sha,'S02-03',opt,lambda:'t0')
    self.assertFalse(h.listing(db)['deliverables'])
    args=(db,root,Path,safe,sha,'S02-03','testorigin',opt,lambda:'t1',lambda *_:dict(width=1,height=1,frames=24,fps=24))
    item=h.export(*args)
    self.assertNotEqual(snapshot['id'],item['id'])
    self.assertTrue(h.export(*args)['reused'])
    self.assertFalse(item['can_publish'])
    with self.assertRaises(ValueError):h.publish(db,item['id'],item['sha256'],'wrong',Path,safe,sha,'testorigin',lambda:'t2',opt)
    proof=(db,item['id'],item['sha256'],item['files']['white_model_video']['sha256'],item['files']['rendered_first_frame']['sha256'],'approve','review',12)
    with self.assertRaises(ValueError):h.review(*proof,dict(camera=True,hands=False,prop_contact=True),True,Path,safe,sha,'testorigin',lambda:'t2')
    applied=h.review(*proof,dict(camera=True,hands=True,prop_contact=True),True,Path,safe,sha,'testorigin',lambda:'t2')
    ticket=applied['review_history'][0]['id']
    release=h.publish(db,item['id'],item['sha256'],ticket,Path,safe,sha,'testorigin',lambda:'t3',opt)
    self.assertNotEqual(release['id'],item['id'])
    q=output/release['files']['white_model_video']['relative_path']
    self.assertEqual({f.name for f in q.parent.iterdir()},{'white-model-video.mp4','rendered-first-frame.png','release.json'})
    db.execute('delete from deliverable_release_event where id=?',(release['id'],)); db.commit() # simulate lost DB tail, not production
    recovered=h.publish(db,item['id'],item['sha256'],ticket,Path,safe,sha,'testorigin',lambda:'t4',opt)
    self.assertEqual(recovered['created_at'],'t3')
    self.assertTrue(h.publish(db,item['id'],item['sha256'],ticket,Path,safe,sha,'testorigin',lambda:'t4',opt)['reused'])
    a=h.withdraw(db,release['id'],'replace later',lambda:'t5')
    self.assertTrue(h.withdraw(db,release['id'],'repeat',lambda:'t6')['reused'])
    self.assertFalse(h.listing(db)['published'])
    self.assertTrue(q.exists())
    self.assertEqual(db.execute('select status from version').fetchone()[0],'approved')
    row['exports']['rendered_first_frame']['source_revision']='another-edit'
    stale,_,_=h.inspection(root,safe,sha,'S02-03','testorigin')
    self.assertFalse(stale['ready'])
    self.assertNotIn('rendered_first_frame',stale['files'])
    with self.assertRaises(ValueError):h.export(*args)
class HandoffCompareAndSwap(unittest.TestCase):
 def test_actual_descriptor_swaps_concurrently_before_confirmation(self):
  import os,threading
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory); inputs=root/'pair';inputs.mkdir()
   (inputs/'source.blend').write_bytes(b'editable')
   (inputs/'white.mp4').write_bytes(b'preview fixture')
   (inputs/'frozen.png').write_bytes(png())
   (root/'production-bindings.json').write_text(json.dumps({'clip_handoff_manifest':'pair/manifest.json'}))
   def descriptor(revision):
    q=dict(shot_id='S02-03',camera='cam',fps=24,frames=24)
    f=inputs/'source.blend';rev=dict(**q,revision=revision,source=dict(path=f.name,sha256=sha(f)),exports={})
    for k,n in (('white_model_video','white.mp4'),('rendered_first_frame','frozen.png')):
     rev['exports'][k]=dict(**q,path=n,sha256=sha(inputs/n),source_sha256=sha(f),source_revision=revision,render_frame=0)
    mp=inputs/'manifest.json';tmp=inputs/'manifest.tmp'
    tmp.write_text(json.dumps(dict(schema=1,shots={'S02-03':rev})))
    os.replace(tmp,mp)
    pp=root/'production-pins.json';tmp=root/'pins.tmp'
    tmp.write_text(json.dumps({'clip_handoff.manifest':sha(mp)}))
    os.replace(tmp,pp)
   config={'revision':1}
   with patch.object(h,'RUNTIME',root):
    descriptor('r1')
    old,_,_=h.challenge(root,safe,sha,'S02-03','testorigin',config)
    expect=(old['confirmation_token'],old['source_work']['id'],old['source_work']['sha256'],old['expected_handoff_sha256'])
    before=threading.Event(); after=threading.Event()
    def writer():
     before.wait(timeout=2);descriptor('r2');after.set()
    t=threading.Thread(target=writer);t.start();before.set();self.assertTrue(after.wait(2));t.join()
    current,_,_=h.challenge(root,safe,sha,'S02-03','testorigin',config)
    self.assertNotEqual(old['expected_handoff_sha256'],current['expected_handoff_sha256'])
    with self.assertRaisesRegex(ValueError,'stale'):h.assert_current(current,*expect)
    live=(current['confirmation_token'],current['source_work']['id'],current['source_work']['sha256'],current['expected_handoff_sha256'])
    h.assert_current(current,*live)
    next_config,_,_=h.challenge(root,safe,sha,'S02-03','testorigin',{'revision':2})
    with self.assertRaisesRegex(ValueError,'stale'):h.assert_current(next_config,*live)
class HandoffAppearanceSemantics(unittest.TestCase):
 def test_primary_appearance_requires_distinct_provenance_and_gray_is_evidence(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   def write(n,data):
    p=root/n;p.write_bytes(data);return {'path':n,'sha256':sha(p)}
   source=write('source.blend',b'editable')
   video=write('white.mp4',b'neutral')
   photo=write('photo.png',b'photoreal')
   gray=write('gray.png',b'neutral still')
   technical=write('photo-receipt.json',json.dumps(dict(schema=1,kind='production-input-provenance-not-an-approval',
     shot='S02-03',revision='R3',camera='locked',no_review_or_publish=True,editable_blend={'sha256':source['sha256']},
     white_model_video={'sha256':video['sha256'],'export':dict(frames=96,fps=24,dimensions=[608,256])},
     aligned_first_frame={'sha256':photo['sha256'],'dimensions':[608,256]})).encode())
   proof=dict(shot_id='S02-03',source_sha256=source['sha256'],source_revision='R3',camera='locked',fps=24,frames=96)
   row=dict(shot_id='S02-03',revision='R3',camera='locked',fps=24,frames=96,source=source,
         exports=dict(white_model_video={**proof,**video},appearance_first_frame={**proof,**photo,'render_frame':0,
           'provenance_kind':'independently-generated-from-same-camera','provenance_note':'Independently generated, review-attested camera match.',
           'source_receipt_path':technical['path'],'source_receipt_sha256':technical['sha256']}),
         evidence={'gray_first_frame':{**proof,**gray,'render_frame':0}})
   with patch.object(h,'deployment_manifest',return_value=(root,{'S02-03':row},'f'*64)):
    result,files,_=h.inspection(root,safe,sha,'S02-03','origin')
    self.assertTrue(result['ready'])
    self.assertEqual(result['files']['rendered_first_frame']['sha256'],photo['sha256'])
    self.assertEqual(result['gray_reference']['sha256'],gray['sha256'])
    self.assertEqual(result['first_frame_provenance']['kind'],'independently-generated-from-same-camera')
    identity=h.identity(result)
    row['exports']['appearance_first_frame']['provenance_note']='A separate verifiable production provenance statement.'
    newer,_,_=h.inspection(root,safe,sha,'S02-03','origin')
    self.assertNotEqual(identity,h.identity(newer))
    del row['exports']['appearance_first_frame']['source_receipt_sha256']
    blocked,_,_=h.inspection(root,safe,sha,'S02-03','origin')
    self.assertFalse(blocked['ready'])
    self.assertNotIn('rendered_first_frame',blocked['files'])
    # Both receipt roles can lie identically; compare the valid receipt with actual decoded media.
    (root/'photo.png').write_bytes(png())
    photo['sha256']=sha(root/'photo.png')
    f=row['exports']['appearance_first_frame'];f['sha256']=photo['sha256']
    exact=json.loads((root/'photo-receipt.json').read_text(encoding='utf8'))
    for target in (exact['white_model_video']['export'],exact['aligned_first_frame']):
     target['dimensions']=[608,256] # both claims agree, actual synthetic PNG and decoded clip are 1×1
    exact['aligned_first_frame']['sha256']=photo['sha256']
    (root/'photo-receipt.json').write_text(json.dumps(exact),encoding='utf8')
    f['source_receipt_sha256']=sha(root/'photo-receipt.json')
    out=root/'output';out.mkdir()
    with sqlite3.connect(':memory:') as db:
     db.row_factory=sqlite3.Row;h.init(db)
     args=(db,root,Path,safe,sha,'S02-03','testorigin',dict(output=out,revision=1),lambda:'now',
           lambda *_:dict(width=1,height=1,frames=96,fps=24,square_pixels=True))
     with self.assertRaisesRegex(ValueError,'receipt raster'):h.export(*args)
     self.assertFalse(list(out.iterdir()))
