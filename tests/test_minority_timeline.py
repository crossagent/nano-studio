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

    def test_no_cross_map_or_fixture_fallback(self):
        self.argv[2] = '/Other/L_MinorityNight'
        with self.assertRaises(ValueError):
            self.parse([l.replace(self.map, self.argv[2]) for l in self.lines])
        self.argv[2] = self.map
        self.argv.append('-AudienceProvider=fixture')
        with self.assertRaises(ValueError):
            self.parse([self.lines[0]+' -AudienceProvider=fixture', *self.lines[1:]])
