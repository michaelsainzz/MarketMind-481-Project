# MM-AI-005 — Quality assurance

- **Task ID / issue / PR** — MM-AI-005, assigned in the [Phase 1.5 plan](../product/PHASE-1-5.md). No separate issue or PR for this worktree pass.
- **Human owner** — Michael Sainz.
- **State** — In review.
- **Goal** — Audit the integrated dashboard's saved pregame insights and final recaps, verify supported claims and failure behavior, and compare the readability of selected statements with the full template.
- **Acceptance criteria** — Trace displayed claims to evidence and independently recompute numeric values. Require zero unsupported accepted factual claims. Check wrong games, late observations, stale quotes, missing data or model, invalid output, timeouts and cache behavior. Report denominators, dispositions, latency and paired readability for mock and real sample paths. Publish reproducible, public-data examples and obtain separate review before acceptance.
- **Tool / model / version / settings** — Codex implemented the QA harness and this evidence pass. Claude coordinated and executed the real run. Gemini via agy supplied the readability method. Exact coding-agent models and versions are unknown. QA used Python 3.11.4 with the project dashboard environment (Streamlit 1.67.0). The report records prompt `mm-ai-003.prompt.v1`, response `mm-ai-003.response.v1`, and insight `mm-ai-003.insight.v1`. Real inference used Ollama 0.40.21 with `qwen3.5:9b`, digest `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911`, on an Apple M4 with 16 GB RAM.
- **Starting commit** — `0e843eb`.
- **Assigned branch / worktree** — `feat/mm-ai-005-quality-assurance`, worktree `MarketMind-mm-ai-005`.
- **Scope and constraints** — Bundled public NBA/Kalshi replay, reviewed experimental freeze and synthetic variants. Read-only evidence, no forecast-skill evaluation, and no commits in this pass. The Markdown artifacts contain public-fixture summaries, synthetic labels, model metadata and case dispositions. The saved source report and published renderings were checked for credentials, private paths and contact information.
- **Start / end time** — December 7, 2026, about 21:40 PST. End time unknown until review completes.
- **Elapsed / human review time** — Actual task and human review time unknown until review completes. Planned effort was 30–60 min. The separately timed real run took 1 min 43 s.
- **Human interventions and corrections** — The second-pass brief requested a readability comparison, public evidence artifacts, and consistent review status, and supplied provenance for the saved real run.
- **Changes** — Added the independent checker, declared QA cases and JSON/Markdown reports. The audit checks evidence bindings and visible text against saved forecasts, quotes, inputs, coefficients and finals. The readability pass adds per-case metrics, paired summaries, a hand-computed regression test, and a saved-report rendering path.

## Defects found and fixed

1. Recap winner-probability and Brier claims omitted the raw saved forecast evidence ID. Both now cite the forecast row alongside the result and grading rows.
2. During a results-feed outage, a saved final could be reused before its observation time. The recap now withholds it when the requested as-of time precedes that observation.

## Declared sample and adverse coverage

The eight paired cases were the IND at CLE replay pregame and replay final, a live-shifted pregame, model disagreement, an exact tie, a missing experimental forecast, withheld contributions and imputed inputs. The two run artifacts give each case's disposition, selections and metrics.

Both runs recorded the same 29 scripted adverse cases and dispositions.

| Disposition | Count | Cases |
| --- | ---: | --- |
| Rejected | 11/29 | Malformed JSON, fabricated claim, wrong value, wrong sign, wrong team, unknown evidence ID, extra free text, duplicate claim, too many claims, cross-game final envelope, wrong YES contract |
| Fallback | 2/29 | Timeout, configured local model missing |
| Abstained | 5/29 | Wrong-game NBA result, missing saved snapshot, unavailable final, future final, cached final observed in the future |
| Blocked | 11/29 | Save at tipoff, save after tipoff, wrong game at live save, NBA status started, stale quote, inactive quote, cache hit, second display rerun, evidence cache invalidation, model cache invalidation, prompt-version cache invalidation |
| Unexpected acceptance | 0/29 | Zero |

The cache cases produced 2 hits and 3 misses out of 5. Each run had 19 fallback outputs, including 8 explicit template runs, 9 after response rejection and 2 after timeout or missing model. Statement and notice totals include returned outputs from both sample paths and the adverse cases.

## Scripted mock results

Eight of eight scripted selections were accepted across 16 paired sample outputs. The audit supported 283/283 statements and 141/141 notices, with zero unsupported statements and zero other findings. Adverse acceptance was 0/29. The saved artifact omits latency to support byte-for-byte regeneration. The default CLI reports labeled mock timing. [Mock report](../examples/mm-ai-005-qa-mock.md)

## Real local results

Claude ran the enabled Ollama sample outside the sandbox on December 7, 2026. Exit 0, wall time 1 min 43 s. All 8/8 sample attempts were accepted across 16 paired sample outputs. The audit supported 297/297 statements and 141/141 notices, with zero unsupported statements and zero other findings. Adverse acceptance was 0/29 in the scripted portion. The first model request took 26.2 s cold and the remaining seven took 4.0–13.8 s. The saved JSON predates these metrics. Codex recovered each statement's slot from an exact match to the versioned fixture catalog and checked the recovered optional claims against the saved selection. [Real run report](../examples/mm-ai-005-qa-llm.md)

## Readability comparison

