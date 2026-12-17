import hashlib, json, tempfile, wave
from pathlib import Path
from unittest.mock import patch
import reel_candidates as reel

class ReviewedMixTests(__import__('unittest').TestCase):
 def test_machine_seal_pcm_cue_and_order(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   wav=root/'mix.wav'
   with wave.open(str(wav),'wb') as f:
    f.setparams((2,2,48000,0,'NONE','not compressed'))
    f.writeframes(b'\x05\x01\x05\x01'*reel.MIX_SAMPLES)
   sha=hashlib.sha256(wav.read_bytes()).hexdigest()
   refs=[dict(shot_id=str(x),artifact_id=str(x),sha256=str(x)*64) for x in range(1,6)]
   doc={'sha256':'f'*64}
   cue={'start_frame':440,'end_frame':524,'text':'Synthetic cue'}
   record=dict(schema=1,verdict='approved',approval_id='synthetic-review',formal_source_sha256=doc['sha256'],
        mix_sha256=sha,reel_shots=refs,dialogue_status='approved-temp-dub',
        caption_cue=cue,audio_policy='replace-all-source-audio-one-dialogue')
   rec=root/'approval.json'; rec.write_text(json.dumps(record),encoding='utf8')
   pins={'reel_mix.audio':sha,'reel_mix.approval':hashlib.sha256(rec.read_bytes()).hexdigest()}
   names={'reel_mix_root':'.','reel_mix_audio':'mix.wav','reel_mix_approval':'approval.json'}
   with patch.object(reel,'relative',side_effect=lambda k,d: Path(names[k])),patch.object(reel,'pin',side_effect=pins.get),patch.object(reel,'RUNTIME',root):
    args=(root,lambda p,*a:p,refs,doc,'approved-temp-dub',cue)
    meta,data=reel.reviewed_mix(*args)
    self.assertEqual((meta['samples'],meta['sha256'],data), (1056000,sha,wav.read_bytes()))
    for changes in (OrderedChanges(refs=refs[::-1]),OrderedChanges(cue={**cue,'end_frame':520})):
     with self.assertRaises(ValueError):reel.reviewed_mix(root,args[1],changes.get('refs',refs),doc,args[4],changes.get('cue',cue))
    with self.assertRaises(ValueError):reel.reviewed_mix(*args[:4],'approved-original-dialogue',cue)
    corrupted=wav.read_bytes()[:-4]
    wav.write_bytes(corrupted)
    pins['reel_mix.audio']=hashlib.sha256(corrupted).hexdigest()
    with self.assertRaisesRegex(ValueError,'truncated'):reel.reviewed_mix(*args)

OrderedChanges=dict

from contextlib import closing
import math, os, sqlite3, struct, subprocess, unittest
import story_candidates as story
from test_cockpit_assembly import Fixture

class MixedEncoderTest(unittest.TestCase):
 @unittest.skipUnless(os.environ.get('NANO_TEST_FFMPEG'), 'requires an explicit local FFmpeg executable')
 def test_actual_audio_reels_and_cleanup(self):
  ff=Path(os.environ['NANO_TEST_FFMPEG']).resolve(strict=True)
  def ffmpeg(*args):
   return subprocess.run([str(ff),'-v','error','-threads','1',*map(str,args)],check=True,capture_output=True)
  def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory).resolve(); out=root/'out'; other=root/'next'
   out.mkdir(); other.mkdir()
   env=Fixture()
   for i,x in enumerate(env.map.values()):
    n=x['shots'][0]['frames']; path=root/f'clip{i}.mp4'
    ffmpeg('-f','lavfi','-i','color=red:size=64x32:rate=24','-f','lavfi','-i','sine=frequency=330:sample_rate=48000',
           '-t',n/24,'-c:v','libx264','-threads','1','-c:a','aac',path)
    x['relative_path']=path.as_posix()
   # Five local source tones are 330 Hz. Reviewed mix is exclusively 700 Hz.
   wav=root/'mix.wav'
   burst=b''.join(struct.pack('<hh',v,v) for i in range(4800) for v in [int(5000*math.sin(2*math.pi*700*i/48000))])
   with wave.open(str(wav),'wb') as f:
    f.setparams((2,2,48000,0,'NONE','not compressed')); f.writeframes(burst*220)
   exact=sha(wav); refs=env.refs(); doc={'id':'synthetic-doc','sha256':'a'*64,'cockpit_dialogue':'Synthetic cue'}
   cue={'start_frame':440,'end_frame':520,'text':'Synthetic cue'}
   rec=root/'approval.json'
   rec.write_text(json.dumps(dict(schema=1,verdict='approved',approval_id='synthetic',
        formal_source_sha256=doc['sha256'],mix_sha256=exact,reel_shots=refs,dialogue_status='approved-temp-dub',
        caption_cue=cue,audio_policy='replace-all-source-audio-one-dialogue')),encoding='utf8')
   pins={'reel_mix.audio':exact,'reel_mix.approval':sha(rec)}
   binding={'reel_mix_root':'.','reel_mix_audio':wav.name,'reel_mix_approval':rec.name}
   get_original=env.get
   def get(db,value,*args):
    return get_original(db,value,*args) if 'output' in value and isinstance(value['info'],dict) else story.get(db,value,*args)
   lookup_original=env.lookup
   env.lookup=lambda db,key:lookup_original(db,key) or story.lookup(db,key)
   env.get=get
   safe=lambda p,*_:Path(p)
   with closing(sqlite3.connect(':memory:')) as db, patch.multiple(reel,FORMAL_SHA=doc['sha256'],FFMPEG=ff,FFMPEG_SHA=sha(ff),RUNTIME=root):
    db.row_factory=sqlite3.Row
    story.init(db); db.execute('CREATE TABLE media (id,title,cat,rel,root,sha,bytes,mime,note)')
    with patch.object(reel,'relative',side_effect=lambda k,d:Path(binding[k])),patch.object(reel,'pin',side_effect=pins.get):
     args=(db,env,refs,doc,Path,safe,sha,lambda:'now','http://localhost:1')
     dst={'output':str(out),'revision':1}; mode=('approved-temp-dub',cue,'local-reviewed-mix',root)
     first=reel.execute(*args,dst,*mode)
     self.assertEqual(first['audio_decoded']['streams'],1)
     target=out/first['relative_path']; mtime=target.stat().st_mtime_ns
     with patch.object(reel.subprocess,'run',side_effect=AssertionError('repeat must not encode')):
      second=reel.execute(*args,{'output':str(other),'revision':2},*mode)
     self.assertTrue(second['reused']);self.assertEqual(first['id'],second['id']);self.assertEqual(mtime,target.stat().st_mtime_ns)
     self.assertFalse(list(other.iterdir()))
     pcm=ffmpeg('-i',target,'-map','0:a:0','-t','0.1','-ac','1','-f','s16le','-').stdout
     samples=struct.unpack('<'+'h'*(len(pcm)//2),pcm)
     def strength(hz):
      ph=[x*2*math.pi*hz/48000 for x in range(len(samples))]
      return math.hypot(sum(a*math.sin(b) for a,b in zip(samples,ph)),sum(a*math.cos(b) for a,b in zip(samples,ph)))
     self.assertGreater(strength(700),20*strength(330))
     baseline=reel.execute(*args,dst,'dialogue-unverified-cut',None)
     self.assertNotEqual(first['id'],baseline['id'])
     self.assertEqual(baseline['audio_decoded']['streams'],1)
     def fail_after_creating(argv,**kwargs):
      Path(argv[-1]).write_bytes(b'failed-partial')
      return subprocess.CompletedProcess(argv,1)
     # A changed valid subtitle legitimately changes the recipe; fail its first encode.
     changed={**cue,'end_frame':521}
     approval=json.loads(rec.read_text());approval['caption_cue']=changed
     rec.write_text(json.dumps(approval));pins['reel_mix.approval']=sha(rec)
     with patch.object(reel.subprocess,'run',side_effect=fail_after_creating):
      with self.assertRaisesRegex(ValueError,'did not encode'):
       reel.execute(*args,{'output':str(other),'revision':2},'approved-temp-dub',changed,'local-reviewed-mix',root)
     self.assertFalse(list(other.iterdir()))
     self.assertEqual(db.execute('select count(*) from story_candidate').fetchone()[0],2)
