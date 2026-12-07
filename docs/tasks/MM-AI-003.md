# MM-AI-003 — Insight generation

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P0 | Planned | 45–60 min | MM-AI-001 and MM-AI-002 |

## Codex assignment

Create pregame and postgame prompts, structured responses and factual grounding rules. Consume the context builder’s records through the local client. Hand off a generation function that returns validated claims with evidence IDs or a deterministic plain-English fallback. Keep scores, probabilities and comparisons in Python.

## Acceptance checks

Test upcoming and final games, forecast disagreement, ties, unavailable contributions and a missing final. Reject unknown IDs, invented facts, unsupported causal claims, wrong signs or units and mismatched values. Check that postgame prose uses the saved forecast and that timeout or validation failure yields a faithful fallback.

## Handoff evidence

Use the [task template](../TASK_TEMPLATE.md) to record the implementation branch and commits, commands and results, a reproducible example, limitations, and the separate review. Record actual time separately from the planning estimate. Implementation and verification are pending.
