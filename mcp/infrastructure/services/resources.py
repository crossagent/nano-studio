"""Process-local leases over actual resources, never over routing endpoints."""
from dataclasses import dataclass, field
import threading
import uuid

_guard = threading.Lock()
_active = {}


@dataclass(frozen=True)
class Lease:
    resource_id: str
    owner: object
    capacity: int
    mode: str = "shared"
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def release(self):
        with _guard:
            group = _active.get(self.resource_id, {})
            if group.get(self.id) is self:
                del group[self.id]
                if not group:
                    del _active[self.resource_id]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


def _limit(group, capacity):
    # Old snapshots cannot raise capacity while any leases remain.
    return min([capacity, *(lease.capacity for lease in group.values())])


def acquire(resource_id, capacity, owner=None, *, mode="shared"):
    if (not resource_id or type(capacity) is not int or capacity < 1
            or mode not in ("shared", "dedicated") or mode == "dedicated" and capacity != 1):
        raise ValueError("Invalid resource lease contract")
    with _guard:
        group = _active.get(resource_id, {})
        if any(lease.mode != mode for lease in group.values()) or len(group) >= _limit(group, capacity):
            return None
        lease = Lease(resource_id, owner, capacity, mode)
        _active.setdefault(resource_id, {})[lease.id] = lease
        return lease


def busy(resource_id, capacity):
    with _guard:
        group = _active.get(resource_id, {})
        return len(group) >= _limit(group, capacity)


def occupied(resource_id):
    with _guard:
        return bool(_active.get(resource_id))


def projection(*leases):
    """Only currently held leases, with no owner or mutable lease token."""
    with _guard:
        held = [dict(resourceId=lease.resource_id, mode=lease.mode, capacity=lease.capacity)
                for lease in leases if lease is not None
                and _active.get(lease.resource_id, {}).get(lease.id) is lease]
    return dict(resource_ids=[lease["resourceId"] for lease in held], resourceLeases=held)
