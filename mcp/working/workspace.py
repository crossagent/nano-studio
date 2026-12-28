"""Single-slot Working Agent toolbox with a reusable editor, rotating lease and versioned I/O."""
import atexit
from contextlib import ExitStack, contextmanager
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import math
import os
from pathlib import Path
import secrets
import threading
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from exchange import (Admission, FileRef, Observation, WorkRequest, sign_delivery,
                      sign_inspection)
from working.actions import (Action, AddCube, Inspect, WriteText, CutlassInspect,
                             CutlassLook, CutlassEdit, CutlassImport, CutlassHistory)
from working.cutlass_editor import Cutlass, MEDIA_EXT, verify as verify_cutlass
from working.cutlass_bundle import measure_mp4
from working.cutlass_fcpxml import convert as convert_fcpxml, measure as measure_fcpxml
from working.editor import Blender
from spatial.repository import Repository, validate_file_id


_TEXT = (".txt", ".md", ".json", ".py")
_SOURCE = {"writing": _TEXT, "modeling": (".blend",), "video_editing": (".cutlass",)}
_EXPORT = {"writing": _TEXT, "modeling": (".obj",), "video_editing": (".mp4", ".fcpxml")}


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
    text: bytes = b""
    dirty: bool = False
    revision: int = 0
    proofs: dict = field(default_factory=dict)
    exports: dict = field(default_factory=dict)
    observations: list[dict] | None = None
    writers: ExitStack = field(default_factory=ExitStack)
    files: dict[Path, bytes | None] = field(default_factory=dict)
    check_tree: Callable[[bool], None] | None = None
    retained: bool = False


