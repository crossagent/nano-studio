"""Single-slot Working Agent toolbox with a reusable editor, rotating lease and versioned I/O."""
import atexit
from contextlib import ExitStack, contextmanager
from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import math
import os
from pathlib import Path
import secrets
import threading
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from exchange import Destination, FileRef, WorkRequest, sign_export, sign_inspection
from spatial.actions import Action, AddCube, Inspect, WriteText
from spatial.editor import Blender
from spatial.repository import Repository, validate_file_id


_TEXT = (".txt", ".md", ".json", ".py")
_SOURCE = {"writing": _TEXT, "modeling": (".blend",)}
_EXPORT = {"writing": _TEXT, "modeling": (".obj",)}


@contextmanager
def _slot(root: Path):
    # The operator assigns a private workspace root per physical slot. A duplicate
    # listener using that same slot must not evade the local lease authority.
    with (root / ".slot").open("a+b") as fp:
        try:
            fp.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("Provider busy") from None
        yield  # Closing the descriptor releases the OS lock even on abrupt process exit.


@dataclass
class Lease:
    request: WorkRequest
    token: str
    locks: ExitStack
    source: FileRef | None
    caller: tuple[str, str] | None = None
    text: bytes = b""
    dirty: bool = False
    revision: int = 0
    proofs: dict = field(default_factory=dict)
    receipt: dict | None = None


