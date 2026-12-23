"""At-most-once submission, recovery and public results for authorized provider queues."""
from contextlib import closing

from . import ledger


def result(record):
    # Keep transport IDs, credentials, the complete plan and CAS versions in local records.
    fields = ("task_id", "service_key", "request_id", "status", "error", "http", "check_error",
              "retry", "output", "candidate", "plan_sha256", "max_cost_cents")
    return {key: record[key] for key in fields if key in record}


def authorize(project, unit, task_id, request_id, service, digest, cents):
    if type(cents) is not int or cents > unit["runtime"]["maxCostCents"]:
        raise ValueError("单次绑定需要有效预算，且不能超出服务上限")
    return result(ledger.authorize(project, task_id, request_id, service, digest, cents))


def submit(project, run, unit, provider, plan, digest, media):
    if digest != run["plan_sha256"] or plan["cost_cents"] > run["max_cost_cents"]:
        raise ValueError("输入、参数或预算与单次授权不符，请重新核对预检")
    if not unit["configured"]:
        raise ValueError("请先在本机为队列和上传接入点分别授权凭证")
    with closing(provider.Queue(unit)) as client:
        run = ledger.advance(project, run, "uploading", plan=plan)
        try:
            urls = client.upload(media)
        except provider.RemoteError as err:
            return ledger.advance(project, run, "upload_failed", error=err.stage, http=err.code)
        # Persist the uncertainty boundary BEFORE the only billable request.
        run = ledger.advance(project, run, "submission_unknown")
        try:
            rid = client.submit(plan["params"], urls)
        except provider.RemoteError as err:
            status = "rejected" if err.code in (400, 401, 403, 422) else "submission_unknown"
            return ledger.advance(project, run, status, error=err.stage, http=err.code)
        return ledger.advance(project, run, "queued", provider_request_id=rid)


def poll(project, run, unit, provider, limit, collect):
    if run["status"] not in ("queued", "in_queue", "in_progress"):
        return run
    with closing(provider.Queue(unit)) as client:
        try:
            state, raw, host = client.poll(run["provider_request_id"], limit)
        except provider.RemoteError as err:
            if err.stage == "result" and err.code in (400, 422):
                return ledger.advance(project, run, "failed", error=err.stage, http=err.code)
            return dict(run, check_error=err.stage, http=err.code, retry="status")
    if raw is None:
        return run if state == run["status"] else ledger.advance(project, run, state)
    return collect(project, run, raw, host)
