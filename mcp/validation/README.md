# Validation MCP

The [shared local release](../../docs/local-providers.md) exposes a reusable stdio validation provider (`provider: "validation"`). It routes strictly by `request.ability`:

- Non-`ue_level_validation` requests (such as `artifact_review` for code/text/config checks) run read-only Git/LFS observations, support `agent_read_artifact`, persist a report in the separate `evidence` repository, and sign `Inspection`.
- `ue_level_validation` requests require a configured `stage.profile` pointing at a generic UE5 profile and refuse to run when `stage` is `null`. `report.py` owns admission, immutable Git reports, and signed inspections. `native.py` drives the bundled generic UE workspace CLI (`ops/providers/ue/r5`), and `evidence.py` verifies process/HWND ownership, QPC clocks, process-loopback PCM integrity, and the decoded `av/review.mp4`. No game-specific rules or local-binary anti-tamper hash chains live here.

`provider: "json_review"`, `provider: "artifact_review"`, and `provider: "ue_validation"` remain supported for narrower single-purpose configs, and optional `validationGrant` still works for single-request pinning.

The standalone HTTP `NativeValidator` role owns grant checks, admission, fixed observations, signed decisions, and cancellation in `tools.py`, backed by `artifact_provider.py`, `config.py`, and `service.py`.
