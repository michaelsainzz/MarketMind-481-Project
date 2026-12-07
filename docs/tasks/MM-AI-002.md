# MM-AI-002 — Game context builder

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P0 | Ready | 45–60 min | NBA-003, NBA-006 and MM-908 |

## Codex assignment

Aggregate Elo, experimental logistic forecasts, eligible market prices and available feature contributions into versioned JSON. Build the immutable evidence record and the snapshot save/load path shared by the CLI and dashboard. Preserve game identity, mode, model versions, cutoffs, source times, units and missing reasons. Resolve a saved prediction against a verified NBA final.

## Acceptance checks

Use fixtures to prove that pregame JSON excludes final and in-game facts. Check feature contributions against the frozen model’s transformed inputs and logit, including imputation. Verify quote eligibility, legacy rows, replay labels, late or mismatched results, atomic persistence and stable snapshot selection against the phase contract.

## Handoff evidence

Use the [task template](../TASK_TEMPLATE.md) to record the implementation branch and commits, commands and results, a reproducible example, limitations, and the separate review. Record actual time separately from the planning estimate. Implementation and verification are pending.
