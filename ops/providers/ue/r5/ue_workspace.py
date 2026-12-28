"""Generic local UE5 validation workspace. No game-specific rules, planner, or verdict."""
from __future__ import annotations
import atexit, contextlib, hashlib, json, os, re, secrets, shutil, socket, subprocess, threading, time, uuid
from pathlib import Path
from win_owner import Job, lease, ram_mib
import native_entry

_BLOCKED_ENV = {"STUDIO_SIGNING_KEY", "STUDIO_MCP_TOKEN", "STUDIO_POSTGRES_DSN"}


class Refused(ValueError):
    pass


def check(test, msg):
    if not test:
        raise Refused(msg)


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def write(path, obj):
    tmp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), 'utf8')
    os.replace(tmp, path)


def base_env(extra_names=()):
    names = ('SYSTEMROOT WINDIR SYSTEMDRIVE COMSPEC PATH PATHEXT LOCALAPPDATA APPDATA '
             'PROGRAMFILES PROGRAMW6432 PROGRAMDATA USERPROFILE HOMEDRIVE HOMEPATH '
             'COMPUTERNAME USERNAME PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS PUBLIC TEMP TMP').split()
    env = {**{k: os.environ[k] for k in names if k in os.environ},
           'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
           'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0', 'GIT_NO_LAZY_FETCH': '1'}
    for k in extra_names:
        if k not in _BLOCKED_ENV and k in os.environ:
            env[k] = os.environ[k]
    return env


def canon(p, exists=True):
    q = Path(p)
    check(q.is_absolute(), 'operator path not absolute')
    r = q.resolve(strict=exists)
    check(r == q, 'redirected or noncanonical operator path')
    return r


def bound(port):
    s = socket.socket()
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(('127.0.0.1', port))
        return s
    except BaseException:
        s.close()
        raise Refused('port is not available: ' + str(port)) from None


def _file(c, key):
    table = c.get('files') or c.get('pins') or {}
    check(key in table, 'missing profile file: ' + key)
    entry = table[key]
    raw = entry['path'] if isinstance(entry, dict) else entry
    p = Path(raw).resolve(strict=True)
    check(p.is_file(), 'missing file: ' + key)
    return p


def _game_ports(entry):
    gp = entry.get('gamePort')
    if gp is None:
        return [None]
    return [gp] if isinstance(gp, int) else list(gp)


def capacity(c):
    gpu = c['budget']['gpu']
    tool = shutil.which('nvidia-smi')
    check(tool, 'cannot observe GPU capacity')
    data = subprocess.check_output(
        [tool, '--query-gpu=uuid,memory.free', '--format=csv,noheader,nounits'],
        timeout=6, stdin=subprocess.DEVNULL, text=True, stderr=subprocess.DEVNULL)
    rows = {line.split(',')[0].strip(): int(line.split(',')[1].strip()) for line in data.splitlines()}
    check(gpu in rows, 'configured adapter absent')
    disk = shutil.disk_usage(canon(c['runs'])).free // 1048576
    cap = {'vramMiB': rows[gpu], 'ramMiB': ram_mib(), 'diskMiB': disk}
    for name, val in cap.items():
        need = c['budget']['min' + name[0].upper() + name[1:]]
        check(type(need) == int and need > 0 and val >= need,
              f'insufficient {name}: available={val}, minimum={need}')
    return cap


def summary(run, ue_pid, closed):
    av = run / 'av'
    paths = ('samples.mjpg', 'delivered-video.csv', 'origin.json', 'capture-error.txt')
    ans = {'closed': closed, 'bytes': {n: (av / n).stat().st_size if (av / n).is_file() else 0 for n in paths}}
    if not closed:
        return ans
    if not (av / 'origin.json').is_file():
        return dict(ans, mediaError='missing completed HWND capture')
    m = read(av / 'origin.json')
    check(m['pid'] == ue_pid, 'capture not owned by this UE instance')
    ans.update(picture=m)
    ans['audio'] = {'observed': False, 'reason': 'no clock-scoped audio evidence analyzed'}
    return ans


@contextlib.contextmanager
def available(ports, game_port=None):
    with bound(ports[1]):
        if game_port is not None:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                udp.bind(('127.0.0.1', game_port))
                yield
        else:
            yield


