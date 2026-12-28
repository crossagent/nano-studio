"""Parse the native, single-map/round lifecycle emitted by scoped standalone entries. No inference of a quality verdict."""
from datetime import datetime,timezone
import re
TARGETS={'gold':('/CausalStageGoldHeist/L_GoldHeist','challenge.gold-heist.v1'),'glass':('/CausalStageGlassBridge/Environment/L_GlassBridge','challenge.fracture-span.v1')}
MINORITY_MAP = '/CausalStageMinorityNight/Gameplay/L_MinorityNight'
MINORITY_STAGE = 'challenge.minority-night.v1'
MN_EVENT = r'^LogBlueprintUserMessages: \[([^\]]+)\] MN_(PASS_OPEN|MOVE_OPEN|LOCK|SEALED|FAULT)\b(.*)$'


def req(v,txt):
    if not v:raise ValueError(txt)


def _minority(all_, one, order, ident, world, leave):
    # Only the signed director emits these boundaries. Its seal follows successful ApplyResults.
    log = r'^LogTemp: Display: '
    guid = r'[A-Fa-f0-9]{32}'
    uuid = r'[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}'
    seconds = r'[0-9]+(?:\.[0-9]+)?'
    stage = one(log + r'STAGE_STARTED\b(.*)')
    req(re.fullmatch(fr' stage={re.escape(MINORITY_STAGE)} round={guid} cast=4(?: memory=[01] commentator=[01])?', stage[2][1]),
        'wrong Minority stage or cast')
    rid = ident[2][2].lower()
    events = all_(MN_EVENT)
    req([m[2] for _, _, m in events] == ['PASS_OPEN', 'MOVE_OPEN', 'LOCK'] * 3 + ['SEALED'],
        'incomplete, duplicated or conflicting Minority lifecycle')
    req(len({m[1] for _, _, m in events}) == 1 and re.fullmatch(r'BP_MNDirector_C_[0-9]+', events[0][2][1]),
        'wrong Minority director')
    order(ident, *events, leave)
    def fields(row, rx):
        m = re.fullmatch(rx, row[2][3])
        req(m, 'invalid Minority ' + row[2][2])
        return m
    score = r' score=A ([0-3]), B ([0-3]), C ([0-3]), D ([0-3])'
    used = {rid, '0'*32}
    points = [0]*4
    last_sample = -1
    for i in range(3):
        start, move, lock = events[3*i:3*i+3]
        prefix = f' n={i+1} window='
        window = fields(start, prefix + f'({guid})')[1].lower()
        req(window not in used, 'reused Minority window')
        used.add(window)
        prefix += '(?i:' + window + ')'
        elapsed = float(fields(move, prefix + fr' elapsed=({seconds})')[1])
        m = fields(lock, prefix + fr' mark=({seconds}) previous=({seconds}) sample=({seconds})'
                   + r' A=([0-3]) B=([0-3]) C=([0-3]) D=([0-3]) awardSeat=(-1|[0-3])' + score)
        mark, previous, sample = map(float, m.groups()[:3])
        req(last_sample < elapsed == mark <= previous < mark + 45 <= sample < float('inf'),
            'invalid Minority lock threshold')
        last_sample = sample
        masks = list(map(int, m.groups()[3:7]))
        # Masks 1 and 2 are exclusive zone choices; 0/3, a tie or unanimity awards no point.
        winner = next((masks.index(v) for v in (1, 2) if masks.count(v) == 1), -1) if set(masks) <= {1, 2} else -1
        if winner >= 0:
            points[winner] += 1
        req(int(m[8]) == winner and list(map(int, m.groups()[8:])) == points, 'contradictory Minority lock score')
    sealed = events[-1]
    m = fields(sealed, fr' receipt=({guid})' + score)
    req(m[1].lower() not in used and list(map(int, m.groups()[1:])) == points, 'wrong Minority receipt or final score')

    # Derive the four stable seat/session pairs from this world's actual runtime opens.
    prefix = log + r'CAUSAL_STAGE_AGENT_'
    identity = fr' game_round_id=({uuid}) agent_id=([^\s=]+) agent_session_id=({uuid}) attempt=([1-9][0-9]*) '
    groups = []
    for marker, tail in [('CONNECTION_OPENING', 'monotonic_seconds=' + seconds),
                         ('SESSION_END', 'result=confirmed reason=session_ended'),
                         ('CONNECTION_CLOSED', 'kind=session_ended reason=session_ended')]:
        rows = all_(prefix + marker + r'\b(.*)')
        group = {}
        for row in rows:
            m = re.fullmatch(identity + tail, row[2][1])
            req(m and m[1].replace('-', '').lower() == rid and int(m[3].replace('-', ''), 16) != 0,
                'wrong Minority round or session')
            group[m[2], m[3].lower(), m[4]] = row
        req(len(rows) == len({k[0] for k in group}) == len({k[1] for k in group}) == 4,
            'missing or duplicated Minority seat')
        groups.append(group)
    opens, ends, closes = groups
    req(opens.keys() == ends.keys() == closes.keys(), 'Minority seats or sessions changed')
    drain = one(log + r'CAUSAL_STAGE_ROUND_COGNITION_PROXIES_RELEASED\b(.*)')
    m = re.fullmatch(fr' game_round_id=({uuid}) proposed=(\d+) terminal=(\d+)', drain[2][1])
    req(m and m[1].replace('-', '').lower() == rid and int(m[2]) == int(m[3]), 'incomplete Minority release')
    for k in opens:
        order(world, opens[k], sealed, ends[k], closes[k], drain, leave)
    return events[0], sealed, drain


