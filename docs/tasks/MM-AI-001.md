# MM-AI-001 — Local LLM integration

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P0 | Ready | 30–45 min | Python 3.11+ |

## Codex assignment

Install Ollama on the development machine, configure Qwen 3.5 9B and implement a Python client with bounded requests and error handling. Hand off a callable client that accepts a prompt and response schema and returns parsed JSON or a typed failure. Use a synthetic request so this task can start immediately.

## Acceptance checks

Exercise success, missing model, unavailable server, timeout, malformed JSON, redirects and non-loopback hosts using a fake transport. Document manual setup, exact installed tag and a real local smoke result with latency and hardware. Record any hardware or access blocker. Allow a configured local model fallback and keep startup independent of Ollama.

## Handoff evidence

Use the [task template](../TASK_TEMPLATE.md) to record the implementation branch and commits, commands and results, a reproducible example, limitations, and the separate review. Record actual time separately from the planning estimate. Implementation and verification are pending.
