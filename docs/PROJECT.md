# MarketMind product direction and December 8 scope

MarketMind's product goal is agentic predictive analytics and decision support
for prediction markets, beginning with NBA winner contracts on Kalshi. A user
should be able to see what the data supports, how a forecast compares with the
market, and where uncertainty warrants a skip. The product hypothesis is that
timely NBA data and auditable research improve forecasts or decisions on
comparable opportunities. Measure the contribution of each component before
claiming an improvement.

A future paper user with a hypothetical $1,000 budget could inspect the eligible
NBA slate, review forecasts and their evidence, and compare simulated allocations
and downside with holding cash. NBA is the first domain. Reusable market,
evidence, and evaluation interfaces could support other Kalshi categories once
their data and settlement rules are validated. The
[November proposal](product/BRIEF.md) records the earlier broad-market design.

## December 8 course release (Phase 0)

Complete and verify the existing NBA pregame winner forecast path for the
December 8, 2026 submission. Integrate the chronological Elo baseline with
the existing live NBA/Kalshi integration, dashboard and evaluation export,
then demonstrate the combined path with reproducible evidence.

## Demo

A user opens one Streamlit page, selects an NBA matchup before tipoff, and
sees each team's estimated win probability, the favorite, and the NBA inputs
behind the estimate. When a matching Kalshi team-winner contract is available,
show the YES ask in cents, the team it represents, the contract ticker and
link, and the observation time. Keep forecast probabilities and market prices
distinct. A clearly labeled replay runs from a saved pregame snapshot. Live
mode also shows updating NBA scores and separately labeled in-game Kalshi
asks when available. In-game prices are excluded from pregame evaluation.

## Release requirements

- Use NBA schedule and final scores for the model. Start with one deterministic
  Elo baseline and document its initialization, update, and venue handling.
  Use only completed NBA games available before the forecast cutoff. Kalshi
  supplies the comparison price and is excluded from Elo inputs.
- Match on both teams and the NBA schedule date, map the contract's actual
  YES team, and validate the winner rule. Use verified NBA tipoff and game
  status as the pregame gate. Kalshi contract close can occur after tipoff.
- Preserve source URLs and observation times. Show missing or unmatched
  markets as unavailable. Exclude ambiguous matches and games already
  underway from live pregame comparisons. Label replay clearly with its date.
- Export timestamped forecasts and eventual outcomes to CSV. Capture a small
  evaluation sample and report sample size, winner accuracy, and limitations.
  Compare to the market favorite only on games with comparable pregame
  observations, documenting the price basis and handling ties or absent quotes.
- The app starts from a clean install with a documented command and demo data.
  A separate reviewer checks the integrated path, matching and pregame cutoff
  before release. See [status](STATUS.md) for the active work queue.

## Course release boundaries

For December 8, defer other sports and markets, NBA spreads and player props,
the watchlist, scheduled scans, paper portfolio, and 30-day experiment.
The optional one-contract local ledger already on main is a limited experiment. The
release is read-only. A bounded LLM explanation is a conditional addition
if the course requires runtime LLM use and provider access is confirmed.
Keep model inputs, predictions, and numerical calculations in Python. If the
runtime explanation ships, it can summarize the existing forecast and cite the
recorded inputs and Kalshi observation. The forecast and market comparison
remain available when the explanation is unavailable.

## Delivery checkpoints

| Target | Deliverable |
| --- | --- |
| Dec 1 evidence | Public feeds, exact matchup and final-score availability recorded in NBA-001. Shared matching, replay and live integration merged through PRs #4 and #9 |
| Dec 2–3 target | Implement NBA-006 Elo and wire it into the dashboard and CLI. Prepare NBA-005 rehearsal and sample collection in parallel |
| Dec 4 | Integrate and review a working end-to-end matchup |
| Dec 5–6 | Capture pregame forecasts, log resolved games, and prepare replay |
| Dec 7 | Freeze features, verify a fresh install, and rehearse live and replay modes |
| Dec 8 | Submit and present the tested release |

Suggested areas of ownership: Dustin for data and matching, Michael for forecast
and evaluation, Jeremy for Streamlit. The PM coordinates integration and separate
review. The team confirms individual assignments.

## Proposed post-MVP delivery sequence

See the active [Phase 1 model plan](product/PHASE-1.md).

Phases express dependencies and validation goals. Dates, staffing and provider
access depend on team confirmation. Evaluation design starts alongside data
planning and prospective collection begins after the full protocol is ready.

| Phase | Deliverable and exit evidence |
| --- | --- |
| 1. NBA data and first learned forecast | Audit historical coverage, build pregame team features, and run the first supervised comparison against Elo. Plan a separate experimental dashboard forecast alongside **Elo Win Forecast**. |
| 1.5. Automated Game Recap & Insight Generator | Approved optional local explanation layer over existing forecasts, as-of snapshots and verified finals; [plan](product/PHASE-1-5.md). Does not change Phase 0, model qualification or deferred carry-over. |
| Pre-2. Phase 1 carry-over | Finish the Phase 1 evidence: a frozen prospective record, the v2 calibration confirmation on the full 2026–27 season and schedule-history inputs. See [Pre-Phase 2](product/PRE-PHASE-2.md). |
| 2. Advanced statistics | Expand the Phase 1 experiment with verified box-score and player/context inputs and more expressive NBA-only models. Report calibration, coverage and uncertainty on chronological holdouts. |
| 3. Market-informed forecasts | Evaluate a separately labeled quote-informed model against NBA-only variants and a quote-only benchmark on matched games and decision times. Preserve raw asks separately. |
| 4. Runtime research agent | Start with one bounded tool-calling workflow for approved sources. Record citations, timestamps, tool calls and stop reasons. Test its incremental contribution with and without research. |
| 5. Market-wide NBA analysis | Analyze the eligible NBA slate on demand with auditable inclusion, freshness, coverage and skip reasons. |
| 6. Paper portfolio and risk | Simulate budget allocation and holding cash under explicit exposure, fill, fee, liquidity and settlement assumptions. Reconcile the ledger and test adverse scenarios. |
| 7. System evaluation | Report forecast skill, calibration, research quality and simulated risk/returns against declared baselines. Separate backtests from prospective outcomes. |

The runtime research agent is a product capability. Development agents
coordinate repository work through [ORCHESTRATION.md](ORCHESTRATION.md).
Deterministic code owns probability and portfolio calculations. See the
[active backlog](product/BACKLOG.md) and [evaluation protocol](EVALUATION.md).