def _minority_travel(lines, loads, worlds, complete, drain, leave):
    # Match every raw navigation marker, not just rows with a usable timestamp and destination.
    marker = re.compile(r'(?:^|\])(?:LogLoad: LoadMap:|LogWorld: Bringing World\b|LogGlobalStatus: UEngine::LoadMap Load map complete\b)')
    indices = [i for i, line in enumerate(lines) if marker.search(line)]
    req(len(loads) == len(worlds) == len(complete), 'incomplete Minority travel')
    trips = list(zip(loads, worlds, complete))
    rows = [row for trip in trips for row in trip]
    req([row[0] for row in rows] == indices, 'missing, unstamped or disordered Minority travel')
    # The broad inventory above must not turn a matching prefix into a complete UE record.
    package = re.escape(MINORITY_MAP)
    obj = re.escape(MINORITY_MAP + '.' + MINORITY_MAP.rsplit('/', 1)[-1])
    world_record = (rf'LogWorld: Bringing World {obj} up for play'
                    r'(?: \(max tick rate -?[0-9]+\) at ([0-9]{4}(?:\.[0-9]{2}){2}-[0-9]{2}(?:\.[0-9]{2}){2}))?')
    for load, world, done in trips:
        match = re.fullmatch(world_record, world[2].string)
        req(match and re.fullmatch(rf'LogLoad: LoadMap: {package}(?:\?[^?\s#]+)*', load[2].string)
            and done[2].string == 'LogGlobalStatus: UEngine::LoadMap Load map complete ' + MINORITY_MAP,
            'invalid or different Minority navigation record')
        if match[1]:
            datetime.strptime(match[1], '%Y.%m.%d-%H.%M.%S')  # World.cpp prints local time; never use it as UTC.
    # A later trip must be entirely after release and before exit, in both orders.
    if len(trips) > 1:
        bounds = [drain, *rows[3:], leave]
        req(all(a[0] < b[0] and a[1] < b[1] for a, b in zip(bounds, bounds[1:])),
            'Minority travel overlaps release, another trip or exit')