class Provider:
    def __init__(self, manifest):
        self.c = read(manifest)
        self.mx = threading.RLock()
        self.s = None
        self.closed = {}
        atexit.register(self.shutdown)
        check(self.c.get('version', 1) == 1 and re.fullmatch(r'[A-Za-z0-9._-]{1,90}', self.c['profile']),
              'invalid local profile')
        check(canon(self.c['runs']).is_dir() and canon(self.c['receipts']).is_dir(),
              'private evidence roots absent')
        check(all(re.fullmatch(r'[A-Za-z0-9_.-]+', self.c['audio'][k]) and self.c['audio'][k] not in ('.', '..')
                  for k in ('pcm', 'index')), 'invalid audio evidence names')
        native_entry.validate(self.c)
        self.worker = threading.Thread(target=self._watch, daemon=True)
        self.worker.start()

    def init(self, freeze=''):
        with self.mx:
            if self.c.get('freeze') and freeze:
                check(secrets.compare_digest(freeze, self.c['freeze']), 'different profile label')
            check(self.s is None, 'workspace already leased')
            c = self.c
            native_entry.validate(c)
            cap = capacity(c)
            sid = uuid.uuid4().hex
            run = canon(c['runs']) / ('Trip-' + sid)
            check(not run.exists(), 'workspace directory collision')
            receipt = canon(c['receipts']) / sid
            st = contextlib.ExitStack()
            try:
                slot = None
                for candidate in c['slots']:
                    check(re.fullmatch('[A-Za-z0-9._-]{1,80}', candidate) is not None, 'invalid local slot')
                    try:
                        st.enter_context(lease('slot-' + candidate))
                        slot = candidate
                        break
                    except RuntimeError:
                        continue
                check(slot is not None, 'no locally authorized UE slot available')
                pair = game_port = None
                game_ports = _game_ports(c['entry'])
                for idx, ports in enumerate(c['portPairs']):
                    gp = game_ports[idx] if idx < len(game_ports) else game_ports[-1]
                    try:
                        with contextlib.ExitStack() as z:
                            locked = [ports[1], *([gp] if gp is not None else [])]
                            for port in sorted(locked):
                                z.enter_context(lease('port-' + str(port)))
                            with available(ports, gp):
                                pass
                            st.enter_context(z.pop_all())
                            pair = ports
                            game_port = gp
                            break
                    except (RuntimeError, Refused):
                        continue
                check(pair is not None, 'no free isolated port pair')
                from workspace_budget import Reservation, NAMES
                folder = canon(c['machineBudgetDirectory'])
                check(folder.is_dir(), 'missing shared private machine budget directory')
                try:
                    reservation = Reservation(
                        folder, sid, c['budget']['gpu'], str(canon(c['runs']).stat().st_dev),
                        {k: c['budget']['min' + k[0].upper() + k[1:]] for k in NAMES},
                        lambda: capacity(c))
                except (OSError, ValueError) as exc:
                    raise Refused('local UE budget not admitted: ' + str(exc)[:140]) from None
                st.callback(reservation.close)
                receipt.mkdir(exist_ok=False)
                s = dict(reservation=reservation, id=sid, token=secrets.token_urlsafe(24),
                         slot=slot, ports=pair, gamePort=game_port, run=run, receipt=receipt,
                         st=st, job=None, uepid=None, phase='ready', since=time.monotonic(),
                         max_wait=c.get('readyLeaseSeconds', 120))
                native_entry.argv(c, sid, run, pair, game_port)
                self.s = s
                write(receipt / 'ready.json', dict(instance=sid, mode='Validate', slot=slot, capacity=cap,
                                                   ports=pair, gamePort=game_port))
                return {'state': 'ready',
                        'workspace': {'id': sid, 'access': s['token'], 'mode': 'Validate',
                                      'profile': c['profile'], 'freeze': c.get('freeze') or c['profile'],
                                      'ports': pair, 'gamePort': game_port},
                        'capacity': cap, 'evidenceDir': str(receipt)}
            except BaseException:
                st.close()
                self.s = None
                raise

    def _get(self, i, t):
        s = self.s
        check(s is not None and secrets.compare_digest(s['id'], i) and secrets.compare_digest(s['token'], t),
              'no matching instance lease')
        return s

    def start(self, i, t):
        with self.mx:
            s = self._get(i, t)
            check(s['phase'] == 'ready', 'start is once per initialized instance')
            try:
                c = self.c
                e = c['entry']
                try:
                    s['reservation'].start()
                except (OSError, ValueError) as exc:
                    raise Refused('local UE budget not available for startup: ' + str(exc)[:140]) from None
                ports = s['ports']
                gp = s['gamePort']
                with available(ports, gp):
                    pass
                args = native_entry.argv(c, s['id'], s['run'], ports, gp)
                r = s['run']
                env = base_env(e.get('passEnv', ()))
                r.mkdir(exist_ok=False)
                (r / 'user').mkdir()
                (s['receipt'] / 'Temp').mkdir()
                env.update(TMP=str(s['receipt'] / 'Temp'), TEMP=str(s['receipt'] / 'Temp'))
                project = _file(c, 'project')
                job = s['reservation'].launch(lambda: Job(args, project.parent, env), r)
                startup = int(c.get('startupAllowanceSeconds', 120))
                s.update(job=job, phase='running', since=time.monotonic(),
                         max_wait=e['seconds'] + startup + 35)
                s['uepid'] = job.pid
                rec = Job([_file(c, 'capturePython'), '-B', Path(__file__).with_name('map_ready_capture.py'),
                           _file(c, 'recorder'), str(job.pid), str(e['seconds']), r, e['map'], str(startup)],
                          r, base_env())
                s['recorder'] = rec
                s['st'].callback(rec.close)
                ret = {'state': 'started', 'instance': i, 'map': str(_file(c, 'map')),
                       'processPID': job.pid, 'userDir': str(r / 'user'),
                       'nativeMediaDir': str(r / 'av'), 'log': str(r / 'Trip.log'),
                       'ports': ports, 'gamePort': gp, 'argv': args}
                write(s['receipt'] / 'started.json', ret)
                return ret
            except BaseException:
                self._release(s, 'start_refused')
                raise

    def observe(self, i, t):
        with self.mx:
            if (i, t) in self.closed:
                return self.closed[(i, t)]
            s = self._get(i, t)
            self._poll(s)
            return self._snapshot(s)

    def _poll(self, s):
        if not s['job'] or s['phase'] != 'running':
            return
        rec = s.get('recorder')
        rc = s['job'].poll()
        cr = rec.poll() if rec else None
        if cr not in (None, 0):
            s['phase'] = 'failed'
            s['returncode'] = rc
            s.setdefault('mediaError', 'capture failed; no fallback')
            s['job'].close()
            s['job'] = None
            if rec:
                rec.close()
            return
        if rc is None and cr == 0:
            s.setdefault('normalCloseAt', time.monotonic())
            if time.monotonic() - s['normalCloseAt'] > 20:
                s.update(phase='failed', returncode=None, mediaError='UE did not close after scoped WM_CLOSE')
                s['job'].close()
                s['job'] = None
                return
        if rc is not None and cr is not None:
            s.update(phase='finished' if rc == 0 and cr == 0 else 'failed', returncode=rc)

    def _snapshot(self, s):
        r = s['run']
        ev = summary(r, s['uepid'], s['phase'] in ('finished', 'failed'))
        if s['phase'] in ('finished', 'failed') and 'picture' in ev:
            from scoped_audio import verify_audio
            window = None
            from scoped_capture import native_window
            try:
                timing = ev['cadence'] = native_window(r, ev['picture'], self.c['entry'])
                window = [timing['readyQpc100'], timing['lastQpc100']]
            except (OSError, KeyError, ValueError, TypeError) as exc:
                ev['mediaError'] = 'invalid native capture: ' + str(exc)[:160]
            ev['audio'] = verify_audio(r / 'av', self.c['audio'], ev['picture'], window)
        bad = s.get('mediaError') or ev.get('mediaError')
        state = s['phase']
        if state == 'finished':
            audio = ev.get('audio', {})
            if not bad and not audio.get('observed'):
                if (self.c['entry']['scope'] == 'window' and audio.get('physicalIntegrity') is True
                        and audio.get('nonSilent') is False):
                    state = 'silent_window'
                else:
                    bad = 'scoped audio not verified: ' + audio.get('reason', 'missing audio')
            if bad:
                state = 'evidence_error'
        mapped = (r / 'map-ready.json').is_file()
        recording = (r / 'av/native-clock.txt').is_file() and mapped and (r / 'capture-ready.json').is_file()
        stage = ('recorded' if (r / 'av/origin.json').is_file() else
                 'recording' if recording else
                 'waiting_first_render' if mapped else 'waiting_original_map')
        return {'state': state, 'evidenceError': bad, 'instance': s['id'], 'nativePID': s['uepid'],
                'returnCode': s.get('returncode'), 'evidence': ev, 'mapReady': mapped,
                'captureStage': stage, 'productVerdict': None}

    def _release(self, s, why):
        j = s['job']
        if j:
            self._poll(s)
            if s['phase'] == 'running':
                s['phase'] = 'interrupted'
            j.close()
            s['job'] = None
        try:
            result = self._snapshot(s)
            result.update(releaseReason=why, released=True)
            files = {}
            for n in ('Trip.log', 'map-ready.json', 'capture-armed.json', 'capture-ready.json',
                      'capture-gate-error.txt', 'av/samples.mjpg', 'av/delivered-video.csv',
                      'av/source-video.csv', 'av/native-clock.txt', 'av/qpc-utc.csv', 'av/origin.json',
                      'av/capture-error.txt', 'av/recorder.stderr',
                      *['av/' + self.c['audio'][k] for k in ('pcm', 'index')]):
                f = s['run'] / n
                if f.is_file() and f.resolve() == f:
                    files[n] = {'path': str(f), 'sha256': sha(f), 'bytes': f.stat().st_size}
            result['files'] = files
            write(s['receipt'] / 'release.json', result)
            self.closed[(s['id'], s['token'])] = result
            while len(self.closed) > 10:
                self.closed.pop(next(iter(self.closed)))
            return result
        finally:
            s['st'].close()
            self.s = None

    def release(self, i, t):
        with self.mx:
            if (i, t) in self.closed:
                return self.closed[(i, t)]
            return self._release(self._get(i, t), 'agent_release')

    def shutdown(self):
        with self.mx:
            if self.s:
                try:
                    self._release(self.s, 'provider_exit')
                except Exception:
                    pass

    def _watch(self):
        while True:
            time.sleep(1)
            with self.mx:
                s = self.s
                if not s:
                    continue
                self._poll(s)
                if time.monotonic() - s['since'] > s['max_wait'] + (30 if s['phase'] in ('finished', 'failed') else 0):
                    self._release(s, 'lease_deadline')
