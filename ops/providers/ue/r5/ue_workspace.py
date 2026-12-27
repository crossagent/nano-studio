"""Small local UE5.9 Validation workspace. No planner, profile discovery, verdict or payment client."""
from __future__ import annotations
import array,atexit,contextlib,hashlib,json,math,os,re,secrets,shutil,socket,struct,subprocess,threading,time,uuid
from pathlib import Path
from win_owner import Job,lease,ram_mib,resident_process,process_info
import native_entry

class Refused(ValueError):pass

def check(test,msg):
    if not test:raise Refused(msg)
def read(path):return json.loads(Path(path).read_text('utf-8-sig'))
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write(path,obj):
    tmp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp');tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf8');os.replace(tmp,path)
def base_env():
    names='SYSTEMROOT WINDIR SYSTEMDRIVE COMSPEC PATH PATHEXT LOCALAPPDATA APPDATA PROGRAMFILES PROGRAMW6432 PROGRAMDATA USERPROFILE HOMEDRIVE HOMEPATH COMPUTERNAME USERNAME PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS PUBLIC TEMP TMP'.split()
    return {**{k:os.environ[k] for k in names if k in os.environ},'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1','GIT_OPTIONAL_LOCKS':'0','GIT_TERMINAL_PROMPT':'0','GIT_NO_LAZY_FETCH':'1','CAUSAL_STAGE_RUN_LLM_TESTS':'0'}

def canon(p,exists=True):
    q=Path(p);check(q.is_absolute(),'operator path not absolute')
    r=q.resolve(strict=exists);check(r==q,'redirected or noncanonical operator path');return r
def git(repo,*args):
    return subprocess.check_output(['git','-c','protocol.allow=never','-c','core.fsmonitor=false','-C',str(repo),*args],env=base_env(),stdin=subprocess.DEVNULL,text=True,errors='replace',stderr=subprocess.DEVNULL,timeout=18).strip()
def bound(port):
    s=socket.socket()
    try:
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        s.bind(('127.0.0.1',port));return s
    except BaseException:
        s.close();raise Refused('port is not available: '+str(port)) from None
