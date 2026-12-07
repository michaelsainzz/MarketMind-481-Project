# MM-AI-004 — Dashboard integration

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P1 | Planned | 30–45 min | MM-AI-002 and MM-AI-003 |

## Codex assignment

Display, generate and cache pregame insights and final recaps in the existing game dashboard. Wire explicit Generate and Retry controls into the Streamlit matchup view. Save eligible pregame evidence before inference, recheck status and tipoff, and let users select a previously saved game after a verified final. Show replay, experimental and fallback labels.

## Acceptance checks

Exercise a cache hit across refreshes and a cache miss when evidence, result, mode, model or prompt/schema version changes. Verify bounded atomic local cache writes, no inference on automatic refresh, and correct behavior when tipoff passes during generation. Run the existing dashboard without Ollama and verify forecast, market and logging behavior.

## Handoff evidence

Use the [task template](../TASK_TEMPLATE.md) to record the implementation branch and commits, commands and results, a reproducible example, limitations, and the separate review. Record actual time separately from the planning estimate. Implementation and verification are pending.
