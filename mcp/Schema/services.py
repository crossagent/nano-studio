"""Closed definitions for service configuration. Secrets travel only in the encrypted form."""
from functools import cache
from typing import Annotated, Literal

from pydantic import Field, JsonValue, StringConstraints, TypeAdapter, ValidationError

from .common import Contract

Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,79}$")]
Label = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r"\S")]
RequestId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
PlanDigest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Cents = Annotated[int, Field(strict=True, ge=1, le=100000)]
Action = Literal["credential", "resource", "endpoint", "service", "enable", "disable",
                 "remove_service", "remove_endpoint", "remove_credential", "remove_resource"]


class CredentialForm(Contract):
    """Only identifiers belong in workbench_open. The user supplies the value in the App."""
    credential: Key
    endpoint: Key


class LocalCredential(Contract):
    name: Label
    kind: Literal["dpapi"]


class EnvironmentCredential(Contract):
    name: Label
    kind: Literal["env"]
    ref: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,511}$")]


class ResourceDefinition(Contract):
    name: Label
    mode: Literal["dedicated", "shared"]
    capacity: Annotated[int, Field(strict=True, ge=1, le=64)]


class AgentEndpoint(Contract):
    name: Label
    kind: Literal["agent"]


class NetworkEndpoint(Contract):
    name: Label
    kind: Literal["api", "mcp_http"]
    resource: Key = Field(default_factory=str)
    maxConcurrent: Annotated[int, Field(strict=True, ge=1, le=64)] = 1
    address: Annotated[str, StringConstraints(pattern=r"^https?://[^\s\\?#@]+$", max_length=512)]
    credential: Key = Field(default_factory=str, description="凭证 ID，省略时不指定。严禁填写密钥。")


class ProgramEndpoint(Contract):
    name: Label
    kind: Literal["cli", "mcp_stdio"]
    resource: Key = Field(default_factory=str)
    address: Label
    maxSessions: Annotated[int, Field(strict=True, ge=1, le=2)] = 1


class ServiceDefinition(Contract):
    name: Label
    endpoint: Key
    capability: Label


class AgentService(ServiceDefinition):
    """外部 Agent 按能力绑定，不提供执行参数。"""


class OperationService(ServiceDefinition):
    """通用服务声明操作及其对象型 JSON Schema。"""
    alternateEndpoints: list[Key] = Field(default_factory=list, min_length=1, max_length=8,
                                          json_schema_extra={"uniqueItems": True})
    operation: Label
    input_schema: dict[str, JsonValue] = Field(
        alias="schema", description="无外部引用的对象型 JSON Schema，不能包含密钥。",
        json_schema_extra={"properties": {"type": {"const": "object"}}, "required": ["type"]},
    )
    model: Label = Field(default_factory=str)
    credential: Key = Field(default_factory=str, description="覆盖接入点的凭证 ID，省略时继承。")


class VideoRuntime(Contract):
    uploadEndpoint: Key
    usdCentsPerSecond: Cents
    maxCostCents: Cents


class QueuedService(ServiceDefinition):
    """单次授权的云视频。执行器提供输入 Schema。"""
    operation: Label
    model: Label
    runtime: VideoRuntime
    credential: Key = Field(default_factory=str, description="覆盖接入点的凭证 ID，省略时继承。")


Credential = LocalCredential | EnvironmentCredential
Endpoint = AgentEndpoint | NetworkEndpoint | ProgramEndpoint
Service = AgentService | OperationService | QueuedService
Definition = Credential | ResourceDefinition | Endpoint | Service
DEFINITIONS = {"credential": TypeAdapter(Credential), "resource": TypeAdapter(ResourceDefinition),
               "endpoint": TypeAdapter(Endpoint),
               "service": TypeAdapter(Service)}


def parse(action, data):
    """Apply the same contracts to internal registry writes without echoing invalid values."""
    try:
        definition = DEFINITIONS[action].validate_python(data, strict=True)
    except ValidationError:
        raise ValueError(f"无效的 {action} 定义，请核对字段、类型及必填项，禁止传入密钥") from None
    return definition.model_dump(by_alias=True, exclude_unset=True)


@cache
def management_rules():
    """Relate the sibling action and data fields in tools/list without changing the wire format."""
    rules = []
    for action, adapter in DEFINITIONS.items():
        schema = adapter.json_schema()
        choices = schema.get("anyOf", [schema])
        rules.append({"if": {"properties": {"action": {"const": action}}},
                      "then": {"required": ["data"], "properties": {"data": {"oneOf": choices}}}})
    rules.append({"if": {"properties": {"action": {"not": {"enum": list(DEFINITIONS)}}}},
                  "then": {"not": {"required": ["data"]}}})
    return rules