def pins(c,mark=lambda phase: None):
    from scoped_capture import EXPECTED
    mode=c['entry']['kind']
    check(mode in ('preview','gold','glass','native'),'unregistered entry kind')
    need={'editor','project','recorder','capturePython','map','ffmpeg'}
    if mode in ('gold','glass'):need|={'fixturePython','fixture','tlsGenerator','compose','stageDefinition'}
    check(need<=c['pins'].keys(),'incomplete native profile pins')
    # Canonicalize known operator-pinned file aliases (the laptop OfficialPlayer-Current is a junction).
    def p(k):
        q=Path(c['pins'][k]['path']);check(q.is_absolute(),'operator path not absolute')
        return q.resolve(strict=True)
    for k,rec in c['pins'].items():
        check(set(rec)=={'path','sha256'} and re.fullmatch('[0-9a-f]{64}',rec['sha256']),'invalid pin')
        mark('hash:'+k);check(p(k).is_file() and sha(p(k))==rec['sha256'],'changed frozen file: '+k)
    check(c['pins']['recorder']['sha256']==EXPECTED,'wrong scoped recorder')
    check(p('editor').name.lower() in ('unrealeditor.exe','unrealeditor-cmd.exe') and p('project').suffix.lower()=='.uproject','wrong native editor')
    check(p('ffmpeg').name.lower()=='ffmpeg.exe','wrong media executable')
    check(p('map').suffix=='.umap','no real frozen UE map')
    if mode=='native':
        p.build=native_entry.validate(c)
    else:
        mounts=[p('project').parent/'Plugins',*((p('project').parent/rel).resolve() for rel in read(p('project')).get('AdditionalPluginDirectories',[]))]
        m={'preview':('CausalStageLobby','Environment/L_Lobby.umap'),'gold':('CausalStageGoldHeist','L_GoldHeist.umap'),'glass':('CausalStageGlassBridge','Environment/L_GlassBridge.umap')}[mode]
        pack=next((d for d in p('map').parents if (d/(m[0]+'.uplugin')).is_file()),None)
        check(pack is not None and any(pack.is_relative_to(x.resolve()) for x in mounts) and p('map')==(pack/'Content'/m[1]).resolve(),'map is not the bound original project content')
    if mode in ('gold','glass'):
        check(p('fixture').parent.parent==pack and p('stageDefinition').is_relative_to(pack/'Content'),'fixture or definition belongs to a different map checkout')
    check(c['entry']['seconds'] in c['verifiedCaptureDurations'],'duration not supported by registered native recorder build')
    repos=[]
    for r in c['repositories']:
        root=Path(r['path']).resolve(strict=True);head=r['commit'];repos.append(root);mark('git:head:'+str(len(repos)))
        check(re.fullmatch('[0-9a-f]{40}',head) and git(root,'rev-parse','HEAD')==head,'checkout changed')
        mark('git:status:'+str(len(repos)));check(not git(root,'status','--porcelain=v1','--untracked-files=no'),'tracked workstation files modified')
    if mode!='native':check(any(p('project').is_relative_to(r) for r in repos),'unfrozen project checkout')
    for q in (Path(c['runs']).resolve(),Path(c['receipts']).resolve()):
        check(not any(q.is_relative_to(r) for r in repos),'evidence roots must be outside game checkouts')
    if mode!='native':
        required_dlls={'gameModuleManifest','gameModule','engineModuleManifest'}
        check(required_dlls<=c['pins'].keys(),'original game binary pins required')
        check(read(p('gameModuleManifest'))['BuildId']==read(p('engineModuleManifest'))['BuildId'],'game/editor build mismatch')
    if mode!='preview':check(set(socket.gethostbyname_ex('causal-stage.test')[2])=={'127.0.0.1'},'local name must resolve only to 127.0.0.1')
    # Test the actual capture interpreter, not Nano's optional Python packages.
    mark('python:cv2-import');subprocess.run([str(p('capturePython')),'-B','-c','import cv2,numpy'],env=base_env(),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=12)
    return p

def capacity(c,mark=lambda phase: None):
    gpu=c['budget']['gpu']
    mark('capacity:gpu');tool=shutil.which('nvidia-smi')
    check(tool,'cannot observe GPU capacity')
    data=subprocess.check_output([tool,'--query-gpu=uuid,memory.free','--format=csv,noheader,nounits'],timeout=6,stdin=subprocess.DEVNULL,text=True,stderr=subprocess.DEVNULL)
    rows={line.split(',')[0].strip():int(line.split(',')[1].strip()) for line in data.splitlines()}
    check(gpu in rows,'configured adapter absent')
    mark('capacity:disk_ram');disk=shutil.disk_usage(canon(c['runs'])).free//1048576
    cap={'vramMiB':rows[gpu],'ramMiB':ram_mib(),'diskMiB':disk}
    for name,val in cap.items():
        need=c['budget']['min'+name[0].upper()+name[1:]]
        check(type(need)==int and need>0 and val>=need,f'insufficient {name}: available={val}, minimum={need}')
    return cap

def summary(run,ue_pid,closed):
    av=run/'av';paths=('samples.mjpg','delivered-video.csv','origin.json','capture-error.txt')
    ans={'closed':closed,'bytes':{n:(av/n).stat().st_size if (av/n).is_file() else 0 for n in paths}}
    if not closed:return ans
    if not (av/'origin.json').is_file():return dict(ans,mediaError='missing completed HWND capture')
    m=read(av/'origin.json')
    check(m['recorderSHA256']==__import__('scoped_capture').EXPECTED and m['pid']==ue_pid,'capture not owned by this UE instance')
    ans.update(picture=m)
    # Accept only named PCM/WAV formats explicitly admitted by the operator below; never assert speech from nominal track presence.
    ans['audio']={'observed':False,'reason':'no clock-scoped audio evidence analyzed'}
    return ans

