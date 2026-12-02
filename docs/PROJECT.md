# December 8 release scope

**MarketMind: NBA pregame winner forecasts with Kalshi prices.** This is the
current course release scope, adopted December 1, 2026. It supersedes the broad
Kalshi release plan documented in the November [brief](product/BRIEF.md) and
[backlog](product/BACKLOG.md).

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

## Release boundaries

For December 8, defer other sports and markets, NBA spreads and player props,
the watchlist, scheduled scans, paper portfolio, and 30-day experiment. The
release is read-only. A bounded LLM explanation is a conditional addition
if the course requires runtime LLM use and provider access is confirmed.
Keep model inputs, predictions, and numerical calculations in Python. If the
runtime explanation ships, it can summarize the existing forecast and cite the
recorded inputs and Kalshi observation. The forecast and market comparison
remain available when the explanation is unavailable.

## Delivery checkpoints

| Target | Deliverable |
| --- | --- |
| Dec 1 | Verify both public feeds, one exact team-winner match, and historical result availability |
| Dec 2–3 | Agree on the data shape, then build data/matching, Elo, and Streamlit in parallel |
| Dec 4 | Integrate and review a working end-to-end matchup |
| Dec 5–6 | Capture pregame forecasts, log resolved games, and prepare replay |
| Dec 7 | Freeze features, verify a fresh install, and rehearse live and replay modes |
| Dec 8 | Submit and present the tested release |

Suggested areas of ownership: Dustin for data and matching, Michael for forecast
and evaluation, Jeremy for Streamlit. The PM coordinates integration and separate
review. The team confirms individual assignments.