def observation(ref: FileRef | None, data: bytes):
    return {"ref": ref.model_dump() if ref else None,
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def measure(ability, data, file=None):
    if ability == "video_editing":
        if file and file.lower().endswith(".fcpxml"):
            return measure_fcpxml(data)
        if file and not file.lower().endswith(".mp4"):
            raise ValueError("Unsupported video validation format")
        return measure_mp4(data)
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
                 abilities: dict[str, int], read_only: bool = False, *, environment: str | None = None,
                 cutlass: Path | None = None, work_spine: bool = False):
        self.work_spine = bool(work_spine)
        if (not self.work_spine and (not abilities or not abilities.keys() <= _SOURCE.keys())) or any(
                type(level) is not int or not 1 <= level <= 5 for level in abilities.values()):
            raise ValueError("Declare supported local abilities and levels")
        self.abilities = dict(abilities)
        self.id = provider_id
        self.environment = environment or provider_id
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.repositories = dict(repositories)
        self.blender = blender
        self.cutlass = cutlass
        if cutlass is not None:
            verify_cutlass(cutlass)
        self.signing_key = signing_key
        self.read_only = read_only
        self.lock = threading.Lock()
        self.active: Lease | None = None
        # Bounded process-local replay window; repository exports remain immutable.
        self.completed = OrderedDict()
        self.published_attempts = OrderedDict()
        self.editor: Blender | Cutlass | None = None
        self.workspace = None
        self.mode = None
        self.idle_timer = None
        self.lease_timer = None
        self.closed = False
        atexit.register(self.close)

    def describe(self, requested: str | None = None):
        if self.work_spine:
            abilities = [dict(ability=ability, abilityLevel=level, purposes=["work"])
                         for ability, level in self.abilities.items()
                         if requested is None or requested == ability]
            return {"agent": self.id, "environment": self.environment,
                    "repositories": sorted(self.repositories),
                    "readOnly": False, "workSpine": True, "abilities": abilities}
        abilities = []
        for ability, level in self.abilities.items():
            if requested is not None and requested != ability:
                continue
            work = (not self.read_only
                    and (ability != "modeling" or bool(self.blender and self.blender.is_file()))
                    and (ability != "video_editing" or self.cutlass is not None))
            abilities.append({"ability": ability, "abilityLevel": level,
                              "purposes": ["work", "validation"] if work else ["validation"],
                              "work": list(_SOURCE[ability]) if work else [],
                              "delivery": list(_EXPORT[ability]) if work else [],
                              "validation": list(_EXPORT[ability])})
        info = {"agent": self.id, "environment": self.environment,
                "repositories": sorted(self.repositories),
                "readOnly": self.read_only, "abilities": abilities}
        if not abilities:
            return dict(info, requestedAbility=requested, reason="ability_not_provided")
        return info

    def _state(self, lease):
        return dict(environment=self.environment, instance=lease.token, workspace=self.workspace,
                    task=lease.request.task,
                    revision=lease.revision, dirty=lease.dirty,
                    source=lease.source.model_dump() if lease.source else None)

    def _read(self, ref):
        return self.repositories[ref.repository].read(ref.file, ref.version)

    def _write(self, out, data, base):
        kwargs = {"task": self.active.request.task, "attempt": self.active.request.attempt} if self.work_spine else {}
        version = self.repositories[out.repository].write(out.file, data, base.version if base else None, **kwargs)
        return FileRef(repository=out.repository, file=out.file, version=version)

    def _check(self, req):
        if req.audioPolicy != "required":
            raise ValueError("visual_only requires native validation")
        if self.work_spine:
            if req.mode != "work":
                raise ValueError("Work MCP handles work requests only")
            if self.abilities and req.abilityLevel > self.abilities.get(req.ability, 0):
                raise ValueError("Unsupported ability or ability level")
            for item in [req.source, *req.inputs, *req.outputs]:
                validate_file_id(item.file)
                if item.repository not in self.repositories:
                    raise ValueError("Repository not bound to this provider")
            return
        if req.abilityLevel > self.abilities.get(req.ability, 0):
            raise ValueError("Unsupported ability or ability level")
        for item in (req.observed if req.mode == "validation" else [req.source, *req.inputs, *req.outputs]):
            if req.ability == "video_editing" and item.file.lower().endswith(".draft"):
                raise ValueError("Legacy .draft is not executable; select a native .cutlass project")
            validate_file_id(item.file)
            if item.repository not in self.repositories:
                raise ValueError("Repository not bound to this provider")
        export_types = _EXPORT[req.ability]
        if req.mode == "validation":
            if not all(x.file.lower().endswith(export_types) for x in req.observed):
                raise ValueError("Unsupported validation format")
            return
        if self.read_only:
            raise ValueError("Read-only provider")
        if req.ability == "modeling" and not (self.blender and self.blender.is_file()):
            raise ValueError("No local modeling editor")
        if req.ability == "video_editing" and self.cutlass is None:
            raise ValueError("No locally provisioned Cutlass editor")
        if not req.source.file.lower().endswith(_SOURCE[req.ability]):
            raise ValueError("Unsupported editable source")
        if any(o.key() != req.source.key() and not o.file.lower().endswith(export_types) for o in req.outputs):
            raise ValueError("Unsupported export format")
        if req.ability == "video_editing" and any(item.key() != req.source.key()
                and Path(item.file).suffix.lower() not in MEDIA_EXT for item in req.inputs):
            raise ValueError("Unsupported pinned video media")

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
            if self.lease_timer is threading.current_thread() and self.active and not self.active.retained:
                try:
                    self._stop()
                finally:
                    self.active.locks.close()
                    self.active = None
                    self.lease_timer = None

    @staticmethod
    def _attempt_key(request):
        return request.task, request.planVersion, request.attempt, request.mode

    def _lock_writers(self, lease: Lease):
        request = lease.request
        repos = {self.repositories[item.repository].common_dir: self.repositories[item.repository]
                 for item in [request.source, *request.outputs]}
        with ExitStack() as writers:
            for _, repo in sorted(repos.items()):
                writers.enter_context(repo.task_lock(request.task))
            baseline = self.repositories[request.source.repository].task_base(
                request.task, lease.source.version if lease.source else None, attempt=request.attempt)
            lease.writers.enter_context(writers.pop_all())
        return baseline

    def init(self, request: WorkRequest, *, reuse: str | None = None):
        result = self.open(request, reuse=reuse)
        return dict(agent=self.id, status="running", **result,
                    admission=Admission.signed(self.signing_key, self.id, request))

    def open(self, request: WorkRequest, *, reuse: str | None = None):
        with self._exclusive():
            self._check(request)
            if self._attempt_key(request) in self.completed:
                raise ValueError("Completed request requires its delivery handle")
            if self._attempt_key(request) in self.published_attempts:
                raise ValueError("An export was already published; use a new request and baseline")
            source = request.source if request.mode == "work" and isinstance(request.source, FileRef) else None
            if reuse is not None:
                previous = self._retained(reuse)
                old = previous.request
                if (request.task != old.task or request.attempt == old.attempt or request.source != old.source
                        or request.inputs != old.inputs or request.outputs != old.outputs):
                    raise ValueError("Reuse requires a new attempt of the same task with unchanged file bindings")
                # Rotate the existing local handle. Keep the slot and checkout, never rewrite the draft.
                lease = Lease(request.model_copy(deep=True), secrets.token_hex(24), previous.locks, source,
                              writers=previous.writers, files=previous.files, check_tree=previous.check_tree)
                self._lock_writers(lease)
                for path in lease.files:
                    if path.parts[0] != ".inputs":
                        lease.files[path] = None
                self.active = lease
                self._renew()
                return dict(self._state(lease), reused=True, leaseSeconds=self.lease_seconds)
            if self.active:
                raise ValueError("Provider busy")
            with ExitStack() as locks:
                locks.enter_context(_slot(self.root))
                mode = (request.mode, request.ability)
                warm = not self.work_spine and self.mode == mode
                if not warm:
                    self._stop()
                    self.workspace = ("task-" + request.task if self.work_spine else uuid.uuid4().hex)
                    self.mode = mode
                lease = Lease(request.model_copy(deep=True), secrets.token_hex(24), locks, source)
                pins = (request.observed if request.mode == "validation" else
                        [*request.inputs, *(o for o in request.outputs if isinstance(o, FileRef))])
                for ref in pins:
                    if ref != source and not (self.work_spine and ref in request.inputs):
                        self._read(ref)
                if request.mode == "work":
                    data = self._read(source) if source else None
                    if self.work_spine:
                        repo = self.repositories[request.source.repository]
                        locks.enter_context(lease.writers)
                        baseline = self._lock_writers(lease)
                        if (self.root / self.workspace).exists():
                            raise ValueError("Previous task workspace retained; inspect it with native Git")
                        files = {Path(request.source.file),
                                 *(Path(".inputs", str(i)) for i in range(len(request.inputs))),
                                 *(Path(".outputs", str(i)) for i, out in enumerate(request.outputs)
                                   if out.key() != request.source.key())}
                        tree = self.root / self.workspace
                        lease.files = dict.fromkeys(files)
                        lease.check_tree = locks.enter_context(repo.detached(tree, baseline, lease.files))
                        edit = tree / request.source.file
                        edit.parent.mkdir(parents=True, exist_ok=True)
                        edit.write_bytes(data or b"")
                        for i, ref in enumerate(request.inputs):
                            target = tree / ".inputs" / str(i)
                            target.parent.mkdir(exist_ok=True)
                            content = self._read(ref)
                            target.write_bytes(content)
                            lease.files[target.relative_to(tree)] = hashlib.sha256(content).digest()
                        (tree / ".outputs").mkdir()
                    elif request.ability == "modeling":
                        try:
                            if self.editor is None:
                                self.editor = Blender(self.blender, self.root)
                            self.editor.reset(data)
                        except Exception:
                            self._stop()
                            raise
                    elif request.ability == "video_editing":
                        try:
                            if self.editor is None:
                                self.editor = Cutlass(self.cutlass, self.root)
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

    def _retained(self, instance: str) -> Lease:
        lease = self.active
        if not lease or not lease.retained or instance != lease.token or not lease.check_tree:
            raise ValueError("Expected the current retained workspace handle")
        lease.check_tree(True)
        return lease

    def release_workspace(self, instance: str):
        with self._exclusive():
            return self._release(self._retained(instance))

    def _lease(self, instance, revision, *, writable=True):
        live = self.active
        if not live or instance != live.token:
            raise ValueError("Invalid or closed workspace lease")
        if live.retained:
            raise ValueError("Delivered workspace is frozen; release or reuse it with a new work request")
        if revision != live.revision:
            raise ValueError(f"Stale workspace revision, current revision={live.revision}")
        if writable and live.request.mode != "work":
            raise ValueError("Validation is read-only")
        self._renew()
        return live

    def _workspace_bytes(self, name):
        if self.active and self.active.check_tree:
            self.active.check_tree(False)
        path = self.root / self.workspace / name
        if (path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1
                or path.stat().st_size > 512 * 1024**2):
            raise ValueError("Expected a local regular workspace file within the transfer limit")
        return path.read_bytes()

    def call(self, instance: str, action: Action, revision: int):
        with self._exclusive():
            lease = self._lease(instance, revision, writable=not isinstance(action, Inspect))
            req = lease.request
            if self.work_spine:
                if not isinstance(action, Inspect):
                    raise ValueError("Edit in the local Git worktree, then save")
                data = self._workspace_bytes(req.source.file)
                lease.dirty = not lease.source or data != self._read(lease.source)
                return dict(self._state(lease), files=[observation(None if lease.dirty else lease.source, data)])
            if isinstance(action, Inspect):
                if req.mode == "validation":
                    files = []
                    for ref in req.observed:
                        data = self._read(ref)
                        files.append({**observation(ref, data), **measure(req.ability, data, ref.file)})
                    lease.observations = [
                        {k: v for k, v in row.items() if k in Observation.model_fields}
                        for row in files]
                    return dict(self._state(lease), files=files)
                if isinstance(self.editor, Cutlass):
                    attributes = self.editor.inspect()
                    if not lease.dirty and lease.source:
                        attributes.update(observation(lease.source, self._read(lease.source)))
                elif self.editor:
                    attributes = self.editor.request("inspect")
                    if not lease.dirty and lease.source:
                        attributes.update(observation(lease.source, self._read(lease.source)))
                else:
                    attributes = {**observation(None if lease.dirty else lease.source, lease.text),
                                  **measure("writing", lease.text)}
                return dict(self._state(lease), files=[attributes])
            if isinstance(action, (CutlassInspect, CutlassLook, CutlassEdit,
                                   CutlassImport, CutlassHistory)):
                if req.ability != "video_editing" or not isinstance(self.editor, Cutlass):
                    raise ValueError("Native Cutlass action incompatible with this ability")
                editor = self.editor
                if isinstance(action, CutlassInspect):
                    return dict(self._state(lease), **editor.inspect(action.query))
                if isinstance(action, CutlassLook):
                    return dict(self._state(lease), timeUs=action.time_us,
                                image=editor.look(action.time_us))
                if lease.proofs:
                    raise ValueError("Exported attempt is frozen")
                if isinstance(action, CutlassEdit) and action.dry_run:
                    return dict(self._state(lease), result=editor.edit(action.requests, dry=True))
                if isinstance(action, CutlassImport):
                    source = action.source
                    if source not in req.inputs or source.key() == req.source.key():
                        raise ValueError("Import requires an independently pinned media input")
                    data = self._read(source)
                # A native mutation may have reached the editor despite a lost
                # response. Use outer revision advance/dirty on every attempted
                # mutation; no save/export of ambiguous native timeline.
                lease.dirty = True
                lease.revision += 1
                if isinstance(action, CutlassEdit):
                    editor.edit(action.requests)
                elif isinstance(action, CutlassImport):
                    editor.import_media(action.material_id, Path(source.file).suffix.lower(),
                                        data, action.media_type)
                else:
                    editor.history(action.direction)
                return self._state(lease)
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
            if self.work_spine:
                req = lease.request
                data = self._workspace_bytes(req.source.file)
                lease.exports = {out.key(): hashlib.sha256(self._workspace_bytes(f".outputs/{i}")).digest()
                                 for i, out in enumerate(req.outputs) if out.key() != req.source.key()}
                lease.dirty = True
            else:
                if not lease.dirty:
                    raise ValueError("No pending edits")
                data = self.editor.serialize("save") if self.editor else lease.text
            lease.source = self._write(lease.source or lease.request.source, data, lease.source)
            lease.dirty = False
            lease.revision += 1
            return dict(self._state(lease), saved=lease.source.model_dump())

    def _publish(self, lease, output):
        """Editor-specific rendering stays inside Deliver. Retry only unfinished destinations."""
        req = lease.request
        if output.key() == lease.source.key():
            exported = lease.source
            data = self._read(exported)
        else:
            if self.work_spine:
                data = self._workspace_bytes(f".outputs/{req.outputs.index(output)}")
                if hashlib.sha256(data).digest() != lease.exports[output.key()]:
                    raise ValueError("Git export changed after save")
            elif isinstance(self.editor, Cutlass) and output.file.lower().endswith(".fcpxml"):
                self.editor.assert_saved()
                data = convert_fcpxml(self._read(lease.source))
            else:
                data = self.editor.serialize("export") if self.editor else lease.text
            if not self.work_spine:
                measure(req.ability, data, output.file)
            exported = self._write(output, data, output if isinstance(output, FileRef) else None)
        lease.revision += 1
        proof = sign_delivery(self.signing_key, self.id, req, exported, data, source=lease.source)
        lease.proofs[output.key()] = proof
        self.published_attempts[self._attempt_key(req)] = None
        self.published_attempts.move_to_end(self._attempt_key(req))
        if len(self.published_attempts) > 1024:
            self.published_attempts.popitem(last=False)

    def release(self, instance: str, revision: int, discard: bool = False, retire: bool = False):
        with self._exclusive():
            lease = self._lease(instance, revision, writable=False)
            return self._release(lease, discard, retire)

    def _release(self, lease, discard=False, retire=False):
        if lease.dirty and not discard:
            raise ValueError("Save or explicitly discard edits")
        workspace = self.workspace
        try:
            if retire or self.work_spine:
                self._stop()
            elif isinstance(self.editor, Cutlass):
                # Native session is exactly lease-scoped; never keep private
                # timeline/media alive across callers.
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
        accepted, token, final_revision, result = finished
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
            return dict(self._release(lease, discard=True, retire=True), agent=self.id, status="cancelled")

    def deliver(self, request, instance, revision, decisions=None, *, keep_workspace=False):
        if revision is None:
            raise ValueError("Expected current workspace revision")
        with self._exclusive():
            if (result := self._completed_result(request, instance, revision)) is not None:
                if decisions is not None and [d.model_dump() for d in decisions] != result.get("receipt", {}).get("decisions"):
                    raise ValueError("delivery already frozen")
                return result
            lease = self._attempt(request, instance, revision)
            frozen: dict[Path, bytes] = {}
            if request.mode == "validation":
                if lease.observations is None or not decisions:
                    raise ValueError("inspect pinned inputs and decide all criteria before delivery")
                evidence = dict(receipt=sign_inspection(self.signing_key, self.id, request,
                                                        lease.observations, decisions))
            else:
                outputs = request.outputs
                if self.work_spine:
                    edit = self._workspace_bytes(request.source.file)
                    if not lease.revision or not lease.source or edit != self._read(lease.source):
                        raise ValueError("Save the current Git Edit before delivery")
                    if keep_workspace:
                        frozen[Path(request.source.file)] = hashlib.sha256(edit).digest()
                        for i, out in enumerate(outputs):
                            if out.key() != request.source.key():
                                frozen[Path(".outputs", str(i))] = lease.exports[out.key()]
                if lease.dirty or not lease.source or not outputs or decisions is not None:
                    raise ValueError("Save changes before delivering work")
                for output in outputs:
                    if output.key() not in lease.proofs:
                        self._publish(lease, output)
                evidence = dict(proofs=[lease.proofs[x.key()] for x in outputs])
            if frozen:
                lease.files.update(frozen)
                lease.retained = True
                self.lease_timer.cancel()
                lease.writers.close()
                state = dict(workspace=self.workspace, released=False, reusable=True)
            else:
                state = self._release(lease)
            result = dict(state, agent=self.id, status="succeeded", **evidence)
            self.completed[self._attempt_key(request)] = (lease.request, instance, revision, result)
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
            try:
                editor.close()
            except Exception:
                # Never lend this physical slot to another caller when an
                # editor could still be alive. Operator must stop/restart it.
                self.closed = True
                raise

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