def tcp_owner(port):
    # The loopback listener must be owned by the fixture job (Windows venv launcher can delegate).
    ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    script=f"(Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction Stop | Where-Object LocalAddress -eq '127.0.0.1').OwningProcess"
    return int(subprocess.check_output([str(ps),'-NoProfile','-NonInteractive','-Command',script],stderr=subprocess.DEVNULL,timeout=12).strip())

def services(c,p):
    """Pre-existing operator-owned loopback services. Never start or kill them."""
    import ssl
    e=c['entry'];port=c['portPairs'][0][0]
    pid=tcp_owner(port)
    with resident_process(pid) as (birth,_):
        if e['runtime']=='live':
            image,=process_info(pid,live=True)
            check(Path(image).resolve()==p('runtimePython'),'wrong production runtime image')
        ctx=ssl.create_default_context(cafile=str(p('ca')))
        with socket.create_connection(('127.0.0.1',port),timeout=4) as sock, ctx.wrap_socket(sock,server_hostname='causal-stage.test') as wrapped:
            check(wrapped.getpeercert(binary_form=True)==ssl.PEM_cert_to_DER_cert(p('serverCertificate').read_text('ascii')),'foreign TLS runtime')
    result=dict(runtimePID=pid,runtimeBirth=birth)
    if 'audience' in e:
        token=os.environ.get('CAUSAL_EXTERNAL_INPUT_TOKEN','')
        check(re.fullmatch('[!-~]{24,256}',token),'missing LocalBridge credential')
        owner=tcp_owner(e['audience']['port'])
        with resident_process(owner) as (born,_):
            result.update(bridgePID=owner,bridgeBirth=born)
    return result

@contextlib.contextmanager
def available(c,ports):
    with bound(ports[1]):
        if c['entry']['kind']=='native':
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                udp.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                udp.bind(('127.0.0.1',c['entry']['gamePort']))
                yield
        else:
            with bound(ports[0]):yield

def start_fixture(s,c,env):
    import ssl
    p=s['p'];r=s['run'];g=s['id'];port=s['ports'][0];kind=c['entry']['kind'];tls=r/'tls';tls.mkdir()
    # Derive stage dir from the checked test source instead: private/Shows/{Show}/Tests/{file}.py.
    stage=p('fixture').parent.parent
    for cmd in ([p('fixturePython'),'-B',p('compose'),stage,'--output',r/'runtime.json'],[p('fixturePython'),'-B',p('tlsGenerator'),'--valid-days','1','--output-directory',tls]):
        subprocess.run(list(map(str,cmd)),env=env,cwd=r,check=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=35)
    # The helper subprocess and descendants are always under our own kill-on-close job.
    env.update(CAUSAL_STAGE_PROFILE=str(r/'runtime.json'),CAUSAL_STAGE_DEBUG_TRACE_PATH=str(r/'agent-trace.sqlite3'),PYTHONPATH=str(p('compose').parents[1]/'agent/src'))
    if kind=='gold':args=['--memory',r/'test.json','--tls',tls,'--port',str(port),'--run-id',g];ready=f'GOLD_READY run={g} port={port}'
    else:args=['--host','127.0.0.1','--port',str(port),'--certificate',tls/'server.pem','--private-key',tls/'server.key','--scenario','success','--speech-provider','deterministic','--memory',r/'test.json'];ready=f'CAUSAL_STAGE_HTTPS_READY: host=127.0.0.1 port={port}'
    fixture=Job([p('fixturePython'),'-B','-u',Path(__file__).with_name('fixture_child.py'),r/'fixture.log',p('fixture'),*args],r,env);s['st'].callback(fixture.close);s['fixture']=fixture
    until=time.monotonic()+25
    while time.monotonic()<until:
        check(fixture.poll() is None,'local fixture exited during startup; inspect fixture.log')
        f=r/'fixture.log'
        if f.exists() and ready in f.read_text('utf8',errors='replace'):break
        time.sleep(.15)
    else:raise Refused('local fixture did not report its assigned address')
    check(fixture.owns(tcp_owner(port)),'loopback TLS listener is not owned by this instance')
    ctx=ssl.create_default_context(cafile=str(tls/'ca.pem'))
    with socket.create_connection(('127.0.0.1',port),timeout=4) as sock, ctx.wrap_socket(sock,server_hostname='causal-stage.test') as wrapped:
        check(wrapped.getpeercert(binary_form=True)==ssl.PEM_cert_to_DER_cert((tls/'server.pem').read_text('ascii')),'foreign local TLS peer')
    # This tempfile only; retain ca.pem, never expose the key in evidence.
    # Removed during release only after the scoped fixture has been stopped.

