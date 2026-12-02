# MarketMind — NBA Winner Forecasts

CPSC 481 project by Michael Angelo Sainz, Jeremy Pham, and Dustin Demetria.
**Course release target: Tuesday, December 8, 2026.**

MarketMind forecasts NBA game winners before tipoff and compares its estimates
with the corresponding Kalshi winner contract prices. NBA results feed a
Python Elo model. A single Streamlit page shows the forecast, the market price,
and the inputs behind each. The planned demo will replay a saved pregame matchup.

**Status:** The dashboard replays one verified pregame matchup and, in
"Live today" mode, gates today's NBA games against current Kalshi asks
(NBA-003). A command line logs pregame observations, evaluates them against
NBA finals and runs a simulated paper-trading ledger. The Elo forecast
(NBA-006) is pending, so model metrics and paper trades stay empty until it
lands.

- [Current scope and release plan](docs/PROJECT.md)
- [Build queue and handoff](docs/STATUS.md)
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
and the matching Kalshi `KXNBAGAME` events (public, read-only, no keys).
Games that have started or have no valid market show "Unavailable" with the
reason.

Run checks with `python -m unittest discover -s tests -v`.

## Log, evaluate and paper-trade (NBA-003)

```sh
python -m marketmind_dashboard.cli snapshot            # append today's live pregame observations
python -m marketmind_dashboard.cli snapshot --replay   # log the saved Dec 1 replay (excluded from results by default)
python -m marketmind_dashboard.cli evaluate --out output/results.csv
python -m marketmind_dashboard.cli paper --edge 0.05 --out output/paper.csv
```

Observations go to `data/observations.csv`. Run `snapshot` before tipoffs;
each game is scored from its latest matched observation before tipoff, and
only once the NBA schedule marks it final. Paper trades are simulated: no
orders are placed, and fees, slippage and ask size are not modeled.

## Start here

Use Python 3.11+ and run `python3.11 scripts/check_repo.py` from the repository
root to verify the foundation. The public data reads tested for this MVP do not
require API keys. The [development guide](docs/DEVELOPMENT.md) points to the
current build tasks. November's broad Kalshi proposal is retained as history.