Values are means [min–max] across eight paired cases in each run. Coverage and redundancy are fractions. Reading time uses 200 words per minute. Per-case counts and method are in both artifacts.

| Metric | Scripted selection | Ollama selection | Full template, both runs |
| --- | ---: | ---: | ---: |
| Statements | 6.75 [3–8] | 8.50 [3–10] | 10.62 [3–12] |
| Words | 161.38 [74–224] | 207.12 [74–274] | 262.62 [74–344] |
| Reading seconds | 48.41 [22.20–67.20] | 62.14 [22.20–82.20] | 78.79 [22.20–103.20] |
| Length ratio | 0.64 [0.36–1.00] | 0.81 [0.57–1.00] | Reference |
| Flesch Reading Ease | 73.66 [63.62–92.35] | 77.42 [69.33–92.35] | 74.58 [65.98–92.35] |
| Core coverage | 1.00 [1.00–1.00] | 1.00 [1.00–1.00] | 1.00 [1.00–1.00] |
| Extra coverage | 0.41 [0.22–1.00] | 0.69 [0.44–1.00] | 1.00 [1.00–1.00] |
| Redundancy | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] |

This is a tiny sample with one local model and no human-subject data. Shared statements use identical wording. Only selection, length and order differ. Flesch is a surface proxy and moves here only with which sentences are kept. The comparison establishes neither statistical significance nor better comprehension or clearer LLM prose.

## Checks actually run

Checks used Python 3.11 with `TMPDIR="$PWD/tmp"`.

| Command | Exit and evidence |
| --- | --- |
| `python -m unittest tests.test_mm_ai_005_quality -v` | 0. All 10 tests passed, including metric math and pairing. |
| `python -m unittest discover -s tests` | 1. Of 514 tests, 28 existing real-transport tests were blocked by sandbox socket-bind permissions. |
| Same discovery excluding `RealTransportTest` and `RealTransportHttp11Test` | 0. All 486 remaining tests passed. |
| `python scripts/check_repo.py` | 0. Repository foundation checks passed. |
| `git diff --check` | 0. No whitespace errors. |
| `python -m marketmind_dashboard.insight_qa` | 0. Mock report passed. |
| Mock artifact regeneration and `cmp` | 0. Byte-for-byte match after omitting timings. |
| Saved real report conversion to Markdown and JSON | 0. Recovered metrics for all eight cases. |
| Enabled Ollama command below | 0. Executed by Claude outside the sandbox. |

```sh
export TMPDIR="$PWD/tmp"
python -m marketmind_dashboard.insight_qa --omit-latency --out docs/examples/mm-ai-005-qa-mock.md
python -m marketmind_dashboard.insight_qa --json --out tmp/mm-ai-005-mock.json
MARKETMIND_LLM_ENABLED=true python -m marketmind_dashboard.insight_qa --llm --json --out tmp/mm-ai-005-llm.json
python -m marketmind_dashboard.insight_qa --from-json tmp/mm-ai-005-llm.json --out docs/examples/mm-ai-005-qa-llm.md
python -m marketmind_dashboard.insight_qa --from-json tmp/mm-ai-005-llm.json --json --out tmp/mm-ai-005-llm-readability.json
```

The real Markdown artifact was generated from Claude's original saved JSON. Re-rendering that run requires retaining the original file. Running Ollama again produces a new observation.

## Review and handoff

- **Independent reviewer and findings: pending (agy)**
- **Rework cycles / first-candidate accepted** — One requested implementation follow-up. First-candidate acceptance awaits independent review.
- **Outcome** — Pending review.
- **Cost / tokens** — Unknown.
- **Final commit / PR** — No commit or PR. Changes remain in the assigned worktree.
- **Limitations / next step** — Independent review of the integrated diff and evidence, then an unrestricted full-suite run for the socket-based tests. The saved local run covers this declared fixture sample.

## Orchestration evidence

- **Coordinating PM and parent task/story** — Claude coordinated MM-AI-005 for the Phase 1.5 recap and insight generator. Michael Sainz owns the task.
- **Specialist roles / agent IDs / tools** — Codex implemented the worktree changes. Claude ran the local Ollama verification. Gemini via agy provided the readability method. Agent IDs and exact coding-agent versions are unknown.
- **Worker briefs** — Codex implemented the dashboard QA, fixed the two discovered defects, and produced reports and regression checks in the assigned worktree. Claude exercised the declared sample with the installed local model. Gemini supplied surface metrics for comparing the selection with the template.
- **Worker branches/worktrees and returned artifacts** — Codex used the assigned branch and worktree. Claude supplied `tmp/mm-ai-005-llm.json`. Gemini supplied the methodology in the second-pass brief. No worker commits were used.
- **Parallel tasks / dependencies / unavailable capabilities** — The real run followed the initial harness and preceded metric generation. No parallel edits were used in this pass. The sandbox blocks transport test socket binds.
- **Integrated revision and checks** — The uncommitted worktree at base `0e843eb` contains both defect fixes, the paired reports and the mock and saved real-run evidence. The check results are recorded above.
- **Separate reviewer, revision and findings** — agy review of the integrated candidate is pending. No findings or re-review have been recorded.
- **Stop/retry decisions** — Reused the saved local report and verified its selections against the fixture catalogs. Used the existing dashboard environment after the bare interpreter failed to import Streamlit. The sandbox socket checks remain for an unrestricted run.