class Provider:
    def __init__(self,manifest):
        self.c=read(manifest);self.mx=threading.RLock();self.s=None;self.closed={};atexit.register(self.shutdown)
        check(self.c['version']==1 and re.fullmatch(r'[A-Za-z0-9._-]{1,90}',self.c['profile']),'invalid local profile')
        target={k:v for k,v in self.c.items() if k!='freeze'}
        expected=hashlib.sha256(json.dumps(target,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        check(self.c['freeze']==expected,'profile changed after operator freeze')
        check(self.c['repositories'],'no frozen game source')
        check(canon(self.c['runs']).is_dir() and canon(self.c['receipts']).is_dir(),'private evidence roots absent')
        check(all(re.fullmatch(r'[A-Za-z0-9_.-]+',self.c['audio'][k]) and self.c['audio'][k] not in ('.','..') for k in ('pcm','index')),'invalid private audio evidence names')
        self.worker=threading.Thread(target=self._watch,daemon=True);self.worker.start()
    def _mark(self,phase):
        # File per service PID. Not stdout (MCP transport); no context, commands, paths or secrets.
        q=Path(self.c['receipts'])/('ue-init-'+str(os.getpid())+'.jsonl')
        with q.open('a',encoding='ascii') as diag:
            diag.write(json.dumps({'event':phase,'monotonic':time.monotonic(),'epoch':time.time(),'pid':os.getpid()},ensure_ascii=True)+'\n')
    def init(self,freeze):
        with self.mx:
            check(secrets.compare_digest(freeze,self.c['freeze']),'different frozen delivery')
            check(self.s is None,'workspace already leased')
            self._mark("init:entered");p=pins(self.c,self._mark);cap=capacity(self.c,self._mark);c=self.c;self._mark("init:reserve")
            sid=uuid.uuid4().hex;run=canon(c['runs'])/('Trip-'+sid)
            check(not run.exists(),'workspace directory collision')
            receipt=canon(c['receipts'])/sid
            st=contextlib.ExitStack();error=None
            try:
                slot=None
                for candidate in c['slots']:
                    check(re.fullmatch('[A-Za-z0-9._-]{1,80}',candidate) is not None,'invalid local slot')
                    try:st.enter_context(lease('slot-'+candidate));slot=candidate;break
                    except RuntimeError:continue
                check(slot is not None,'no locally authorized UE slot available')
                pair=None
                for ports in c['portPairs']:
                    check(len(ports)==2 and ports[0]!=ports[1] and all(type(i)==int and 1024<=i<=65535 for i in ports),'invalid local port pair')
                    try:
                        with contextlib.ExitStack() as z:
                            locked=ports+[c['entry']['gamePort']] if c['entry']['kind']=='native' else ports
                            for port in sorted(locked):z.enter_context(lease('port-'+str(port)))
                            with available(c,ports):pass
                            st.enter_context(z.pop_all());pair=ports;break
                    except (RuntimeError,Refused):continue
                check(pair is not None,'no free isolated port pair')
                from workspace_budget import Reservation,NAMES
                folder=canon(c['machineBudgetDirectory'])
                check(folder.is_dir(),'missing shared private machine budget directory')
                try:
                    reservation=Reservation(folder,sid,c['budget']['gpu'],str(canon(c['runs']).stat().st_dev),
                          {k:c['budget']['min'+k[0].upper()+k[1:]] for k in NAMES},lambda:capacity(c,self._mark))
                except (OSError,ValueError) as exc:raise Refused('local UE budget not admitted: '+str(exc)[:140]) from None
                st.callback(reservation.close)
                receipt.mkdir(exist_ok=False)
                s=dict(reservation=reservation,id=sid,token=secrets.token_urlsafe(24),slot=slot,ports=pair,run=run,receipt=receipt,
                       st=st,job=None,uepid=None,phase='ready',since=time.monotonic(),max_wait=c.get('readyLeaseSeconds',120),p=p)
                if c['entry']['kind']=='native':s['services']=services(c,p)
                self._mark('init:validate-native-argv');self._argv(s)
                self.s=s;write(receipt/'ready.json',dict(instance=sid,mode='Validate',frozen=freeze,slot=slot,capacity=cap,ports=pair))
                self._mark('init:ready');return {'state':'ready','workspace':{'id':sid,'access':s['token'],'mode':'Validate','profile':c['profile'],'freeze':freeze,'ports':pair},'capacity':cap,'evidenceDir':str(receipt)}
            except BaseException:
                st.close();self.s=None;raise
    def _get(self,i,t):
        s=self.s
        check(s is not None and secrets.compare_digest(s['id'],i) and secrets.compare_digest(s['token'],t),'no matching instance lease');return s
    @contextlib.contextmanager
    def ready_admission(self,i,t,freeze):
        # One non-exported operation: no release, local start or watchdog may interleave with admission.
        with self.mx:
            s=self._get(i,t);r=s['reservation']
            check(freeze==self.c['freeze'] and s['phase']=='ready' and r.row['phase']=='ready'
                  and r.fp is not None and not r.fp.closed,'ready reservation no longer live')
            check(time.monotonic()<s['since']+s['max_wait'],'ready lease expired before admission')
            yield
    def _argv(self,s):
        e=self.c['entry'];p=s['p'];r=s['run'];n=e['seconds'];kind=e['kind']
        from scoped_capture import valid_seconds
        check(valid_seconds(n,kind),'duration outside registered native bounds')
        if kind=='native':return native_entry.argv(self.c,s['id'],r,s['ports'])
        m={'preview':'/CausalStageLobby/Environment/L_Lobby','gold':'/CausalStageGoldHeist/L_GoldHeist','glass':'/CausalStageGlassBridge/Environment/L_GlassBridge'}[kind]
        check(p('map').stem==m.rsplit('/',1)[-1],'pinned map not requested map')
        # Must be visible. Never use RenderOffscreen, desktop capture, mic, forced foreground or synthetic frames.
        a=[p('editor'),p('project'),m,'-game','-d3d12','-windowed','-ForceRes','-ResX=1280','-ResY=720','-NoLiveCoding','-NoAnalytics','-NoSaveConfig','-nop4','-nosplash','-unattended','-ini:Engine:[Audio]:UnfocusedVolumeMultiplier=1.0',
           '-CausalStageValidationRun='+s['id'],'-ModelContextProtocolPort='+str(s['ports'][1]),'-UserDir='+str(r/'user'),'-abslog='+str(r/'Trip.log')]
        if kind=='preview':return a+['-NoHttp','-SECONDS='+str(n+int(self.c.get('startupAllowanceSeconds',120))+35),'-ExecCmds=t.MaxFPS 30']
        a+=['-CausalStageRuntimeEndpoint=https://causal-stage.test:'+str(s['ports'][0]),'-ini:Engine:[SSL]:OverrideCertificateBundlePath='+str(r/'tls/ca.pem'),'-ini:Engine:[HTTP]:HttpProxyAddress=']
        return a+(['-StockContestReviewServices','-ReviewDefinition=/CausalStageGoldHeist/DA_GoldHeist.DA_GoldHeist','-ExecCmds=t.MaxFPS 30,StockContest.Review'] if kind=='gold' else ['-CausalStageIntegration','-CausalStageIntegrationScenario=success','-ExecCmds=t.MaxFPS 30'])
    def start(self,i,t):
        with self.mx:
            s=self._get(i,t);check(s['phase']=='ready','start is once per initialized instance')
            try:
                s['p']=pins(self.c)
                try:s['reservation'].start()
                except (OSError,ValueError) as exc:raise Refused('local UE budget not available for startup: '+str(exc)[:140]) from None
                ports=s['ports']
                with available(self.c,ports):pass
                args=self._argv(s);r=s['run'];e=self.c['entry'];env=base_env()
                r.mkdir(exist_ok=False);(r/'user').mkdir()
                (s['receipt']/'Temp').mkdir()
                env.update(TMP=str(s['receipt']/'Temp'),TEMP=str(s['receipt']/'Temp'))
                if e['kind']=='native':
                    check(services(self.c,s['p'])==s['services'],'native services changed')
                    if 'audience' in e:env['CAUSAL_EXTERNAL_INPUT_TOKEN']=os.environ['CAUSAL_EXTERNAL_INPUT_TOKEN']
                elif e['kind']!='preview':start_fixture(s,self.c,env)
                job=s['reservation'].launch(lambda:Job(args,s['p']('project').parent,env),r);s.update(job=job,phase='running',since=time.monotonic(),max_wait=e['seconds']+int(self.c.get('startupAllowanceSeconds',120))+35)
                s['uepid']=job.pid
                extra=[e['map'],e['scope']] if e['kind']=='native' else []
                rec=Job([s['p']('capturePython'),'-B',Path(__file__).with_name('map_ready_capture.py'),s['p']('recorder'),str(job.pid),str(e['seconds']),r,e['kind'],str(self.c.get('startupAllowanceSeconds',120)),*extra],r,base_env())
                s['recorder']=rec;s['st'].callback(rec.close)
                ret={'state':'started','instance':i,'freeze':self.c['freeze'],'map':str(s['p']('map')),'processPID':job.pid,'userDir':str(r/'user'),'nativeMediaDir':str(r/'av'),'log':str(r/'Trip.log'),'ports':ports}
                if e['kind']=='native':
                    ret.update(argv=args,processBirth=s['reservation'].row['birth'],services=s['services'])
                write(s['receipt']/'started.json',ret);return ret
            except BaseException:
                self._release(s,'start_refused');raise
    def observe(self,i,t):
        with self.mx:
            s=self._get(i,t);self._poll(s)
            return self._snapshot(s)
    def _poll(self,s):
        if not s['job'] or s['phase']!='running':return
        r=s['run'];rec=s.get('recorder');rc=s['job'].poll()
        cr=rec.poll() if rec else None
        if ('services' in s and rc is None and 'loaded' not in s and
                (r/'av/native-clock.txt').is_file() and (r/'map-ready.json').is_file()):
            try:
                pid=s['uepid']
                with resident_process(pid) as (birth,_):
                    check(birth==s['reservation'].row['birth'] and s['job'].owns(pid),'foreign UE process')
                    paths=process_info(pid)
                    check(Path(paths[0]).resolve()==s['p']('editor'),'wrong UE image')
                    modules=native_entry.loaded(self.c,s['p'].build,paths)
                    check(s['job'].poll() is None,'UE exited during observation')
                s['loaded']=dict(instance=s['id'],pid=pid,birth=birth,modules=modules,utc=time.time())
                write(r/'loaded.json',s['loaded'])
            except Exception:
                s['mediaError']='UE job, PID, image or loaded module verification failed'
                cr=1
        if cr not in (None,0) or (s.get('fixture') and s['fixture'].poll() is not None and rc is None):
            s['phase']='failed';s['returncode']=rc;s.setdefault('mediaError','capture or fixture failed; no fallback');s['job'].close();s['job']=None
            if rec:rec.close()
            if s.get('fixture'):s['fixture'].close()
            return
        if rc is None and cr==0 and self.c['entry']['kind'] in ('preview','native'):
            s.setdefault('normalCloseAt',time.monotonic())
            if time.monotonic()-s['normalCloseAt']>20:
                s.update(phase='failed',returncode=None,mediaError='UE did not close after scoped WM_CLOSE')
                s['job'].close();s['job']=None
                return
        if rc is not None and cr is not None:s.update(phase='finished' if rc==0 and cr==0 else 'failed',returncode=rc)
    def _snapshot(self,s):
        r=s['run'];ev=summary(r,s['uepid'],s['phase'] in ('finished','failed'))
        native=self.c['entry']['kind']=='native'
        if s['phase'] in ('finished','failed') and 'picture' in ev:
            from scoped_audio import verify_audio
            window=None
            if native:
                from scoped_capture import native_window
                try:
                    timing=ev['cadence']=native_window(r,ev['picture'],self.c['entry'])
                    window=[timing['readyQpc100'],timing['lastQpc100']]
                except (OSError,KeyError,ValueError,TypeError) as exc:
                    ev['mediaError']='invalid native capture: '+str(exc)[:160]
            ev['audio']=verify_audio(r/'av',self.c['audio'],ev['picture'],window)
        bad=s.get('mediaError') or ev.get('mediaError')
        state=s['phase']
        if state=='finished':
            audio=ev.get('audio',{})
            if not bad and not audio.get('observed'):
                # The recorder reports a measurement. Only Nano has the frozen validation request.
                if (native and self.c['entry']['scope']=='window' and audio.get('physicalIntegrity') is True
                        and audio.get('nonSilent') is False):
                    state='silent_window'
                else:
                    bad='scoped audio not verified: '+audio.get('reason','missing audio')
            if bad:state='evidence_error'
        mapped=(r/'map-ready.json').is_file()
        recording=(r/'av/native-clock.txt').is_file() and (not native or mapped and (r/'capture-ready.json').is_file())
        stage='recorded' if (r/'av/origin.json').is_file() else 'recording' if recording else 'waiting_first_render' if mapped else 'waiting_original_map'
        return {'state':state,'evidenceError':bad,'instance':s['id'],'nativePID':s['uepid'],'returnCode':s.get('returncode'),'evidence':ev,'mapReady':mapped,'captureStage':stage,'productVerdict':None}
    def _release(self,s,why):
        # Closing our private job terminates descendants only, never another game or the desktop.
        j=s['job']
        if j:
            self._poll(s)
            if s['phase']=='running':s['phase']='interrupted'
            j.close();s['job']=None
        try:
            result=self._snapshot(s);result.update(releaseReason=why,released=True)
            if 'services' in s and result['state'] in ('finished','silent_window'):
                check('loaded' in s and services(self.c,s['p'])==s['services'],'missing module observation or changed services')
                result.update(loaded=s['loaded'],services=s['services'])
            # Verify evidence is confined to this instance. Do not return raw credentials or model logs.
            files={}
            for n in ('Trip.log','loaded.json','map-ready.json','capture-armed.json','capture-ready.json','capture-gate-error.txt','native-preroll/origin.json','av/samples.mjpg','av/delivered-video.csv','av/source-video.csv','av/native-clock.txt','av/qpc-utc.csv','av/origin.json','av/capture-error.txt','av/recorder.stderr',*['av/'+self.c['audio'][k] for k in ('pcm','index')],'result.json'):
                f=s['run']/n
                if f.is_file() and f.resolve()==f:files[n]={'path':str(f),'sha256':sha(f),'bytes':f.stat().st_size}
            result['files']=files;write(s['receipt']/'release.json',result)
            self.closed[(s['id'],s['token'])]=result
            while len(self.closed)>10:self.closed.pop(next(iter(self.closed)))
            return result
        finally:
            s['st'].close()
            if s['run'].is_dir() and self.c['entry']['kind'] in ('gold','glass'):
                key=s['run']/'tls/server.key'
                if key.is_file() and key.resolve()==key:key.unlink()
            self.s=None
    def release(self,i,t):
        with self.mx:
            if (i,t) in self.closed:return self.closed[(i,t)]
            return self._release(self._get(i,t),'agent_release')
    def shutdown(self):
        with self.mx:
            if self.s:
                try:self._release(self.s,'provider_exit')
                except Exception:pass
    def _watch(self):
        while True:
            time.sleep(1)
            with self.mx:
                s=self.s
                if not s:continue
                self._poll(s)
                if time.monotonic()-s['since']>s['max_wait']+ (30 if s['phase'] in ('finished','failed') else 0):
                    self._release(s,'lease_deadline')
