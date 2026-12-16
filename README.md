# MarketMind | NBA Winner Forecasts

CPSC 481 project by Michael Angelo Sainz, Jeremy Pham, and Dustin Demetria.

MarketMind is a Streamlit dashboard for NBA team-winner markets. It shows an
Elo baseline and an experimental logistic regression forecast alongside Kalshi
YES asks. It also provides pregame explanations, postgame recaps, and tools
for evaluating saved forecasts. The dashboard reads public data and simulates
paper payouts.

## Run the project

### 1. Get the code

Install **Python 3.11** and Git. Open Terminal on macOS or Linux, or
PowerShell on Windows, and run:

```sh
git clone https://github.com/michaelsainzz/MarketMind-481-Project.git
cd MarketMind-481-Project
```

You can also select **Code → Download ZIP** on GitHub, extract it, and open
a terminal in the extracted folder containing `app.py`.

### 2. Install and launch

Run the commands for your operating system from that folder. Installing
dependencies requires internet access. The replay uses bundled data and runs
without API keys, an Ollama install, or a connection to NBA or Kalshi.

**macOS or Linux**

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-dashboard.txt
.venv/bin/python -m streamlit run app.py --browser.gatherUsageStats false
```

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dashboard.txt tzdata
.\.venv\Scripts\python.exe -m streamlit run app.py --browser.gatherUsageStats false
```

Open [http://localhost:8501](http://localhost:8501) if the browser does not
open automatically. If Streamlit prints a different **Local URL**, use that
address. Keep the terminal open while using the dashboard. Press **Ctrl+C**
in the terminal to stop it.

### 3. Walk through the bundled demo

1. Leave **Data** set to **Replay** in the sidebar. It loads the December 1,
   2026 Indiana Pacers at Cleveland Cavaliers matchup.
2. Compare **Elo Win Forecast**, **Statistical Win Forecast (Experimental)**,
   and **Kalshi prices**. The bundled replay gives Cleveland a **64.4%** Elo
   win probability and **59.7%** logistic regression win probability. The
   corresponding Cleveland YES ask was **55¢**. The prices were captured
   before tipoff, and both forecasts are historical backtests reconstructed
   from a later NBA schedule capture.
3. Under **Game insight**, click **Generate insight** to save the pregame
   evidence and view an explanation. The default setup uses a deterministic
   summary built from the saved facts.
4. Under **Final recap**, select the saved game and click **Generate recap**.
   The bundled NBA final lets you compare the result with the forecasts in
   the same session.

To inspect current games, select **Live today**. It reads the public NBA and
Kalshi feeds with internet access and refreshes about every 15 seconds. Pregame
forecasts require a matchup that has yet to start and eligible NBA history.
Matched Kalshi prices depend on availability. Replay is available throughout
the day, including when the live slate is empty or a feed is unavailable.

## Optional local AI explanations

Install [Ollama](https://ollama.com/download) and start it. If Ollama is
installed as a command-line service, run `ollama serve` in a separate terminal.
Download the model with `ollama pull qwen3.5:9b`. The download takes several
gigabytes. Before starting Streamlit, enable the integration in the terminal
where you will launch the dashboard.

- macOS or Linux: `export MARKETMIND_LLM_ENABLED=true`
- Windows PowerShell: `$env:MARKETMIND_LLM_ENABLED = "true"`

Restart Streamlit if it is running. Use **Generate insight** or **Generate
recap** to request a local explanation. If a plain summary is already cached,
use **Retry with local model** when shown. The model selects grounded facts
to highlight. Forecasts and numbers are computed by the Python application.
See the [Ollama setup and smoke test](docs/tasks/MM-AI-001.md) and
[insight quality checks](docs/tasks/MM-AI-005.md) for details.

## Evaluation and repository guide

The experimental logistic regression model improved Brier score over Elo on
the 2025–26 holdout and missed the calibration safeguard. Its reviewed
coefficients are bundled for inference, and the results and evaluation
protocol are documented in the [model record](docs/tasks/MM-902.md).

| Location | What it contains |
| --- | --- |
| [`app.py`](app.py) | Streamlit dashboard and Replay/Live today controls |
| [`marketmind_dashboard/`](marketmind_dashboard/) | NBA and Kalshi adapters, forecasts, evaluation, and insight generation |
| [`docs/examples/`](docs/examples/) | Replay data, December 4 game observations, and insight QA examples |
| [`scripts/`](scripts/) | Repository checks, data collection, and optional Ollama smoke test |
| [`requirements-dashboard.txt`](requirements-dashboard.txt) | Python packages needed to run the dashboard |
| [`tests/`](tests/) | Application and model tests |
| [Development guide](docs/DEVELOPMENT.md) | Setup and maintenance |
| [Project status](docs/STATUS.md) and [evaluation plan](docs/EVALUATION.md) | Development history, implementation evidence, and evaluation design |

The table below lists the main files inside `marketmind_dashboard/`.

| File | What it does |
| --- | --- |
| [`nba.py`](marketmind_dashboard/nba.py), [`kalshi.py`](marketmind_dashboard/kalshi.py) | Read NBA schedules and scores and Kalshi contracts and prices |
| [`matching.py`](marketmind_dashboard/matching.py) | Match each NBA game to its Kalshi contracts |
| [`elo.py`](marketmind_dashboard/elo.py), [`experimental.py`](marketmind_dashboard/experimental.py) | Calculate Elo and experimental logistic regression forecasts |
| [`replay.py`](marketmind_dashboard/replay.py), [`live.py`](marketmind_dashboard/live.py) | Load the saved matchup or today's games |
| [`cli.py`](marketmind_dashboard/cli.py), [`evaluation.py`](marketmind_dashboard/evaluation.py) | Save forecasts and compare them with NBA finals |
| [`dashboard_insights.py`](marketmind_dashboard/dashboard_insights.py), [`local_llm.py`](marketmind_dashboard/local_llm.py) | Build insights and recaps and connect to Ollama when enabled |

The [December 4 CSV](docs/examples/marketmind-pregame-2026-12-04.csv) contains
our two team-collected pregame observations from the course report. It includes
the capture times, model probabilities, Kalshi YES asks, final scores, and source
links. The [December 4 evaluation](docs/tasks/MM-908-A.md#december-4-outcomes)
explains how we scored those two games.

To reproduce the replay evaluation, run the following from the repository root
using the virtual environment's Python. In the commands below, replace
`python` with `.venv/bin/python` on macOS or Linux, or
`.\.venv\Scripts\python.exe` in PowerShell.

```sh
python -m marketmind_dashboard.cli snapshot --replay --log output/replay-observations.csv
python -m marketmind_dashboard.cli evaluate --log output/replay-observations.csv --include-replay --schedule-file docs/examples/nba-results-2026-12-01.json --out output/replay-results.csv
python scripts/check_repo.py
python -m unittest discover -s tests -v
```

The replay evaluation scores one historical game and is excluded from the
default prospective metrics. See [live logging and evaluation](docs/tasks/NBA-003.md)
for the live CLI and paper simulation.