def timeline(lines,kind,instance,argv=None,scope=None):
    if kind=='native':
        req(argv and argv[3:5]==['-game','-d3d12'],'expected ordinary UE entry')
        target=argv[2]
    else:target,stage=TARGETS[kind]
    stamped=[]
    for i,l in enumerate(lines):
        m=re.match(r'\[(\d{4}\.\d\d\.\d\d-\d\d\.\d\d\.\d\d:\d{3})\]\[\s*\d+\](.*)',l)
        if m:stamped.append((i,datetime.strptime(m[1],'%Y.%m.%d-%H.%M.%S:%f').replace(tzinfo=timezone.utc).timestamp(),m[2]))
    def all_(rx):
        r=re.compile(rx);return [(i,t,m) for i,t,l in stamped if (m:=r.search(l))]
    def one(rx):
        a=all_(rx);req(len(a)==1,'missing or duplicated native event: '+rx[:48]);return a[0]
    def order(*rows):
        req(all(a[0]<b[0] and a[1]<=b[1] for a,b in zip(rows,rows[1:])),'native events out of order')
    command=[l for l in lines if 'LogInit: Command Line:' in l]
    req(len(command)==1 and re.findall(r'(?:^|[\s"])-CausalStageValidationRun=([a-f0-9]{32})(?=$|[\s"])',command[0])==[instance],'unbound command-line instance')
    req(any('Chosen D3D12 Adapter Id' in l for l in lines),'no D3D12 adapter')
    req(not any('Fatal error:' in l or 'CAUSAL_STAGE_INTEGRATION_FAILED:' in l for l in lines),'technical native failure')
    if kind=='native':
        actual=command[0].split('LogInit: Command Line:',1)[1].replace('"','').strip()
        req(actual==' '.join(argv[2:]),'UE command differs from the frozen ordinary entry')
        # A natural travel after the initial load is visible in the raw log and is for the Agent to review.
        leave=one(r'LogExit: Exiting\.')
        loads=all_(r'LogLoad: LoadMap: (\S+)')
        worlds=all_(r'LogWorld: Bringing World (\S+) up for play')
        complete=all_(r'LogGlobalStatus: UEngine::LoadMap Load map complete (\S+)')
        req(loads and worlds and complete and loads[0][2][1].split('?',1)[0]==target
            and worlds[0][2][1]==target+'.'+target.rsplit('/',1)[-1] and complete[0][2][1]==target
            and all(row[0]>complete[0][0] for row in loads[1:]+worlds[1:]),'wrong initial map or world')
        order(loads[0],worlds[0],complete[0],leave)
        result=dict(instance=instance,map=target,loadUtc=loads[0][1],loadedUtc=complete[0][1],exitUtc=leave[1])
        # Take event times only from the engine log. Never substitute load, WM_CLOSE or recorder timeout.
        log=r'^LogTemp: Display: '
        if scope=='window':
            seals=all_(log+r'LOBBY_CAST_SEALED\b')
            if seals:
                req(len(seals)==1,'ambiguous native window end')
                order(complete[0],seals[0],leave)
                result['windowEndUtc']=seals[0][1]
            return result
        req(scope=='round' and not all_(log+r'(?:STOCK_REVIEW|CAUSAL_STAGE_INTEGRATION_\w+)\b'),
            'missing ordinary round scope or controlled run')
        ident=one(log+r'STAGE_STARTED stage=(\S+) round=([a-fA-F0-9]{32})\b')
        rid=ident[2][2].lower()
        req(rid!='0'*32,'missing round identity')
        minority = target == MINORITY_MAP
        req(minority == (ident[2][1] == MINORITY_STAGE) and (minority or not all_(MN_EVENT)),
            'Minority evidence outside its map or stage')
        if minority:
            req(not all_(log+r'(?:STOCK_\w+|CAUSAL_STAGE_AGENT_AUTONOMY_POLICY phase=round\.)')
                and not any(arg.lower().startswith(('-audience', '-execcmds', '-causalstageintegration')) for arg in argv),
                'foreign policy or controlled Minority round')
            first,final,drain = _minority(all_,one,order,ident,worlds[0],leave)
            _minority_travel(lines,loads,worlds,complete,drain,leave)
        elif all_(log+r'STOCK_\w+'):
            # STOCK_START assembles the world. STOCK_OPENING is the first action, before STOCK_READY.
            born=one(log+r'STOCK_START round=([a-fA-F0-9]{32})\b')
            first=one(log+r'STOCK_OPENING\b')
            final=one(log+r'STOCK_FINAL round=([a-fA-F0-9]{32})\b')
            req(born[2][1].lower()==rid==final[2][1].lower(),'events span different rounds')
            order(worlds[0],born,first)
        else:
            policy=log+r'CAUSAL_STAGE_AGENT_AUTONOMY_POLICY phase=round\.'
            first=one(policy+r'running enabled=1\b')
            final=one(policy+r'completed enabled=0\b')
            req(not all_(policy+r'failed\b'),'failed native round')
        order(worlds[0],ident,first,final,leave)
        order(complete[0],first)
        result.update(roundId=rid,stage=ident[2][1],firstUtc=first[1],programmeEndUtc=final[1])
        return result
    # Identify the entire authoritative event family before inspecting its values. A second
    # malformed/conflicting event must never disappear merely because its values did not match.
    def fact(marker,body):
        i,t,m=one(r'\b'+re.escape(marker)+r'(?=\s|$)(.*)')
        value=re.fullmatch(body,m[1].strip());req(value is not None,'invalid '+marker)
        return i,t,value
    load=fact('LogLoad: LoadMap:',r'(\S+)(?:\s.*)?')
    world=fact('LogWorld: Bringing World',r'(\S+) up for play(?:\s.*)?')
    loaded=fact('LogGlobalStatus: UEngine::LoadMap Load map complete',r'(\S+)(?:\s.*)?')
    leave=one(r'LogExit: Exiting\.')
    req(load[2][1].split('?',1)[0]==target and world[2][1]==target+'.'+target.rsplit('/',1)[-1]
        and loaded[2][1]==target,'wrong bound map/world/object')
    order(load,world,loaded,leave)
    ident=fact('STAGE_STARTED',r'stage=(\S+) round=([a-fA-F0-9]{32}) cast=(\d+)(?:\s.*)?')
    req(ident[2][1]==stage and ident[2][2]!='0'*32 and ident[2][3]=='4','different stage or invalid round/roster')
    rid=ident[2][2].lower()
    if kind=='gold':
        req(not all_(r'\bCAUSAL_STAGE_AGENT_AUTONOMY_POLICY\s+phase=round\.(?:running|failed|completed)\b'),'wrong programme policy in stock world')
        born=fact('STOCK_START',r'round=([0-9A-Fa-f]{32}) agents=4 bars=24(?:\s.*)?')
        first=fact('STOCK_OPENING',r'remaining=\d+(?:\.\d+)?(?:\s.*)?')
        ready=fact('STOCK_READY',r'remaining=\d+(?:\.\d+)?(?:\s.*)?')
        final=fact('STOCK_FINAL',r'round=([0-9A-Fa-f]{32})(?:\s.*)?')
        # This is a final checker result immediately followed by RequestExitWithStatus, not progress.
        end=fact('STOCK_REVIEW',r'complete=1')
        req(born[2][1].lower()==rid==final[2][1].lower(),'stock events span different rounds')
        order(world,born,first,ready,final,end,leave);order(world,ident,first);order(loaded,first)
        outcome='inventory_sealed'
    else:
        req(not all_(r'\bSTOCK_(?:START|OPENING|READY|FINAL|REVIEW)\b'),'stock lifecycle in glass world')
        phases=[];expected={'waiting':(0,0),'countdown':(1,0),'running':(2,1),'completed':(3,0),'closed':(4,0)}
        for i,t,m in all_(r'\bCAUSAL_STAGE_AGENT_AUTONOMY_POLICY\b(.*)'):
            ev=re.fullmatch(r'phase=round\.(\w+) enabled=(0|1) agents=(\d+)(?: owner=ue)?',m[1].strip())
            req(ev and ev[1] in expected and ev[3]=='4' and int(ev[2])==expected[ev[1]][1],'foreign or contradictory round policy')
            req(i>ident[0] and i<leave[0] and (not phases or phases[-1][0]<expected[ev[1]][0]),'duplicated or reversed round phase')
            phases.append((expected[ev[1]][0],(i,t,ev)))
        records=dict(phases);req(2 in records and 3 in records,'missing running or successful terminal policy')
        for (_,a),(_,b) in zip(phases,phases[1:]):order(a,b)
        first,final=records[2],records[3]
        end=fact('CAUSAL_STAGE_INTEGRATION_SUCCEEDED:',r'scenario=success proposed=\d+ terminal=\d+(?:\s.*)?')
        order(world,ident,first,final,end,leave);order(loaded,first)
        outcome='completed'
    return dict(roundId=rid,stage=stage,map=target,instance=instance,firstUtc=first[1],terminalUtc=final[1],programmeEndUtc=end[1],exitUtc=leave[1],state=outcome)
