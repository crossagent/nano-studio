// Actual embedded widget functions exercised with a deterministic offline DOM/player fixture.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'widget.html'),'utf8').replaceAll('__NANO_ORIGIN__','http://127.0.0.1:4292');
const script=html.split('<script>')[1].split('</script>')[0];
let audioCue;
const out={textContent:''};
const player={currentTime:18,readyState:1,duration:22,addEventListener(){},addTextTrack(){return{addCue(c){audioCue=c},mode:''}}};
const body={querySelector:k=>k.includes('data-clip-readout')?out:k.includes('video[data-review-id')?player:null,querySelectorAll:()=>[]};
const fake={document:{querySelector:()=>body,getElementById:()=>body,documentElement:{scrollWidth:1,scrollHeight:1}},parent:{postMessage(){}},addEventListener(){},setTimeout(){return 1},clearTimeout(){},ResizeObserver:class{observe(){}},URL,
 VTTCue: class{constructor(start,end,text){Object.assign(this,{start,end,text})}}};
const c=vm.createContext(fake);
vm.runInContext(script,c);
function fixture(){
 const starts=[0,144,228,300,432], ends=[144,228,300,432,528], ids=['S01-010','S01-020','S01-030','S01-040','S02-03'];
 const id='a'.repeat(32),origin='http://127.0.0.1:4292';
 let video={id,purpose:'production',category:'edit',status:'pending',title:'Synthetic cut',revision:1,duration:22,frame_count:528,fps:{numerator:24,denominator:1},source_sha256:'b'.repeat(64),sha256:'a'.repeat(64),mime:'video/mp4', url:origin+'/media/'+id,
   dialogue_status:'dialogue-unverified-cut',history:[],shots:starts.map((x,i)=>({id:ids[i],scene:i===4?'act01/scene02':'act01/scene01',in_frame:i===4?0:x,out_frame_exclusive:i===4?96:ends[i],frames:ends[i]-x,clip_in_frame:x,clip_out_frame_exclusive:ends[i],candidate_id:String(i+1).repeat(32),sha256:'a'.repeat(64),comfy_prompt_id:'synthetic',approval_id:'example'}))};
 data={story_candidates:[video],media:[]};
 storyDetail=video;storySelection=video.id;
 const draft=storyPanel('edit');
 video={...video,dialogue_status:'approved-original-dialogue',captions:{id:'c'.repeat(32),url:origin+'/media/'+'c'.repeat(32),sha256:'c'.repeat(64),cue:{start_frame:440,end_frame:524,text:'Synthetic only'}}};
 data.story_candidates=[video];storyDetail=video;storySelection=video.id;
 const dubbed=storyPanel('edit');
 clipReadout();
 return [storyKinds.includes('edit'),draft,dubbed];
}
const r=vm.runInContext('('+fixture.toString()+')()',c);
assert.ok(r[0]);assert.match(r[1],/<video /);assert.match(r[1],/22 秒 · 528 帧/);assert.match(r[1],/不是最终成片/);
assert.doesNotMatch(r[1],/本合片 8\.5 秒|204 帧/);
for(const [id,second] of [['S01-010','0.00'],['S01-020','6.00'],['S01-030','9.50'],['S01-040','12.50'],['S02-03','18.00']])
 assert.ok(r[1].includes(id+' · '+second+' 秒'));
assert.match(r[2],/SRT 字幕文件/);assert.match(r[2],/驾驶舱原对白已独立听审/);assert.ok(r[2].includes('reel-source:'));
assert.match(out.textContent,/f432.*act01\/scene02.*S02-03.*f0/);
assert.equal(audioCue.start,440/24);assert.equal(audioCue.text,'Synthetic only');
console.log('PASS actual widget rendering + 5 cross-scene anchors + source links + subtitles + timed playback label');
