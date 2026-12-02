# MarketMind — NBA Winner Forecasts

CPSC 481 project by Michael Angelo Sainz, Jeremy Pham, and Dustin Demetria.
**Course release target: Tuesday, December 8, 2026.**

MarketMind forecasts NBA game winners before tipoff and compares its estimates
with the corresponding Kalshi winner contract prices. NBA results feed a
Python Elo model. A single Streamlit page shows the forecast, the market price,
and the inputs behind each. The planned demo will replay a saved pregame matchup.

**Status:** The offline dashboard replays one verified pregame matchup and
its saved Kalshi asks. Live integration and the Elo forecast are pending.

- [Current scope and release plan](docs/PROJECT.md)
- [Build queue and handoff](docs/STATUS.md)
- [Verified NBA and Kalshi data sample](docs/tasks/NBA-001.md)
- [Agent instructions](AGENTS.md) and [PM coordination](docs/ORCHESTRATION.md)
- [Evaluation plan](docs/EVALUATION.md)

## Run the offline dashboard

From the repository root, install once with Python 3.11:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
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

Run dashboard checks with `python -m unittest discover -s tests -v`.

## Start here

Use Python 3.11+ and run `python3.11 scripts/check_repo.py` from the repository
root to verify the foundation. The public data reads tested for this MVP do not
require API keys. The [development guide](docs/DEVELOPMENT.md) points to the
current build tasks. November's broad Kalshi proposal is retained as history.
