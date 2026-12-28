"""Generic UE5 engine lifecycle parser. No game-specific rules or verdicts."""
from datetime import datetime, timezone
import re


def req(v, txt):
    if not v:
        raise ValueError(txt)


def timeline(lines, instance, argv=None, markers=None):
    stamped = []
    for i, line in enumerate(lines):
        m = re.match(r'\[(\d{4}\.\d\d\.\d\d-\d\d\.\d\d\.\d\d:\d{3})\]\[\s*\d+\](.*)', line)
        if m:
            stamped.append((i, datetime.strptime(m[1], '%Y.%m.%d-%H.%M.%S:%f').replace(tzinfo=timezone.utc).timestamp(), m[2]))

    def all_(rx):
        r = re.compile(rx)
        return [(i, t, m) for i, t, text in stamped if (m := r.search(text))]

    def one(rx):
        hits = all_(rx)
        req(len(hits) == 1, 'missing or duplicated UE event: ' + rx[:48])
        return hits[0]

    def order(*rows):
        req(all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(rows, rows[1:])), 'UE events out of order')

    command = [line for line in lines if 'LogInit: Command Line:' in line]
    req(len(command) == 1, 'missing or duplicated UE command line')
    if argv is not None:
        req(argv[3:5] == ['-game', '-d3d12'], 'expected ordinary UE -game -d3d12 entry')
        target = argv[2]
        actual = command[0].split('LogInit: Command Line:', 1)[1].replace('"', '').strip()
        req(actual == ' '.join(argv[2:]), 'UE command differs from launch arguments')
    else:
        target = None
    req(any('Chosen D3D12 Adapter Id' in line for line in lines), 'no D3D12 adapter')
    req(not any('Fatal error:' in line for line in lines), 'UE fatal error')

    leave = one(r'LogExit: Exiting\.')
    loads = all_(r'LogLoad: LoadMap: (\S+)')
    worlds = all_(r'LogWorld: Bringing World (\S+) up for play')
    complete = all_(r'LogGlobalStatus: UEngine::LoadMap Load map complete (\S+)')
    req(loads and worlds and complete, 'missing UE map load lifecycle')
    if target is None:
        target = loads[0][2][1].split('?', 1)[0]
    req(loads[0][2][1].split('?', 1)[0] == target
        and worlds[0][2][1] == target + '.' + target.rsplit('/', 1)[-1]
        and complete[0][2][1] == target
        and all(row[0] > complete[0][0] for row in loads[1:] + worlds[1:]),
        'wrong initial map or world')
    order(loads[0], worlds[0], complete[0], leave)
    result = dict(instance=instance, map=target, loadUtc=loads[0][1], loadedUtc=complete[0][1], exitUtc=leave[1])

    if markers:
        if 'start' in markers and 'end' in markers:
            start = one(markers['start'])
            end = one(markers['end'])
            order(complete[0], start, end, leave)
            result.update(firstUtc=start[1], programmeEndUtc=end[1])
        elif 'windowEnd' in markers:
            ends = all_(markers['windowEnd'])
            if ends:
                req(len(ends) == 1, 'ambiguous window end marker')
                order(complete[0], ends[0], leave)
                result['windowEndUtc'] = ends[0][1]
    return result
