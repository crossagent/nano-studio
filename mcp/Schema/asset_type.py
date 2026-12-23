"""Registered native asset types, components and exports."""

from pydantic import Field

from .common import Contract, Id, Ids, Text, TypeRef


class Component(Contract):
    componentId: Id
    title: Text


class ServiceAccess(Contract):
    slot: Id
    operation: Id
    checkpointIds: Ids
    registeredAssessmentOnly: bool = False
    inputRoles: dict[Id, Id] = Field(default_factory=dict)


class ResourceBinding(Contract):
    adapterId: TypeRef
    serviceAccess: list[ServiceAccess] = Field(default_factory=list)


class Export(Contract):
    exportId: Id
    artifactTypeId: TypeRef


class AssetType(Contract):
    assetTypeId: Id
    title: Text
    nativeResources: list[ResourceBinding] = Field(min_length=1)
    components: list[Component]
    exports: list[Export]
