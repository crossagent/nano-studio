"""Synthetic facts only; no game binary, grant, historical log or service."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops/providers/ue/r5"))
import round_timeline as driver


class Minority(unittest.TestCase):
    def setUp(self):
        self.sid = 'f'*32
        self.rid = UUID(int=100)
        self.argv = ['editor', 'project', driver.MINORITY_MAP, '-game', '-d3d12', '-CausalStageValidationRun='+self.sid]
        self.map = driver.MINORITY_MAP
        self.lines = ['LogInit: Command Line: '+' '.join(self.argv[2:]), 'Chosen D3D12 Adapter Id']
        def emit(clock, event):
            t = datetime(2025, 1, 1) + timedelta(seconds=clock)
            self.lines.append(f"[{t:%Y.%m.%d-%H.%M.%S}:000][ 12]{event}")
        core = 'LogTemp: Display: '
        bp = 'LogBlueprintUserMessages: [BP_MNDirector_C_7] MN_'
        emit(0, 'LogLoad: LoadMap: '+self.map)
        emit(1, f'LogWorld: Bringing World {self.map}.L_MinorityNight up for play')
        emit(2, core+f'STAGE_STARTED stage={driver.MINORITY_STAGE} round={self.rid.hex} cast=4 memory=1 commentator=0')
        emit(3, 'LogGlobalStatus: UEngine::LoadMap Load map complete '+self.map)
        keys = [f' game_round_id={self.rid} agent_id=test.seat.{j} agent_session_id={UUID(int=200+j)} attempt=1 ' for j in range(4)]
        for k in keys:
            emit(4, core+'CAUSAL_STAGE_AGENT_CONNECTION_OPENING'+k+'monotonic_seconds=900.5')
        for i, (occupancy, award, scores) in enumerate([
            ('A=1 B=2 C=2 D=2', 0, 'A 1, B 0, C 0, D 0'),
            ('A=1 B=1 C=2 D=2', -1, 'A 1, B 0, C 0, D 0'),
            ('A=1 B=1 C=2 D=3', -1, 'A 1, B 0, C 0, D 0'),
        ]):
            n, mark = i+1, 10+60*i
            window = f' n={n} window={UUID(int=n).hex}'
            emit(mark-4, bp+'PASS_OPEN'+window)
            emit(mark, bp+'MOVE_OPEN'+window+f' elapsed={mark}')
            emit(mark+45, bp+'LOCK'+window+f' mark={mark} previous={mark+44}.99 sample={mark+45} '
                 +occupancy+f' awardSeat={award} score='+scores)
        emit(176, bp+'SEALED receipt='+UUID(int=4).hex+' score='+scores)
        for k in reversed(keys):
            emit(177, core+'CAUSAL_STAGE_AGENT_SESSION_END'+k+'result=confirmed reason=session_ended')
            emit(177, core+'CAUSAL_STAGE_AGENT_CONNECTION_CLOSED'+k+'kind=session_ended reason=session_ended')
        emit(178, core+f'CAUSAL_STAGE_ROUND_COGNITION_PROXIES_RELEASED game_round_id={self.rid} proposed=9 terminal=9')
        emit(180, 'LogExit: Exiting.')

    def parse(self, lines):
        return driver.timeline(lines, 'native', self.sid, self.argv, 'round')

    def test_round_bounds_are_first_pass_and_seal_not_drain(self):
        result = self.parse(self.lines)
        self.assertEqual((result['stage'], result['roundId']), (driver.MINORITY_STAGE, self.rid.hex))
        self.assertEqual((result['firstUtc']-result['loadUtc'], result['programmeEndUtc']-result['loadUtc']), (6, 176))
        self.assertNotIn('gameplayVerdict', result)

    def test_reject_missing_duplicate_or_reordered(self):
        for i in range(4, len(self.lines)-1):
            for label, lines in [('missing', self.lines[:i]+self.lines[i+1:]),
                                 ('duplicate', self.lines[:i]+[self.lines[i]]+self.lines[i:])]:
                with self.subTest(i=i, label=label), self.assertRaises(ValueError):
                    self.parse(lines)
        start = next(i for i,l in enumerate(self.lines) if 'MN_PASS_OPEN' in l)
        seal = next(i for i,l in enumerate(self.lines) if 'MN_SEALED' in l)
        with self.assertRaises(ValueError):
            self.parse(self.lines[:start+3]+self.lines[seal:])
        rev = self.lines.copy()
        rev[start], rev[start+1] = rev[start+1], rev[start]
        with self.assertRaises(ValueError):
            self.parse(rev)

    def test_reject_conflicts(self):
        changes = [
            ('STAGE_STARTED', driver.MINORITY_STAGE, 'other'), ('STAGE_STARTED', 'cast=4', 'cast=3'),
            ('MN_MOVE_OPEN n=2', UUID(int=2).hex, UUID(int=1).hex), ('MN_PASS_OPEN n=1', 'n=1', 'n=3'),
            ('MN_LOCK n=1', 'A=1', 'A=3'), ('MN_LOCK n=1', 'awardSeat=0', 'awardSeat=1'),
            ('MN_LOCK n=3', 'A 1', 'A 2'), ('MN_LOCK n=1', 'mark=10', 'mark=9'),
            ('MN_LOCK n=1', 'previous=54.99', 'previous=55'), ('MN_LOCK n=1', 'sample=55', 'sample=54.99'),
            ('MN_MOVE_OPEN n=1', '_C_7', '_C_8'), ('MN_SEALED', 'A 1', 'A 0'),
            ('MN_SEALED', UUID(int=4).hex, '0'*32), ('MN_SEALED', 'score=', 'score=broken'),
            ('SESSION_END', 'result=confirmed', 'result=incomplete'), ('SESSION_END', str(self.rid), str(UUID(int=999))),
            ('SESSION_END', 'test.seat.3', 'test.seat.2'), ('SESSION_END', str(UUID(int=203)), str(UUID(int=204))),
            ('CONNECTION_CLOSED', 'attempt=1', 'attempt=2'), ('PROXIES_RELEASED', 'terminal=9', 'terminal=8'),
        ]
        for tag, old, new in changes:
            bad = self.lines.copy()
            i = next(i for i,l in enumerate(bad) if tag in l and old in l)
            bad[i] = bad[i].replace(old, new)
            with self.subTest(tag=tag, new=new), self.assertRaises(ValueError):
                self.parse(bad)
        for event in ('LogTemp: Display: STOCK_START', 'LogTemp: Display: STAGE_STARTED malformed',
                      'LogTemp: Display: CAUSAL_STAGE_AGENT_AUTONOMY_POLICY phase=round.completed enabled=0',
                      'LogBlueprintUserMessages: [BP_MNDirector_C_7] MN_FAULT reason=test',
                      'LogBlueprintUserMessages: [BP_MNDirector_C_7] MN_SEALED invalid',
                      'LogLoad: LoadMap: /Other'):
            with self.subTest(event=event), self.assertRaises(ValueError):
                self.parse(self.lines[:12]+['[2025.01.01-00.00.11:000][ 12]'+event]+self.lines[12:])

    def test_reload_requires_a_complete_same_world_trip_after_drain_before_exit(self):
        def row(stamp, msg):
            return f'[2025.01.01-{stamp}][ 12]{msg}'
        messages = ['LogLoad: LoadMap: '+self.map+'?Name=Player',
                    f'LogWorld: Bringing World {self.map}.L_MinorityNight up for play',
                    'LogGlobalStatus: UEngine::LoadMap Load map complete '+self.map]
        times = ['00.02.58:100', '00.02.58:200', '00.02.58:300']
        def trip(stamps=times, msgs=messages):
            return list(map(row, stamps, msgs))
        def insert(extra, i=-1):
            return self.lines[:i]+extra+self.lines[i:]
        valid = trip()
        second = trip(['00.02.59:100', '00.02.59:200', '00.02.59:300'])
        expected = self.parse(self.lines)
        self.assertEqual(self.parse(insert(valid+second)), expected)
        # Release is at 02:58 and exit at 03:00. File order alone cannot date navigation.
        cases = {
            'late load stamped at first lock': [row('00.00.55:000', 'LogLoad: LoadMap: /Other')],
            'complete trip with first-lock UTC': trip(['00.00.55:000', *times[1:]]),
            'release timestamp collision': trip(['00.02.58:000', *times[1:]]),
            'world timestamp moves backwards': trip([times[0], '00.02.58:050', times[2]]),
            'completion timestamp moves backwards': trip([*times[:2], '00.02.58:150']),
            'next load clock predates prior completion': valid+trip(['00.02.58:250', '00.02.59:200', '00.02.59:300']),
            'completion timestamp at exit': trip([*times[:2], '00.03.00:000']),
            'completion timestamp after exit': trip([*times[:2], '00.03.00:100']),
            'foreign trip': trip(msgs=[m.replace(self.map, '/Other/L_MinorityNight') for m in messages]),
            'world first': trip(msgs=[messages[1], messages[0], messages[2]]),
            'world after completion': trip(msgs=[messages[0], messages[2], messages[1]]),
            'two interleaved trips': valid[:1]+second+valid[1:],
        }
        for j in range(3):
            cases[f'missing record {j}'] = valid[:j]+valid[j+1:]
            cases[f'foreign destination {j}'] = trip(msgs=[m.replace(self.map, '/Other/L_MinorityNight') if i==j else m
                                                           for i,m in enumerate(messages)])
            cases[f'additional unstamped record {j}'] = valid+[messages[j]]
        for why, rows in cases.items():
            with self.subTest(why=why), self.assertRaises(ValueError):
                self.parse(insert(rows))
        # Correct clocks cannot rescue rows placed on the wrong side of the drain or exit.
        for lines in (insert(valid, -2), self.lines+valid):
            with self.assertRaises(ValueError):
                self.parse(lines)

    def test_full_navigation_records_not_matching_prefixes(self):
        # The optional suffix is UE's local display clock, not the authoritative UTC prefix.
        suffix = ' (max tick rate 0) at 2025.01.01-08.02.58'
        indices = [2, 3, 5]  # initial load, world, complete
        extra = [self.lines[i].replace(self.lines[i].split(']')[0], f'[2025.01.01-00.02.58:{ms}')
                 for i, ms in zip(indices, ('100', '200', '300'))]
        extra[0] += '?Name=Player'
        extra[1] += suffix
        self.assertEqual(self.parse(self.lines[:-1]+extra+self.lines[-1:]), self.parse(self.lines))
        for where in ('initial', 'after release'):
            for record, ending in [(1, 'back'), (1, ' trailing'), (1, suffix+' trailing'),
                                   (1, ' (max tick rate 0)'), (1, suffix.replace('01.01', '02.30')),
                                   (0, ' trailing'), (0, '?'), (0, '?Name=Player trailing'), (2, ' trailing')]:
                with self.subTest(where=where, record=record, ending=ending), self.assertRaises(ValueError):
                    if where == 'initial':
                        lines = self.lines.copy()
                        lines[indices[record]] += ending
                    else:
                        tail = extra.copy()
                        tail[record] = tail[record].removesuffix(suffix) + ending
                        lines = self.lines[:-1]+tail+self.lines[-1:]
                    self.parse(lines)

    def test_no_cross_map_or_fixture_fallback(self):
        self.argv[2] = '/Other/L_MinorityNight'
        with self.assertRaises(ValueError):
            self.parse([l.replace(self.map, self.argv[2]) for l in self.lines])
        self.argv[2] = self.map
        self.argv.append('-AudienceProvider=fixture')
        with self.assertRaises(ValueError):
            self.parse([self.lines[0]+' -AudienceProvider=fixture', *self.lines[1:]])
