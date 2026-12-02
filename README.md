# MarketMind — NBA Winner Forecasts

CPSC 481 project by Michael Angelo Sainz, Jeremy Pham, and Dustin Demetria.
**Course release target: Tuesday, December 8, 2026.**

MarketMind aims to help people make evidence-based decisions about prediction
markets. It starts with NBA winner contracts on Kalshi. The longer-term goal is
for a research agent to gather and cite timely evidence, compare statistical
forecasts with market prices, and explain uncertainty and risk across a slate.
Users could then compare hypothetical allocations, including holding cash, in
a paper-only portfolio. Other prediction-market domains are a future ambition.

**December 8 course release (Phase 0).** Complete a chronological NBA-only Elo
baseline and verify it through the Streamlit dashboard and timestamped
evaluation export. The dashboard on main already replays a saved matchup and
shows live NBA scores and available Kalshi asks. The CLI logs pregame
observations and evaluates them against NBA finals. Elo is still pending, so
the checked-in replay and current live view can show quotes without a forecast.

- [Course scope and post-MVP roadmap](docs/PROJECT.md)
- [Current handoff and active tasks](docs/STATUS.md)
- [Verified NBA and Kalshi data sample](docs/tasks/NBA-001.md)
- [Agent instructions](AGENTS.md) and [PM coordination](docs/ORCHESTRATION.md)
- [Evaluation plan](docs/EVALUATION.md)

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
API keys or a network connection after installation. The saved observation
has market prices but does not contain an Elo forecast. The source links are
optional and open the public data sources separately.

Choose **Live today** at the top of the page to read today's NBA scoreboard
and the matching Kalshi `KXNBAGAME` events (public, read-only, no keys). The
view refreshes about every 15 seconds while it is open and shows the NBA game
status, available scores and their observation time. In-game Kalshi asks
appear separately from the pregame comparison, with their own observation
time. **Refresh live data** requests an immediate update.

Run checks with `python -m unittest discover -s tests -v`.

## Log and evaluate pregame observations (NBA-003)

```sh
python -m marketmind_dashboard.cli snapshot            # append today's live pregame observations
python -m marketmind_dashboard.cli snapshot --replay   # log the saved Dec 1 replay (excluded from results by default)
python -m marketmind_dashboard.cli evaluate --out output/results.csv
```

Observations go to `data/observations.csv`. Run `snapshot` before tipoffs.
When appending to a legacy log, the command preserves existing rows and adds a
blank collection-start field for those rows. Each metric uses its latest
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
