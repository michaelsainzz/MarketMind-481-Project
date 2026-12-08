# MM-AI-003 — Insight generation

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P0 | Complete — merged in [PR #35](https://github.com/michaelsainzz/MarketMind-481-Project/pull/35) after separate Codex review | 45–60 min | MM-AI-001 and MM-AI-002 |

## Codex assignment

Create pregame and postgame prompts, structured responses and factual grounding rules. Consume the context builder’s records through the local client. Hand off a generation function that returns validated claims with evidence IDs or a deterministic plain-English fallback. Keep scores, probabilities and comparisons in Python.

## Acceptance checks

Test upcoming and final games, forecast disagreement, ties, unavailable contributions and a missing final. Reject unknown IDs, invented facts, unsupported causal claims, wrong signs or units and mismatched values. Check that postgame prose uses the saved forecast and that timeout or validation failure yields a faithful fallback.

## Design as implemented

The language model never writes a fact. `marketmind_dashboard/insights.py` (standard library only) turns one validated MM-AI-002 snapshot into a **catalog** of typed claims. Each claim names its evidence IDs and exact values, and Python writes its sentence. Python always shows the **core** claims. The model's job is editorial: add 1 to 4 **optional** catalog claims and put them in order, as JSON. An answer is accepted only if every claim is identical to an optional catalog claim (the order of evidence IDs is free). Free text, extra fields, unknown claim types, unknown evidence IDs, a repeated core claim and any mismatched sign, unit, team or value reject the whole answer.

- **Core.** Pregame: each available forecast, the model comparison, the largest verified input contribution, and each model's market comparison for its own favorite's ask (when comparable). Postgame: the result, each saved pick's grade, and each model's probability for the winner at its saved cutoff. Coverage therefore never depends on the model's choices.
- **Claim types.** Pregame: `forecast` (one per available model), `model_agreement` (experimental minus Elo, signed, for the shared favorite or the home team when the models disagree), `contribution` (verified contributions only, largest first, signed home log-odds compared with the training average), `imputed_input`, `feature` (raw inputs, offered only when contributions are withheld), `market_comparison` (the saved edge, before fees and slippage), `quote` (an ask that was not compared, with its reason). Postgame: `final_result`, `favorite_result`, `winner_probability` and `brier` per model, plus the saved `forecast` and `model_agreement` claims. Postgame never offers contributions, features or market claims, and never gives a reason for the outcome.
- **Values.** Probabilities as percent to one decimal, percentage points signed to one decimal, asks in cents as saved, contributions signed to three decimals, Brier error to three decimals, scores as winner-loser. All rounding is half-up in `Decimal`. Equality and direction come from the exact value: a nonzero gap that rounds to 0.0 keeps its sign ("+0.0") and reads "less than 0.1 percentage points", and two exact 50% forecasts agree that the game is even.
- **Notices.** Shown with every insight and never chosen by the model: replay or saved-before-tipoff provenance, the experimental model's calibration status, contributions are not causal, asks are prices and not advice, every missing-evidence reason, withheld contributions, and (postgame) that the recap does not explain the outcome.
- **Gates.** A pregame insight refuses a final. A postgame recap needs a final that MM-AI-002 derived from this exact snapshot (new `game_context.check_final`); otherwise `InsightError`. No final means an `unavailable` insight with the reason from `resolve_final`, and nothing is generated.
- **Prompt.** A fixed system prompt per recap type (`mm-ai-003.prompt.v1`) and a user prompt that holds only the game heading, the core sentences ("Already shown") and the optional claims (claim JSON plus its preview sentence). No URLs, tickers, raw envelope, hashes or provider text reach the model; team names come from MM-AI-002's tricode table and input labels from the code. The Ollama `format` schema is closed and its enums come from the optional claims. One request per insight: the client's configured fallback tag is never tried (`allow_fallback=False`), and no request is sent when there is nothing optional to choose.
- **Fallback.** No client, the client switched off, server unavailable, timeout, model missing, malformed or truncated output, a rejected answer, a client exception or nothing to choose: the insight renders every catalog claim (core, then optional) with a reason code and text. Notices are identical either way.

## Handoff for MM-AI-004 and MM-AI-005

```python
from marketmind_dashboard import game_context as gc, insights
from marketmind_dashboard.local_llm import OllamaClient

client = OllamaClient.from_env()                       # off unless MARKETMIND_LLM_ENABLED=true
pre = insights.generate_insight(record, client=client)  # pregame (default); one bounded request at most
final, reason = gc.resolve_final(record, games)
post = insights.generate_insight(record, recap_type="postgame", final=final,
                                 final_reason=reason, client=client)  # pass one of final / final_reason
post.source        # "llm" | "fallback" | "unavailable"
post.statements    # (Statement(claim, text), ...): core claims, then the model's choices
post.notices       # (Notice(code, text, evidence), ...) always shown
post.reason, post.reason_text, post.model, post.latency_seconds
post.as_dict()     # JSON-serializable
key = insights.cache_key(evidence_sha256=record.sha256, recap_type="postgame", final_sha256=final.sha256,
                         catalog_sha256=post.catalog_sha256,
                         model="qwen3.5:9b@<digest>")  # or insights.DETERMINISTIC_MODEL
```

- Text is plain and unescaped; the dashboard must display it as text, not HTML or Markdown.
- `cache_key` covers the evidence hash, recap type, final hash, the catalog fingerprint (every offered claim, sentence and notice, so a catalog that differs by environment, such as contributions withheld without the freeze, never reuses an answer), the actual model identity and the prompt, response-schema and insight versions. `Insight.model` is the tag Ollama reported; MM-AI-004 resolves the digest (from `OllamaClient.installed_models`) and owns retention, the tipoff recheck and the no-inference-on-refresh rule.
- `build_catalog`, `build_prompt`, `response_schema` and `validate_response` are public for re-validating a cached answer and for MM-AI-005's adversarial cases.

## Reproducible example (offline, saved Dec 1 replay)

```sh
python -m marketmind_dashboard.cli snapshot --replay --log /tmp/mm/obs.csv --context-dir /tmp/mm/ctx
python -m marketmind_dashboard.cli context --game 0022600319 --mode replay --context-dir /tmp/mm/ctx \
    --schedule-file docs/examples/nba-results-2026-12-01.json
python -m marketmind_dashboard.cli insight --game 0022600319 --mode replay --context-dir /tmp/mm/ctx
MARKETMIND_LLM_ENABLED=true python -m marketmind_dashboard.cli insight --game 0022600319 --mode replay \
    --context-dir /tmp/mm/ctx --postgame --llm
```

Accepted local-model pregame output on December 7, 2026. Sentences 1–6 are the core; the model added 7–10. Every sentence and number is Python's:

1. Elo gave the Cleveland Cavaliers (CLE) a 64.4% chance to beat the Indiana Pacers (IND), as of its 2026-12-01 22:54 UTC cutoff.
2. The experimental model gave the Cleveland Cavaliers (CLE) a 59.7% chance to beat the Indiana Pacers (IND), as of its 2026-12-01 22:54 UTC cutoff.
3. Both models favored CLE; the experimental model gave CLE 4.7 percentage points less than Elo.
4. Elo home log-odds was +0.592; in the experimental model, compared with the training average, it moved the forecast toward CLE by 0.243 home log-odds.
5. The CLE YES ask was 55 cents. Elo's 64.4% for CLE is 9.4 percentage points above that ask, before fees and slippage.
6. The CLE YES ask was 55 cents. The experimental model's 59.7% for CLE is 4.7 percentage points above that ask, before fees and slippage.
7. Win rate, last 10 (home − away) was +0.10 as a fraction of games; in the experimental model, compared with the training average, it moved the forecast toward IND by 0.136 home log-odds.
8. Point differential, last 10 (home − away) was +1.9 points per game; in the experimental model, compared with the training average, it moved the forecast toward CLE by 0.082 home log-odds.
9. The IND YES ask was 47 cents. Elo's 35.6% for IND is 11.4 percentage points below that ask, before fees and slippage.
10. The IND YES ask was 47 cents. The experimental model's 40.3% for IND is 6.7 percentage points below that ask, before fees and slippage.

Notes shown with it: replay backtest, experimental model status, contributions not causal, asks not advice, Elo ratings not captured. The postgame recap's core reported the final (IND 124, CLE 107), both saved picks (CLE, did not win) and both winner probabilities at the saved cutoff (Elo 35.6%, experimental 40.3%); the model added both saved forecasts, the model comparison and Elo's Brier error (0.414). One game is an example, not evidence of accuracy.

## Task record

- Task ID / issue / PR: MM-AI-003 / [PR #35](https://github.com/michaelsainzz/MarketMind-481-Project/pull/35)
- Human owner: Michael Sainz
- Goal: grounded pregame insights and postgame recaps from MM-AI-002 evidence through the MM-AI-001 client, with a faithful deterministic fallback.
- Acceptance criteria (declared before coding): the acceptance checks above, read against contract steps 3–5 of the [Phase 1.5 plan](../product/PHASE-1-5.md). Michael asked for a separate Codex review that also verifies alignment with the overall goal.
- Tool / model / version / settings: Claude Code, Claude Opus 5.5 (implementation); Codex CLI 0.167.0 (separate review), model as configured locally (unknown). Local inference: Ollama 0.40.21, `qwen3.5:9b` (MLX nvfp4, digest d63f830f28d5, 9.7B), Apple M4 with 16 GB, client defaults (temperature 0, seed 481, 512 output tokens, 60 s timeout).
- Starting commit: 30b4c19 (main after PR #34).
- Assigned branch / worktree: `feat/mm-ai-003-insight-generation`, worktree `MarketMind-mm-ai-003`.
- Scope and constraints: no dashboard changes (MM-AI-004), no end-to-end QA sample (MM-AI-005), no new dependency, no network in tests, no CSV change. Michael said to ignore the rough effort estimate.
- Start / end time: 2026-12-07, about 20:05 to 20:40 PST.
- Elapsed / human review time: about 35 minutes of agent time including two Codex review rounds (planning estimate 45–60 min, which Michael said to ignore); human review pending.
- Human interventions and corrections: none.
- Changes: `marketmind_dashboard/insights.py` (new), `tests/test_mm_ai_003_insights.py` (new, 34 tests), `marketmind_dashboard/game_context.py` (public `check_final`), `marketmind_dashboard/cli.py` (`insight` command; shared snapshot selection), this record, STATUS, BACKLOG, PHASE-1-5 and DECISIONS.
- Checks actually run, exit status, evidence (project venv, Python 3.11): `python -m unittest tests.test_mm_ai_003_insights` 40/40 OK; `python -m unittest discover -s tests` 469/469 OK (429 before); `python scripts/check_repo.py` PASS; `git diff --check` clean; the reproducible example above, exit 0. Mutation check: 18 deliberate breaks (each round-1 fix reverted, core claims accepted, picks not appended, notices outside the catalog hash, catalog membership, unknown IDs, pregame refusing finals, final binding, duplicates, extra fields, unverified contributions, contribution direction, client-exception containment) each failed the focused suite. Real local inference (an uncommitted smoke script calling `build_prompt`, `OllamaClient.generate` and `validate_response`, three runs per recap type, final design): pregame 3/3 accepted, 19.3 s cold then about 8 s, 1,286 prompt and 287 output tokens, identical picks; postgame 3/3 accepted, 11.0 s cold then 6.4 s, 906 prompt and 222 output tokens, identical picks. First design (up to 8 claims chosen from the full catalog): 6/6 accepted but 496–509 of 512 output tokens and 1 of 3 pregame runs chose differently.
- Independent reviewer and findings: Codex CLI 0.167.0, `codex exec -s read-only`, asked to check the acceptance checks, grounding, handoff and alignment with the Phase 1.5 outcome and MarketMind's goal. Round 1 (REQUEST CHANGES) on 5e1d8ed: postgame could omit the saved winner probabilities; a forecast-only pregame passed without drivers or market comparisons; a gap that rounded to 0.0 read as equality and two exact ties read as disagreement; a missing model could spend a second request on the client's fallback tag. Alignment: selection of Python-rendered claims judged a faithful reading of contract step 4. Round 2 (**ACCEPT**) on 1c670c1: all four fixed with failing-without-fix tests, no new findings; alignment confirmed, with readability left to MM-AI-005. Optional suggestion not taken: narrowing the schema's evidence-ID enum to IDs in optional claims (exact claim validation already rejects them, and the wider enum keeps unknown-ID rejection testable). Codex's sandbox could not create temporary directories, so it ran 35 of 40 focused tests; the full suite, mutation run and real inference are implementer evidence.
- Rework cycles / first-candidate accepted: 1 rework cycle; first candidate not accepted.
- Outcome: accepted by separate review; merged with Michael's OK ("merge it as long as it's functional, accurate, and effective for the goal").
- Cost / tokens: unknown.
- Final commit / PR: reviewed code at 1c670c1; [PR #35](https://github.com/michaelsainzz/MarketMind-481-Project/pull/35).
- Limitations / next step: The model only adds and orders optional claims; v1 shows no model-written prose, so the LLM's added value over the fallback is choosing which further facts to show. MM-AI-005 should compare readability. Output is not guaranteed identical across runs: in the first design (8 claims), 1 of 3 pregame runs chose differently despite temperature 0 and a fixed seed; in the final design 6 of 6 runs matched. MM-AI-004's cache pins what a user sees. Latency on the M4 is about 8 s warm and 13–19 s cold for pregame, 6 s warm and 10–11 s cold for postgame; output (222–287 tokens) fits the client's 512-token default. Elo has no input breakdown because its ratings are not captured. English only. Next: MM-AI-004 wires `generate_insight` and `cache_key` into the matchup view.
