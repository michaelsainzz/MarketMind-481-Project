# MM-AI-001 — Local LLM integration

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P0 | Complete — [PR #32](https://github.com/michaelsainzz/MarketMind-481-Project/pull/32) | 30–45 min | Python 3.11+ |

## Codex assignment

Install Ollama on the development machine, configure Qwen 3.5 9B and implement a Python client with bounded requests and error handling. Hand off a callable client that accepts a prompt and response schema and returns parsed JSON or a typed failure. Use a synthetic request so this task can start immediately.

## Acceptance checks

Exercise success, missing model, unavailable server, timeout, malformed JSON, redirects and non-loopback hosts using a fake transport. Document manual setup, exact installed tag and a real local smoke result with latency and hardware. Record any hardware or access blocker. Allow a configured local model fallback and keep startup independent of Ollama.

## Manual setup (macOS, Apple silicon)

MarketMind never installs, starts or downloads anything for the model. These are one-time developer steps.

```sh
brew install ollama            # Homebrew formula: CLI only, no login service or auto-updating app
ollama serve                   # in its own terminal; listens on 127.0.0.1:11434 only
ollama pull qwen3.5:9b         # about 7.6 GB on Apple silicon (see "Installed model")
python scripts/local_llm_smoke.py --runs 3
```

`ollama serve` runs only while that terminal is open. To run it at login instead, `brew services start ollama` is available, but this project does not require or configure it. Ollama requires macOS 14 or newer ([macOS docs](https://docs.ollama.com/macos)). On other platforms follow Ollama's own installer; the client and smoke script are platform-independent.

The client is off by default. Settings are environment variables (blank means default; see `.env.example`):

| Variable | Default | Rule |
| --- | --- | --- |
| `MARKETMIND_LLM_ENABLED` | `false` | `true/false`, `1/0`, `yes/no`, `on/off` |
| `MARKETMIND_OLLAMA_ENDPOINT` | `http://127.0.0.1:11434` | The authority must be exactly `127.0.0.1`, `[::1]` or `localhost` (pinned to 127.0.0.1) with an optional decimal port; no credentials, path, query, fragment or encoded forms |
| `MARKETMIND_OLLAMA_MODEL` | `qwen3.5:9b` | Ollama tag |
| `MARKETMIND_OLLAMA_FALLBACK_MODEL` | none | Installed tag tried only if the primary is not installed |
| `MARKETMIND_OLLAMA_TIMEOUT_SECONDS` | `60` | 0.1–300, one overall deadline per request |
| `MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS` | `512` | 1–4096 (`num_predict`) |
| `MARKETMIND_OLLAMA_CONTEXT_TOKENS` | `4096` | 512–32768 (`num_ctx`) |

## Client handoff for MM-AI-003

`marketmind_dashboard/local_llm.py`, standard library only:

```python
from marketmind_dashboard.local_llm import OllamaClient

client = OllamaClient.from_env()          # never raises; makes no request
outcome = client.generate(prompt, response_schema, system=rules)
if outcome.ok:
    outcome.data                          # dict parsed from the model's JSON
else:
    outcome.kind, outcome.message         # FailureKind and a short, safe reason
```

- `generate` sends one non-streaming `POST /api/chat` with the schema as `format`, `think: false`, temperature 0, seed 481, the token budget and context size. `response_schema` must be a JSON object schema of at most 16 KiB; prompt plus system text at most 32,000 characters.
- `GenerationResult` carries `data`, `requested_model` (the tag actually sent, so the fallback tag when one was used), the server-reported `model` (required; a response without it is `invalid_response`), `used_fallback`, wall `latency_seconds`, and Ollama's `prompt_tokens`, `output_tokens`, `load_seconds`, `eval_seconds`, `server_total_seconds` and `output_tokens_per_second`.
- `GenerationFailure.kind` is one of `disabled`, `invalid_config`, `invalid_request`, `server_unavailable`, `timeout`, `redirect`, `model_missing`, `http_error`, `response_too_large`, `invalid_response`, `invalid_json`, `truncated`. Server, network and model problems never raise.
- `model=` selects a tag explicitly and skips the fallback; `allow_fallback=False` turns it off for a call. The fallback is tried only after the server answers HTTP 404 with Ollama's exact wording for that same tag (`model '<tag>' not found`, or the older `model "<tag>" not found, try pulling it first`), so one action never spends two inferences. Any other 404, timeout, server error, incomplete body or bad output is returned as is. To record the digest of the model that answered, call `find_installed_model(result.requested_model)`.
- Identity for cache keys and records: `version()` (`GET /api/version`), `installed_models()` / `find_installed_model(tag)` (`GET /api/tags`, includes the digest) and `model_details(tag)` (`POST /api/show`: family, parameter size, quantization, format, runner, context length, capabilities, whether `think: false` is accepted). MLX builds leave quantization blank in `/api/tags`, so use `model_details` for it.
- The transport uses `http.client` directly, so environment proxies are never consulted. Any 3xx is `redirect`, classified from its headers without reading the body, and never followed. One absolute deadline covers connect, send, headers, chunk framing and body: after connecting, a watchdog shuts the socket down at the deadline. The response is complete at its last required read; completion and the watchdog exclude each other under a lock. Framing is strict: exactly one plain decimal `Content-Length` or chunked encoding, never both; conflicting, repeated or malformed lengths and chunked trailers over 8 KiB are `invalid_response`. A body shorter than declared, or a chunked body without its final blank line, is `server_unavailable`, never a success. Bodies over 1 MiB are refused. Ollama 0.40.21 sends `/api/show` chunked and the chat replies with `Content-Length`; both paths were checked live. JSON must be standard: NaN, Infinity, overflowing numbers like `1e999` and excessive nesting are rejected. Timing and token fields that are negative or implausibly large are dropped, not fatal.
- Not done here (MM-AI-003): checking `data` against the schema, evidence IDs and numbers, and the deterministic fallback text. Ollama's grammar constrains the output, but the client still treats it as untrusted.

## Installed model

| Item | Value |
| --- | --- |
| Tag | `qwen3.5:9b` |
| Digest | `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911` |
| Build | MLX runner, safetensors, `nvfp4` quantization, 9.7B parameters (9,652,759,424), family `qwen3_5`, 262,144-token context |
| Size on disk | 7,639,229,431 bytes |
| Capabilities | completion, vision, tools, thinking; `think` values `[false, true]`, default `true` |
| Ollama | 0.40.21 (Homebrew formula; deps `mlx` 0.32.5, `mlx-c` 0.8.0_1) |
| Machine | Apple M4, 10 cores, 16 GB, macOS 27.2.1; Python 3.11.4 |

On Apple silicon, Ollama 0.40.21 resolved the plain `qwen3.5:9b` tag to its MLX NVFP4 build. The ollama.com tags page listed `qwen3.5:9b` as digest `fdf5fd4cd409…` with GGUF-style variants (`9b-q4_K_M`, 6.6 GB), so the installed digest differs from the web listing. Record the digest above, not the web listing, as this machine's model identity.

## Real local smoke

`python scripts/local_llm_smoke.py --runs 3` (smoke `mm-ai-001-smoke-v1`, December 7, 2026). The synthetic prompt uses fictional Team A / Team B evidence items E1–E3. Each run checks exact keys, the favored team, well-formed IDs that cite both model items and only known IDs, and that the summary names Team A, does not name Team B, contains no reversing or negating word (for example "not" or "lose") and repeats no number absent from the evidence. Each run's reported model must match the installed tag. The report passes only if every answer passes and the server version, installed digest and `/api/show` details were all read. The word check is a heuristic for this one fixed prompt. It does not prove free text is faithful; that is MM-AI-003's job. Every recorded summary was also read by hand and says exactly "Both models favor Team A."

| Run | Condition | Wall latency | Model load | Generation | Prompt / output tokens | Output tok/s | Checks |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | First load after download | 23.52 s | 17.94 s | — | 156 / 41 | — | pass |
| 2 | Warm | 2.02 s | 0.01 s | — | 156 / 41 | — | pass |
| 3 | Warm | 1.79 s | 0.00 s | — | 156 / 41 | — | pass |
| 1 | Unloaded, files cached | 6.49 s | 4.01 s | 1.78 s | 156 / 41 | 23.0 | pass |
| 2 | Warm | 1.96 s | 0.00 s | 1.91 s | 156 / 41 | 21.5 | pass |
| 3 | Warm | 2.03 s | 0.00 s | 1.97 s | 156 / 41 | 20.8 | pass |
| 1 | After review fixes, idle-unloaded | 8.54 s | 5.32 s | 1.89 s | 156 / 41 | 21.6 | pass |
| 2 | Warm | 1.69 s | 0.00 s | 1.63 s | 156 / 41 | 25.1 | pass |
| 3 | Warm | 1.69 s | 0.00 s | 1.63 s | 156 / 41 | 25.1 | pass |

The first three rows come from the first smoke run, before the script reported `eval_duration`; the last three come from the review-fix revision, with `identity_verified: true`. Ollama unloads an idle model after 5 minutes, so a first call after a pause pays the load again. All nine answers were `{"favored_team": "Team A", "evidence_ids": ["E1", "E2"], "summary": "Both models favor Team A."}`. macOS reported 16% free memory with the model loaded.

Direct checks against the same server:

- The schema held under an adversarial prompt ("Write a short poem… Do not use JSON" with an integer-only schema returned `{"answer": 1}`), and `message.thinking` was empty with `think: false`.
- A 5-token budget returned `done_reason: "length"` with cut-off JSON; through the client, an 8-token budget returned `truncated`.
- Client outcomes on the real server (rechecked after the review fixes): missing tag `nope:1b` → `model_missing` (HTTP 404, nothing downloaded); `nope:1b` with fallback `qwen3.5:9b` → success, `used_fallback=True`, 1.74 s; closed port 11999 (IPv4 and `[::1]`) → `server_unavailable`; `model_details('nope:1b')` → `model_missing`; empty environment → `disabled`; endpoint `192.168.1.5` → `invalid_config`; 0.2 s timeout on an unloaded model → `timeout`.

No hardware or access blocker: the 9B model fits on this 16 GB M4, but leaves little free memory while loaded. The default 60 s timeout covers the measured 23.5 s first load.

## Task record

- Task ID / issue / PR: MM-AI-001 / — / [PR #32](https://github.com/michaelsainzz/MarketMind-481-Project/pull/32)
- Human owner: Michael Sainz
- Goal: install a local model and hand off a bounded, typed local LLM client for MM-AI-003.
- Acceptance criteria (declared before coding): the checks above, plus codex's scoping (loopback normalization, no proxies, zero requests at import/construction/disabled, fallback only on missing model, response size and deadline bounds).
- Tool / model / version / settings: Claude Code, Claude Opus 5.5 (implementation). Codex CLI 0.167.0 (scoping, read-only). Runtime model `qwen3.5:9b` as above.
- Starting commit: `e47defb` (main after PR #31).
- Assigned branch / worktree: `feat/mm-ai-001-local-llm` / `MarketMind-mm-ai-001`.
- Scope and constraints: no prompts, evidence envelope, caching or dashboard wiring (MM-AI-002–004). No new Python dependency. `app.py` unchanged.
- Start / end time: about 13:15–14:00 PST, December 7 (approximate, from session file times). Includes a 7.6 GB model download (about 12 min) and three review rounds.
- Elapsed / human review time: about 45 min elapsed; Michael approved the merge after reading the summary (time unknown).
- Human interventions and corrections: Michael asked for the install and implementation. Mid-task he asked whether the failing output meant a problem on his machine; it did not. The failures were the test-first steps for review fixes.
- Changes: `marketmind_dashboard/local_llm.py` (client), `tests/test_mm_ai_001_local_llm.py` (96 tests), `scripts/local_llm_smoke.py` (real smoke), `.env.example`, README, this record, STATUS/BACKLOG/PHASE-1-5 state, DECISIONS entry.
- Checks actually run, exit status, evidence: `python -m unittest tests.test_mm_ai_001_local_llm` (96 tests, OK, three consecutive runs); full `python -m unittest discover -s tests` (373 tests, OK, exit 0); `python scripts/check_repo.py` (PASS, exit 0); `git diff --check` (clean); the real smoke above (exit 0, five times; the round-2 revision ran warm at 1.73–2.30 s, 24–26 output tokens/s, with `identity_verified` and every `model_matches_installed` true); mutation spot checks (removing the loopback guard, truncation check, missing-model-only fallback, NaN rejection or smoke answer checks each made tests fail).
- Independent reviewer and findings: Codex CLI 0.167.0 (read-only), round 1 on `bb2b06c`: REQUEST CHANGES, with 2 High (deadline not absolute across headers and chunk framing; fallback on loose 404 wording and acceptance of short bodies), 4 Medium (malformed endpoints raising `ValueError`; `1e999`, nesting and huge timings escaping typed failures; smoke checks that could pass a reversed summary or failed identity; redirect body read before classification) and 1 Low (missing reported model silently replaced). Fixes in `0335f4e` came with 25 new tests, each of which failed first. Round 2 on `0335f4e`: REQUEST CHANGES. Codex resolved the JSON, redirect-body and reported-model findings. It reopened the framing gap (a chunked body missing its final blank line, conflicting or non-decimal `Content-Length`), a race between completion and the watchdog, endpoint matching (Unicode `ſ` case-folding and control characters removed by `urlsplit`), and the smoke checks (a negated summary still passed, and the reported model was not tied to the installed tag). All were fixed test-first, with 12 new tests that failed first: strict framing with a trailer cap, a lock-based `_Deadline` tested in both orderings with a controlled clock, ASCII-only matching with control characters rejected before parsing, and reversal-word and model-match smoke checks. Round 3 on `dcbbcbf`: ACCEPT. Two Low notes followed, both fixed test-first in the final commit: completion at or past the cutoff now times out even if the watchdog fires late, and an untagged name matches its `:latest` tag in `find_installed_model` and the smoke script.
- Rework cycles / first-candidate accepted: Two rework cycles; the third candidate was accepted.
- Outcome: accepted by independent review (Codex, round 3); Michael approved the merge on December 7.
- Cost / tokens: unknown.
- Final commit / PR: the head of [PR #32](https://github.com/michaelsainzz/MarketMind-481-Project/pull/32) (see the PR for the final SHA).
- Limitations / next step: the client does not validate output against the schema or evidence (MM-AI-003). The smoke is one synthetic prompt, not a quality evaluation; MM-AI-005 owns that. Latency is from one machine and depends on memory pressure. `ollama serve` must be started by hand. Ollama's `/api/show`, `/api/version` and error-format doc pages returned 404 when checked, so those response shapes come from the installed 0.40.21 server. Next: MM-AI-002 (Ready) can start; MM-AI-003 needs 001 and 002.

## Orchestration evidence

- Coordinating PM and parent task/story: Michael Sainz; Phase 1.5.
- Specialist roles / agent IDs / actual tool and model: Codex CLI 0.167.0 with the marketmind-product-manager skill, read-only scoping consultation; Claude Code (Claude Opus 5.5) implementation; a Claude web-fetch subagent read the Ollama docs.
- Worker briefs: codex was asked for the scope boundary, client interface, configuration, fallback placement, tests and records, and risks. Its answer was adopted; the implementation adds two failure kinds it did not list (`invalid_request`, `response_too_large`) and the `/api/show` lookup after the smoke showed MLX builds omit quantization from `/api/tags`.
- Separate reviewer, reviewed revision, findings and resolution/re-review: see the task record above.
