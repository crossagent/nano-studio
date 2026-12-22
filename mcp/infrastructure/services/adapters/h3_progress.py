"""Best-effort ComfyUI events. Queue and history remain authoritative."""
import json
import logging
import threading
import time
from datetime import datetime, timezone

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from infrastructure.storage.files import jread, jwrite, safe

_guard = threading.Lock()
_watchers = {}
_LOG = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def snapshot(work):
    path = safe(work / "progress.json")
    return jread(path) if path.is_file() else {}


def record(work, prompt, message):
    """Persist only this job's node/step data, never graph contents or preview bytes."""
    data = message.get("data", {})
    event = message.get("type")
    if not isinstance(data, dict) or data.get("prompt_id") != prompt:
        return False
    if event not in {"executing", "progress", "execution_start", "execution_error",
                     "execution_interrupted", "execution_success"}:
        return False
    state = snapshot(work)
    state.update(event=event, lastEventUtc=now())
    node = data.get("node", data.get("node_id"))
    if node is not None and node != state.get("node"):
        state["node"] = node
        workflow = safe(work / "workflow.json")
        if workflow.is_file():
            state["nodeType"] = jread(workflow).get(str(node), {}).get("class_type")
    if event == "progress":
        state["step"] = dict(node=data.get("node"), value=data.get("value"), total=data.get("max"))
    jwrite(work / "progress.json", state)
    return event in {"execution_error", "execution_interrupted", "execution_success"}


def _listen(url, work, prompt, stop):
    try:
        with connect(url, proxy=None, open_timeout=4, close_timeout=1) as ws:
            while not stop.is_set():
                with _guard:
                    if time.monotonic() > _watchers[work][1]:
                        break
                try:
                    msg = ws.recv(timeout=5)
                except TimeoutError:
                    continue
                if isinstance(msg, str) and record(work, prompt, json.loads(msg)):
                    break
    except (OSError, WebSocketException, ValueError) as exc:
        _LOG.debug("H3 %s event stream: %s", work.name, exc)
    finally:
        with _guard:
            _watchers.pop(work, None)


def watch(base_url, work, prompt):
    # A new poll renews the lease or reconnects after a transport/server restart.
    deadline = time.monotonic() + 900
    with _guard:
        if work in _watchers:
            _watchers[work][1] = deadline
            return
        stop = threading.Event()
        _watchers[work] = [stop, deadline]
        url = base_url.replace("http://", "ws://", 1) + "/ws?clientId=" + work.name
        threading.Thread(target=_listen, args=(url, work, prompt, stop), daemon=True).start()


def stop(work):
    with _guard:
        if work in _watchers:
            _watchers[work][0].set()


def queue_status(client, prompt):
    queue = client.get("/queue").raise_for_status().json()
    for key, status in (("queue_running", "running"), ("queue_pending", "queued")):
        entries = queue[key]
        if status == "queued":
            entries = sorted(entries, key=lambda row: row[0])
        for i, row in enumerate(entries):
            if row[1] == prompt:
                result = {"status": status}
                if status == "queued":
                    result.update(queuePosition=i + 1, queueLength=len(entries))
                return result
    return dict(status="unknown", detail="队列与历史均无记录，可能刚完成或记录已清理。请按原 run_id 复查，勿自动重投。")
