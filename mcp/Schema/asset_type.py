"""Registered native asset types, components and exports."""

from pydantic import Field

from .common import Contract, Id, Text


class Component(Contract):
    componentId: Id
    title: Text


class ResourceBinding(Contract):
    adapterId: Id


class Export(Contract):
    exportId: Id
    artifactTypeId: Id


class AssetType(Contract):
    assetTypeId: Id
    title: Text
    nativeResources: list[ResourceBinding] = Field(min_length=1)
    components: list[Component]
    exports: list[Export]
