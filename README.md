# MarketMind — NBA Winner Forecasts

CPSC 481 project by Michael Angelo Sainz, Jeremy Pham, and Dustin Demetria.
**Course release target: Tuesday, December 8, 2026.**

MarketMind aims to help people make evidence-based decisions about prediction
markets. It starts with NBA winner contracts on Kalshi. The longer-term goal is
for a research agent to gather and cite timely evidence, compare statistical
forecasts with market prices, and explain uncertainty and risk across a slate.
Users could then compare hypothetical allocations, including holding cash, in
a paper-only portfolio. Other prediction-market domains are a future ambition.

**December 8 course release (Phase 0).** The dashboard and snapshot CLI
use a chronological NBA-only Elo baseline for pregame winner forecasts.
Live NBA scores and available Kalshi asks remain separate from model
probabilities. The combined release rehearsal and prospective sample are
tracked in [NBA-005](docs/tasks/NBA-005.md).

- [Course scope and post-MVP roadmap](docs/PROJECT.md)
- [Current handoff and active tasks](docs/STATUS.md)
- [Verified NBA and Kalshi data sample](docs/tasks/NBA-001.md)
- [Agent instructions](AGENTS.md) and [PM coordination](docs/ORCHESTRATION.md)
- [Evaluation plan](docs/EVALUATION.md)
- [Phase 1.5 automated game recap plan (in progress)](docs/product/PHASE-1-5.md)
- [Phase 1 historical data and feature contract](docs/product/MM-901-CONTRACT.md)

## Run the offline dashboard

From the repository root, install once with Python 3.11:

```sh
python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate (use python, not python3.11)
python -m pip install -r requirements-dashboard.txt
```

Then launch:

```sh
python -m streamlit run app.py --browser.gatherUsageStats false
```

The app reads the checked-in Dec 1 Pacers–Cavaliers snapshot and runs without
API keys or a network connection after installation. The historical Kalshi
asks were observed before tipoff. The Elo forecast is a labeled backtest
reconstructed from a later NBA schedule capture. The
[model and data rules](docs/tasks/NBA-006.md) describe the cutoff and
eligible finals.

Choose **Live today** at the top of the page to read today's NBA scoreboard
and the matching Kalshi `KXNBAGAME` events (public, read-only, no keys).
When a game is scheduled and before tipoff, the app reads NBA season results
to compute Elo. The view refreshes about every 15 seconds while it is open and shows the NBA game
status, available scores and their observation time. In-game Kalshi asks
appear separately from the pregame comparison, with their own observation
time. **Refresh live data** requests an immediate update.

HTTPS requests use the `certifi` certificate bundle installed with the
dashboard requirements, so Live today also works on Python builds that ship
without system certificates (such as the python.org macOS installer). Set
`SSL_CERT_FILE` or `SSL_CERT_DIR` before launching to use a different trust
store.

Run checks with `python -m unittest discover -s tests -v`.

### Experimental forecast (MM-908)

Below **Elo Win Forecast**, a separate **Statistical Win Forecast
(Experimental)** panel shows the MM-902 logistic model (`nba-logistic-full-v1`)
for the same game, cutoff and NBA history, with its inputs and their
availability. It is experimental: it improved Brier score on the 2025–26
holdout but missed the calibration gate. The reviewed freeze's fitted
coefficients ship with the repository in
`marketmind_dashboard/models/mm902-58b2c748765ce3b8-frozen.json`, so the panel
works in a fresh clone with no setup. To use another copy, set
`MARKETMIND_MM902_FROZEN` to its path. Only freeze `58b2c748765ce3b8…` is
accepted; anything else shows a reason in the panel, and everything else works
unchanged. The row-level holdout forecasts and results stay private. `snapshot` then also logs the
experimental forecast, and `evaluate` reports Elo versus experimental
separately from market results. Details: [MM-908](docs/tasks/MM-908.md).

### Optional local LLM (MM-AI-001)

`marketmind_dashboard/local_llm.py` is a bounded client for a local
[Ollama](https://ollama.com) server, the base for the Phase 1.5 game recaps.
It is off by default, accepts only loopback endpoints, never downloads models
and is not yet used by the dashboard, so nothing above needs Ollama. To try it:
`brew install ollama`, `ollama serve`, `ollama pull qwen3.5:9b` (about 7.6 GB),
then `python scripts/local_llm_smoke.py`. Setup, settings and the measured
smoke result: [MM-AI-001](docs/tasks/MM-AI-001.md).

## Log and evaluate pregame observations (NBA-003)

```sh
python -m marketmind_dashboard.cli snapshot            # append today's live pregame observations
python -m marketmind_dashboard.cli snapshot --replay   # log the saved Dec 1 replay (excluded from results by default)
python -m marketmind_dashboard.cli evaluate --out output/results.csv
```

Observations go to `data/observations.csv`. Run `snapshot` before tipoffs.
Forecast rows include both probabilities, model version, cutoff and the
history source and observation time. Older logs remain readable and gain
blank values for newly added fields on append. Each metric uses its latest
eligible pregame observation per game and scores it after the NBA result is
final.

For the separate local simulation, run
`python -m marketmind_dashboard.cli paper --edge 0.05 --out output/paper.csv`.
It uses logged model forecasts and simulated fills. Fees, slippage and ask size
are outside the simulation. The December 8 release defers the paper portfolio.

## Start here

Use Python 3.11+ and run `python3.11 scripts/check_repo.py` from the repository
root to verify the foundation. The public data reads tested for this MVP do not
require API keys. The [development guide](docs/DEVELOPMENT.md) points to the
current build tasks. November's broad Kalshi proposal is retained as history.
