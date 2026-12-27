"""The planner can validate membership, never resolve or reconstruct a native conversation."""
from concurrent.futures import ThreadPoolExecutor
import unittest
import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_temporal import Plan, Store, checkpoint, ROSTER, bindings
from pg_fixture import isolated_dsn
from temporal.lifecycle import Lifecycle
from exchange import SessionRef


class HandoffPlanner(unittest.TestCase):
    def test_pin_only_explicit_activity_threads_without_reading_conversations(self):
        store = Store(self.enterContext(isolated_dsn()))
        im = SessionRef(harness="IM", scope="team", session="19:discussion@thread")
        scheduler = SessionRef(harness="codex", scope="demo", session="native-scheduler")
        unknown = im.model_copy(update={"scope": "other-team"})
        store.start("p", "Synthetic", ROSTER)
        for activity in ("design", "release"):
            store.create_activity("p", activity, "Align " + activity)
            store.add_discussion_thread("p", activity, im)
        store.start("other", "Separate synthetic project", ROSTER)
        store.create_activity("other", "design", "Different project")
        store.add_discussion_thread("other", "design", unknown)
        store.add_discussion_thread("p", "release", unknown)
        key = Ed25519PrivateKey.generate().public_key()
        flow = Lifecycle(store, {}, {"worker": (key, ["work"], "antigravity", "review-lab")})
        store.start_plan("p","design","main",Plan(checkpoints=[checkpoint()]))
        def create(external=True):
            task = flow.create("p","main","draft",1,bindings(),{},{"work":"worker"} if external else {})["id"]
            flow.request("p",task,"work",scheduler)
            return task
        task = create()
        store.add_discussion_thread("p", "design", scheduler)
        direct="Only deliver the note."
        digest=hashlib.sha256(direct.encode()).hexdigest()
        before = store.get("p")
        with self.assertRaisesRegex(ValueError, "not in the selected Activity"):
            flow.prepare_handoff("p", task, "work", "design", digest, [unknown])
        for invalid in ([im,im],):
            with self.assertRaises(ValueError):
                flow.prepare_handoff("p", task, "work", "design", digest, invalid)
        with self.assertRaises(ValueError):
            flow.prepare_handoff("p", task, "work", "design", direct)
        self.assertEqual(store.get("p"), before)

        # Competing handoffs cannot substitute another thread for the same attempt.
        def prepare(ctx):
            try:
                return flow.prepare_handoff("p", task, "work", "design", digest, [ctx])
            except ValueError as error:
                self.assertIn("frozen", str(error))
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(prepare, [im, scheduler]))
        winner, = filter(None, results)
        selected = SessionRef.model_validate(winner["handoff"]["threads"][0])
        self.assertEqual(winner, flow.prepare_handoff("p", task, "work", "design", digest, [selected]))
        self.assertEqual(winner["request"], flow.request("p", task, "work").model_dump())
        self.assertEqual(store.get("p")["activities"], before["activities"])
        self.assertEqual(set(winner), {"request","handoff"})
        self.assertEqual(set(winner["handoff"]), {"threads","requestDigest","contextDigest"})

        mine_id = create(False)
        with self.assertRaisesRegex(ValueError, "Self uses the current thread"):
            flow.prepare_handoff("p", mine_id, "work", "design", digest, [im])


        direct_only = create()
        prepared=flow.prepare_handoff("p",direct_only,"work","design",digest)
        self.assertEqual(prepared["handoff"]["threads"],[])
        self.assertEqual(prepared["handoff"]["requestDigest"],flow.request("p",direct_only,"work").digest())
        with self.assertRaisesRegex(ValueError,"frozen"):
            flow.prepare_handoff("p",direct_only,"work","design","b"*64)
        self.assertNotIn(direct,str(store.get("p")))

        # Identical selected refs in another Activity are not the same provenance.
        other = create()
        flow.prepare_handoff("p", other, "work", "design", digest, [im])
        with self.assertRaisesRegex(ValueError, "different Activity"):
            flow.prepare_handoff("p", other, "work", "release", digest, [im])
        self.assertEqual(store.get("p")["activities"],before["activities"])
        self.assertNotIn("thread",store.get("p")["tasks"][0])
        changed = Lifecycle(store, {}, {"worker":(key,["work"],"antigravity","other-tenant")})
        with self.assertRaisesRegex(ValueError,"namespace changed"):
            changed.prepare_handoff("p",task,"work","design",digest,[selected])
