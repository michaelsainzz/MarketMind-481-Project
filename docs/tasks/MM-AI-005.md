# MM-AI-005 — Quality assurance

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P1 | Planned | 30–60 min | MM-AI-001 through MM-AI-004 |

## Codex assignment

Test upcoming and completed games, numerical accuracy, hallucinations and missing-data handling end to end. Review the integrated dashboard using a replay, a saved pregame/final pair, and adverse fixtures. Trace displayed claims to source fields and independently recompute numeric values. Collect redacted examples and reproducible evidence for later presentation.

## Acceptance checks

Report sample size, supported/unsupported claims, rejections, abstentions, cache hits and latency. Require zero unsupported factual claims in accepted text. Exercise wrong game, late input, stale quote, missing model or snapshot, invalid output, unavailable final and timeout. Run python scripts/check_repo.py and python -m unittest discover -s tests -v. Record the real local smoke separately from mock results, independent review, failures, fixes and remaining limitations.

## Handoff evidence

Use the [task template](../TASK_TEMPLATE.md) to record the implementation branch and commits, commands and results, a reproducible example, limitations, and the separate review. Record actual time separately from the planning estimate. Implementation and verification are pending.
