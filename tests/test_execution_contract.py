"""Pure execution-contract tests; no project, live service, network or UI required."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp"))

from application.pipelines import type_registry
from Schema.execution import (
    DirectExecution, ExternalExecution, FrozenReference, FrozenUpstreamArtifact, ServiceExecution,
    WIRE, wire_schema,
)
from domain.tasks.execution_contract import TaskExecutionContext, validate_handoff, validate_receipt
from domain.tasks.transitions import APPROVED, DRAFT, PUBLISHED, RETURNED, SUBMITTED


def service(mode="external"):
    route = {"mode": mode}
    if mode == "external":
        route["executor"] = "orchestrator"
    return {"schema_version": 2, "record_type": "service_execution", "service_id": "chatgpt-image",
            "capability": "image_generation", "execution": route,
            "input_schema": {"type": "object", "properties": {"prompt": {"type": "string"}},
                             "required": ["prompt"], "additionalProperties": False}}


def anchor():
    return {"attempt_id": "H-" + "0" * 32, "project": "角色试制", "task_id": "T-" + "1" * 16,
            "pipeline": "metahuman", "deliverableId": "views", "service_id": "chatgpt-image",
            "capability": "image_generation"}


def request():
    return {"schema_version": 2, "record_type": "external_handoff", "anchor": anchor(),
            "prompt": "同一个角色分别制作带发型和无发型两版三视图。",
            "inputs": [{"kind":"reference","reference_id":"R-front","object_key":"a"*64}],
            "required_outputs": [{"artifact_type":"turnaround_pair","shape":"pair","coverage":"whole",
                                  "min_files":2,"max_files":2}]}


def result():
    return {"schema_version": 2, "record_type": "external_result", "anchor": anchor(),
            "outcome": "completed", "candidates": [
                {"artifact_type":"turnaround_pair","task_path":"Output/turnaround_pair/无毛发.png"},
                {"artifact_type":"turnaround_pair","task_path":"Output/turnaround_pair/带毛发.png"},
            ]}


class ExternalExecutionContractTest(unittest.TestCase):
    def setUp(self):
        self.paths = frozenset(c["task_path"] for c in result()["candidates"])
        self.node = {"id":"views", "editable":["image_source"], "exports":["turnaround_pair"]}
        self.ctx = TaskExecutionContext(
            project=anchor()["project"],
            task={"id":anchor()["task_id"],"pipeline":"metahuman","deliverableId":"views","state":DRAFT},
            delivery=self.node,
            service=ServiceExecution.model_validate(service()),
            artifact_types=type_registry([dict(self.node, pipelineId="metahuman", editable=["shared/image_source"])])["artifactTypes"],
            frozen_inputs=(FrozenReference.model_validate(request()["inputs"][0]),),
            staged_outputs=self.paths,
        )

    def test_wire_schema_matches_types_and_strict_versions(self):
        self.assertEqual(wire_schema(),json.loads((ROOT/"mcp/Schema/execution/v2.schema.json").read_text("utf-8")))
        for data in (service(),request(),result()):
            self.assertEqual(WIRE.validate_python(data).model_dump(mode="json",exclude_defaults=True),data)
            for version in (None, 1, True, "1"):
                with self.subTest(version=version), self.assertRaises(ValueError):
                    WIRE.validate_python({**data,"schema_version":version})

    def test_direct_route_and_external_executor_do_not_change_service_inputs(self):
        direct = WIRE.validate_python(service("direct"))
        external = WIRE.validate_python(service())
        self.assertIsInstance(direct.execution,DirectExecution)
        self.assertIsInstance(external.execution,ExternalExecution)
        self.assertEqual(direct.input_schema,external.input_schema)
        self.assertEqual(external.execution.executor,"orchestrator")
        with self.assertRaisesRegex(ValueError,"执行模式"):
            validate_handoff(request(),replace(self.ctx,service=direct))
        for field in ("endpoint","credential","api_key"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                data = service()
                data["execution"][field] = "not allowed"
                WIRE.validate_python(data)
        with self.assertRaises(ValueError):
            WIRE.validate_python({**service(),"capability":"orchestrator"})
        with self.assertRaises(ValueError):
            WIRE.validate_python({**service(),"execution":{"mode":"external"}})

    def test_saved_handoff_and_same_existing_task_are_required(self):
        persisted = validate_handoff(request(),self.ctx)
        before = dict(self.ctx.task)
        self.assertEqual(validate_receipt(result(),persisted,self.ctx).anchor,persisted.anchor)
        self.assertEqual(self.ctx.task,before)
        with self.assertRaises(ValueError):
            validate_receipt(result(),persisted.model_dump(),self.ctx)
        values = {"project":"其他项目","task_id":"T-"+"2"*16,"pipeline":"video","deliverableId":"model",
                  "service_id":"other","capability":"image_editing","attempt_id":"H-"+"9"*32}
        for key, value in values.items():
            with self.subTest(field=key):
                changed = {**anchor(),key:value}
                if key != "attempt_id":
                    with self.assertRaises(ValueError):
                        validate_handoff({**request(),"anchor":changed},self.ctx)
                with self.assertRaisesRegex(ValueError,"不属于"):
                    validate_receipt({**result(),"anchor":changed},persisted,self.ctx)

    def test_logical_project_ids_are_not_host_paths(self):
        for project in ("starcraft","角色"):
            data = {**request(),"anchor":{**anchor(),"project":project}}
            self.assertEqual(validate_handoff(data,replace(self.ctx,project=project)).anchor.project,project)
            with self.assertRaises(ValueError):
                validate_handoff(data,self.ctx)
        for project in ("../other","D:/private","https://example.invalid/x","CON","nano/../bad","a/b/c","nano/starcraft","video/角色"):
            with self.subTest(project=project), self.assertRaises(ValueError):
                WIRE.validate_python({**request(),"anchor":{**anchor(),"project":project}})

    def test_immutable_inputs_must_match_trusted_task_pins(self):
        pin = request()["inputs"][0]
        for changes in ({"object_key":"b"*64},{"reference_id":"R-other"},{"path":"D:/private/front.png"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_handoff({**request(),"inputs":[{**pin,**changes}]},self.ctx)
        upstream = {"kind":"upstream_artifact","producer_task_id":"T-"+"2"*16,
                    "artifact_type":"image_single","object_key":"c"*64}
        allowed = FrozenUpstreamArtifact.model_validate(upstream)
        self.assertEqual(validate_handoff({**request(),"inputs":[upstream]},replace(
            self.ctx,frozen_inputs=(allowed,))).inputs,(allowed,))

    def test_only_editable_tasks_and_no_audit_or_publication_right(self):
        saved = validate_handoff(request(),self.ctx)
        self.assertEqual(validate_handoff(request(),replace(self.ctx,task={**self.ctx.task,"state":RETURNED})),saved)
        for state in (SUBMITTED,APPROVED,PUBLISHED):
            ctx=replace(self.ctx,task={**self.ctx.task,"state":state})
            with self.assertRaisesRegex(ValueError,"可编辑"):
                validate_handoff(request(),ctx)
            with self.assertRaisesRegex(ValueError,"可编辑"):
                validate_receipt(result(),saved,ctx)
        for field in ("state","published","approved","submitted"):
            with self.assertRaises(ValueError):
                validate_receipt({**result(),field:True},saved,self.ctx)
        empty = replace(self.ctx,staged_outputs=())
        with self.assertRaisesRegex(ValueError,"已登记"):
            validate_receipt(result(),saved,empty)
        self.assertEqual(validate_receipt({**result(),"outcome":"failed","candidates":[]},saved,empty).candidates,())
        with self.assertRaisesRegex(ValueError,"仅成功"):
            validate_receipt({**result(),"outcome":"cancelled"},saved,self.ctx)

    def test_partial_attempt_is_not_whole_pair_or_deliverableId_completion(self):
        partial={**request()["required_outputs"][0],"coverage":"part","min_files":1,"max_files":1}
        saved=validate_handoff({**request(),"required_outputs":[partial]},self.ctx)
        self.assertEqual(len(validate_receipt({**result(),"candidates":result()["candidates"][:1]},
                                              saved,self.ctx).candidates),1)
        self.assertEqual(self.ctx.task["state"],DRAFT)
        with self.assertRaisesRegex(ValueError,"分段"):
            validate_receipt(result(),saved,self.ctx)
        with self.assertRaisesRegex(ValueError,"分段"):
            validate_handoff({**request(),"required_outputs":[{**partial,"max_files":3}]},self.ctx)

    def test_complete_outputs_follow_existing_shape_extension_and_path_guards(self):
        saved = validate_handoff(request(),self.ctx)
        with self.assertRaisesRegex(ValueError,"成对"):
            validate_receipt({**result(),"candidates":result()["candidates"][:1]},saved,self.ctx)
        for path in ("D:/x.png","Output/turnaround_pair/../x.png","Output/turnaround_pair/PRN.png",
                     "Output/image_single/x.png","Output/turnaround_pair/a.png:payload"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                WIRE.validate_python({**result(),"candidates":[
                    {"artifact_type":"turnaround_pair","task_path":path},result()["candidates"][1]]})
        wrong={"artifact_type":"turnaround_pair","task_path":"Output/turnaround_pair/plain.txt"}
        with self.assertRaisesRegex(ValueError,"扩展名"):
            validate_receipt({**result(),"candidates":[wrong,result()["candidates"][1]]},saved,
                             replace(self.ctx,staged_outputs={*self.paths,wrong["task_path"]}))
