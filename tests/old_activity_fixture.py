"""Run in a disposable directory containing only the four modules extracted from e03d97ca."""
import hashlib
import os

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from exchange import (Actor, FileRef, SessionRef, ExportProof, Inspection, Decision, sign_export,
                      sign_inspection)
from temporal.models import Plan, AgentRouting
from temporal.lifecycle import Lifecycle
from temporal.store import Store


def seed(dsn):
    store = Store(dsn)
    dest = dict(repository="art", file="copy.txt")
    src = dict(repository="art", file="draft.txt", version="a"*40)
    criterion = "One line"
    cp = dict(id="draft", goal="Write", criteria=[criterion], human=True, outputs=[dest],
              executionRequirement=dict(ability="writing",abilityLevel=1,file=[src]),
              validationRequirement=dict(ability="writing",abilityLevel=1,file=[dest]))
    plan = Plan.model_validate(dict(checkpoints=[cp]))
    store.register("template",plan)
    store.instantiate("template","demo","Original  文字",["art"])
    store.instantiate("template","unlinked","No explicit activity",["art"])
    store.create_activity("demo","brief","Discussion")
    store.create_activity("demo","other","Other")
    session = SessionRef(harness="test",scope="fixture",session="PRIVATE-IDENTITY")
    store.add_discussion_thread("demo","brief",dict(harness="test",scope="fixture",session="discussion-only"))
    route = AgentRouting(scheduler=session,work={"selection":"self"},validation={"selection":"self"})
    actor = Actor(selection="self",context=session)
    key = Ed25519PrivateKey.generate()  # ephemeral synthetic evidence only
    life = Lifecycle(store,{"fixture":(key.public_key(),["work","validation"])})
    for result in ("approved","human","pending","unlinked"):
        task = life.create("demo","draft",1,[],{},route,"brief" if result!="unlinked" else None)
        if result == "unlinked":
            continue
        tid = task["id"]
        data = b"synthetic only"
        exported = FileRef(**dest,version="b"*40)
        proof = sign_export(key,"fixture",life.request("demo",tid,"work"),exported,data,
                            source=FileRef.model_validate(dict(src,version="c"*40)))
        task = life.submit("demo",tid,[ExportProof.model_validate(proof)],actor)
        if result == "pending":
            continue
        request = life.request("demo",tid,"validation")
        observed = dict(ref=exported,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))
        receipt = Inspection.model_validate(sign_inspection(key,"fixture",request,[observed]))
        life.review("demo",tid,receipt,[Decision(criterion=criterion,passed=True,reason="Measured")],actor)
        if result == "approved":
            life.operator("demo",tid,task["history"][-1]["id"],True,"PRIVATE-OPERATOR-NOTE")
    store.revise("demo",1,Plan.model_validate(dict(checkpoints=[dict(cp,criteria=["Changed"])])))
    with store.transaction() as db:
        db.execute("UPDATE projects SET body = '  '||body||E'\\n' WHERE id='demo'")
        db.execute("ALTER TABLE tasks ALTER COLUMN ordinal RESTART WITH 80")


if __name__ == "__main__":
    seed(os.environ["FIXTURE_DSN"])