def observation(ref: FileRef | None, data: bytes):
    return {"ref": ref.model_dump() if ref else None,
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def measure(ability, data):
    try:
        text = data.decode("utf8")
    except UnicodeError:
        raise ValueError("Expected UTF-8 input") from None
    if ability == "writing":
        return {"characters": len(text), "lines": len(text.splitlines())}
    # Count the geometry actually present. Never resolve mtllib or load external files.
    lines = text.splitlines()
    vertices = 0
    for line in lines:
        if line.startswith("v "):
            try:
                xyz = line.split()[1:4]
                if len(xyz) != 3 or not all(math.isfinite(float(x)) for x in xyz):
                    raise ValueError
            except ValueError:
                raise ValueError("Invalid OBJ vertex record") from None
            vertices += 1
    if not vertices:
        raise ValueError("No OBJ vertex records")
    return {"vertices": vertices, "objects": sum(line.startswith("o ") for line in lines)}


class Provider:
    lease_seconds = 3600
    warm_seconds = 600

    def __init__(self, provider_id: str, root: Path, repositories: dict[str, Repository],
                 blender: Path | None, signing_key: Ed25519PrivateKey,
                 abilities: dict[str, int], read_only: bool = False, *, environment: str | None = None):
        if not abilities or not abilities.keys() <= _SOURCE.keys() or any(
                type(level) is not int or not 1 <= level <= 5 for level in abilities.values()):
            raise ValueError("Declare supported local abilities and levels")
        self.abilities = dict(abilities)
        self.id = provider_id
        self.environment = environment or provider_id
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.repositories = dict(repositories)
        self.blender = blender
        self.signing_key = signing_key
        self.read_only = read_only
        self.lock = threading.Lock()
        self.active: Lease | None = None
        # Bounded process-local replay window; repository exports remain immutable.
        self.completed = OrderedDict()
        self.published_attempts = OrderedDict()
        self.editor: Blender | None = None
        self.workspace = None
        self.mode = None
        self.idle_timer = None
        self.lease_timer = None
        self.closed = False
        atexit.register(self.close)

    def _available(self):
        if self.closed or self.lock.locked() or self.active is not None:
            return False
        try:
            with _slot(self.root):
                return True
        except (ValueError, OSError):
            return False

    def describe(self, requested: str | None = None):
        abilities = []
        for ability, level in self.abilities.items():
            if requested is not None and requested != ability:
                continue
            work = not self.read_only and (ability != "modeling" or bool(self.blender and self.blender.is_file()))
            abilities.append({"ability": ability, "abilityLevel": level,
                              "purposes": ["work", "validation"] if work else ["validation"],
                              "work": list(_SOURCE[ability]) if work else [],
                              "export": list(_EXPORT[ability]) if work else [],
                              "validation": list(_EXPORT[ability])})
        info = {"agent": self.id, "executor": None, "environment": self.environment,
                "repositories": sorted(self.repositories),
                "readOnly": self.read_only, "abilities": abilities}
        if not abilities:
            return dict(info, requestedAbility=requested, available=False, reason="ability_not_provided")
        return dict(info, available=self._available())

    def _identity(self, lease):
        return dict(executor=lease.caller[0] if lease.caller else None, environment=self.environment)

    def _state(self, lease):
        return dict(**self._identity(lease), instance=lease.token, workspace=self.workspace, task=lease.request.task,
                    **({"caller": dict(agent=lease.caller[0], session=lease.caller[1])}
                       if lease.caller else {}),
                    revision=lease.revision, dirty=lease.dirty,
                    source=lease.source.model_dump() if lease.source else None)

    def _read(self, ref):
        return self.repositories[ref.repository].read(ref.file, ref.version)

    def _write(self, out, data, base):
        version = self.repositories[out.repository].write(out.file, data, base.version if base else None)
        return FileRef(repository=out.repository, file=out.file, version=version)

    def _check(self, req):
        if req.abilityLevel > self.abilities.get(req.ability, 0):
            raise ValueError("Unsupported ability or ability level")
        for item in [*req.file, *req.outputs]:
            validate_file_id(item.file)
            if item.repository not in self.repositories:
                raise ValueError("Repository not bound to this provider")
        export_types = _EXPORT[req.ability]
        if req.mode == "validation":
            if not all(x.file.lower().endswith(export_types) for x in req.file):
                raise ValueError("Unsupported validation format")
            return
        if self.read_only:
            raise ValueError("Read-only provider")
        if req.ability == "modeling" and not (self.blender and self.blender.is_file()):
            raise ValueError("No local modeling editor")
        if not req.file and not req.outputs:
            raise ValueError("Missing source destination")
        source = (req.file or req.outputs)[0]
        if not source.file.lower().endswith(_SOURCE[req.ability]):
            raise ValueError("Unsupported editable source")
        outputs = req.outputs if req.file else req.outputs[1:]
        if any(x.key() == source.key() or not x.file.lower().endswith(export_types) for x in outputs):
            raise ValueError("Export requires an independent destination in a supported format")
        if any(x.key() not in {o.key() for o in outputs} for x in req.file[1:]):
            raise ValueError("Only one editable source plus explicit export bases supported")

    @contextmanager
    def _exclusive(self):
        if not self.lock.acquire(blocking=False):
            raise ValueError("Provider busy")
        try:
            if self.closed:
                raise ValueError("Provider closed")
            yield
        except OSError:
            raise ValueError("Local editor or repository I/O failed") from None
        finally:
            self.lock.release()

    def _renew(self):
        if self.lease_timer:
            self.lease_timer.cancel()
        self.lease_timer = threading.Timer(self.lease_seconds, self._abandon)
        self.lease_timer.daemon = True
        self.lease_timer.start()

    def _abandon(self):
        with self.lock:
            if self.lease_timer is threading.current_thread() and self.active:
                try:
                    self._stop()
                finally:
                    self.active.locks.close()
                    self.active = None
                    self.lease_timer = None

    @staticmethod
    def _attempt_key(request):
        return request.task, request.planVersion, request.attempt, request.mode

    def accept(self, request, caller=None, summary=None):
        if request.mode == "work" and caller is None:
            raise ValueError("Work requires caller agent and session references")
        result = self.open(request, (caller.agent, caller.session) if caller else None)
        return dict(agent=self.id, status="running", **result) if "status" not in result else result

    def open(self, request: WorkRequest, caller: tuple[str, str] | None = None):
        with self._exclusive():
            self._check(request)
            finished = self.completed.get(self._attempt_key(request))
            if finished is not None:
                accepted, owner, token, revision, result = finished
                if accepted != request or caller != owner or caller is None:
                    raise ValueError("Attempt has already completed; use exact delivery handle")
                return dict(result, instance=token, revision=revision, reused=True)
            if self.active:
                if caller and self.active.caller == caller and self.active.request == request:
                    self._renew()
                    return dict(self._state(self.active), reused=True, leaseSeconds=self.lease_seconds)
                raise ValueError("Provider busy")
            if self._attempt_key(request) in self.published_attempts:
                raise ValueError("An export was already published; use a new request and baseline")
            with ExitStack() as locks:
                locks.enter_context(_slot(self.root))
                mode = (request.mode, request.ability)
                warm = self.mode == mode
                if not warm:
                    self._stop()
                    self.workspace = uuid.uuid4().hex
                    self.mode = mode
                source = request.file[0] if request.file and request.mode == "work" else None
                lease = Lease(request.model_copy(deep=True), secrets.token_hex(24), locks, source, caller)
                if request.mode == "work":
                    data = self._read(source) if source else None
                    if request.ability == "modeling":
                        try:
                            if self.editor is None:
                                self.editor = Blender(self.blender, self.root)
                            self.editor.reset(data)
                        except Exception:
                            self._stop()
                            raise
                    else:
                        lease.text = data or b""
                        measure("writing", lease.text)
                lease.locks = locks.pop_all()
                self.active = lease
                self._renew()
                if self.idle_timer:
                    self.idle_timer.cancel()
                    self.idle_timer = None
                return dict(self._state(lease), reused=warm, leaseSeconds=self.lease_seconds)

    def _lease(self, instance, revision, *, writable=True):
        live = self.active
        if not live or instance != live.token:
            raise ValueError("Invalid or closed workspace lease")
        if revision != live.revision:
            raise ValueError(f"Stale workspace revision, current revision={live.revision}")
        if writable and live.request.mode != "work":
            raise ValueError("Validation is read-only")
        self._renew()
        return live

    def call(self, instance: str, action: Action, revision: int):
        with self._exclusive():
            lease = self._lease(instance, revision, writable=not isinstance(action, Inspect))
            req = lease.request
            if isinstance(action, Inspect):
                if req.mode == "validation":
                    files = []
                    for ref in req.file:
                        data = self._read(ref)
                        files.append({**observation(ref, data), **measure(req.ability, data)})
                    receipt = sign_inspection(self.signing_key, self.id, req, files)
                    lease.receipt = receipt
                    return dict(self._state(lease), files=files, receipt=receipt)
                if self.editor:
                    attributes = self.editor.request("inspect")
                    if not lease.dirty and lease.source:
                        attributes.update(observation(lease.source, self._read(lease.source)))
                else:
                    attributes = {**observation(None if lease.dirty else lease.source, lease.text),
                                  **measure("writing", lease.text)}
                return dict(self._state(lease), files=[attributes])
            if lease.proofs:
                raise ValueError("Exported attempt is frozen; deliver or release before another edit")
            if isinstance(action, AddCube) and req.ability == "modeling":
                # An editor error may have followed a partial mutation. Force inspect/discard.
                lease.dirty = True
                lease.revision += 1
                self.editor.request(**action.model_dump())
            elif isinstance(action, WriteText) and req.ability == "writing":
                lease.text = action.text.encode("utf8")
                lease.dirty = True
                lease.revision += 1
            else:
                raise ValueError("Action incompatible with this ability")
            return self._state(lease)

    def save(self, instance: str, revision: int):
        with self._exclusive():
            lease = self._lease(instance, revision)
            if lease.proofs:
                raise ValueError("Exported attempt is frozen; deliver or release before another save")
            if not lease.dirty:
                raise ValueError("No pending edits")
            data = self.editor.serialize("save") if self.editor else lease.text
            lease.source = self._write(lease.source or lease.request.outputs[0], data, lease.source)
            lease.dirty = False
            lease.revision += 1
            return dict(self._state(lease), saved=lease.source.model_dump())

    def export(self, instance: str, revision: int, output: Destination, base: FileRef | None = None):
        with self._exclusive():
            lease = self._lease(instance, revision)
            req = lease.request
            if lease.dirty or not lease.source:
                raise ValueError("Save editable changes before exporting")
            if output not in req.outputs or output.key() == lease.source.key():
                raise ValueError("Export outside declared destinations")
            declared = next((x for x in req.file if x.key() == output.key()), None)
            if base != declared:
                raise ValueError("Expected the declared export base")
            data = self.editor.serialize("export") if self.editor else lease.text
            measure(req.ability, data)
            if output.key() in lease.proofs:
                raise ValueError("Destination already exported in this lease")
            exported = self._write(output, data, base)
            lease.revision += 1
            proof = sign_export(self.signing_key, self.id, req, exported, data, source=lease.source)
            lease.proofs[output.key()] = proof
            self.published_attempts[self._attempt_key(req)] = None
            self.published_attempts.move_to_end(self._attempt_key(req))
            if len(self.published_attempts) > 1024:
                self.published_attempts.popitem(last=False)
            return dict(self._state(lease), exported=exported.model_dump(), proof=proof)

    def release(self, instance: str, revision: int, discard: bool = False, retire: bool = False):
        with self._exclusive():
            lease = self._lease(instance, revision, writable=False)
            return self._release(lease, discard, retire)

    def _release(self, lease, discard=False, retire=False):
        if lease.dirty and not discard:
            raise ValueError("Save or explicitly discard edits")
        workspace = self.workspace
        try:
            if retire:
                self._stop()
            elif self.editor:
                self.editor.reset(None)
        except Exception:
            self._stop()
        finally:
            self.lease_timer.cancel()
            self.lease_timer = None
            self.active = None
            lease.locks.close()
        if self.editor:
            self.idle_timer = threading.Timer(self.warm_seconds, self._expire)
            self.idle_timer.daemon = True
            self.idle_timer.start()
        return dict(workspace=workspace, released=True, reusable=self.mode is not None)

    def _attempt(self, request, instance, revision=None):
        lease = self.active
        if not lease or not instance or lease.token != instance or lease.request != request:
            raise ValueError("Attempt does not match active workspace lease")
        return self._lease(instance, lease.revision if revision is None else revision, writable=False)

    def _completed_result(self, request, instance, revision=None):
        finished = self.completed.get(self._attempt_key(request))
        if finished is None:
            return None
        accepted, owner, token, final_revision, result = finished
        if request != accepted or instance != token or (revision is not None and revision != final_revision):
            raise ValueError("Attempt does not match completed workspace lease")
        return result

    def status(self, request, instance):
        with self._exclusive():
            if (result := self._completed_result(request, instance)) is not None:
                return result
            lease = self._attempt(request, instance)
            return dict(self._state(lease), agent=self.id, status="running")

    def cancel(self, request, instance, revision):
        if revision is None:
            raise ValueError("Expected current workspace revision")
        with self._exclusive():
            lease = self._attempt(request, instance, revision)
            return dict(self._release(lease, discard=True, retire=True), agent=self.id,
                        status="cancelled", **self._identity(lease))

    def deliver(self, request, instance, revision):
        if revision is None:
            raise ValueError("Expected current workspace revision")
        with self._exclusive():
            if (result := self._completed_result(request, instance, revision)) is not None:
                return result
            lease = self._attempt(request, instance, revision)
            if request.mode == "validation":
                if lease.receipt is None:
                    raise ValueError("Inspect validation inputs first")
                evidence = dict(receipt=lease.receipt, proofs=[])
            else:
                outputs = request.outputs if request.file else request.outputs[1:]
                if lease.dirty or not outputs or set(lease.proofs) != {x.key() for x in outputs}:
                    raise ValueError("Save and export all declared destinations before delivery")
                evidence = dict(proofs=[lease.proofs[x.key()] for x in outputs])
            result = dict(self._release(lease), agent=self.id, status="succeeded",
                          **self._identity(lease), **evidence)
            self.completed[self._attempt_key(request)] = (
                lease.request, lease.caller, instance, revision, result)
            if len(self.completed) > 16:
                self.completed.popitem(last=False)
            return result

    def _expire(self):
        with self.lock:
            if self.idle_timer is threading.current_thread() and not self.active:
                self._stop()

    def _stop(self):
        if self.idle_timer:
            self.idle_timer.cancel()
            self.idle_timer = None
        editor, self.editor = self.editor, None
        self.workspace = self.mode = None
        if editor:
            editor.close()

    def close(self):
        with self.lock:
            self.closed = True
            try:
                self._stop()
            finally:
                if self.lease_timer:
                    self.lease_timer.cancel()
                    self.lease_timer = None
                if self.active:
                    self.active.locks.close()
                    self.active = None
                atexit.unregister(self.close)
