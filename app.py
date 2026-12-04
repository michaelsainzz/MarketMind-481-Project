"""Run with `python -m streamlit run app.py` from the repository root."""

from datetime import datetime
import os
from typing import Mapping
from zoneinfo import ZoneInfo

import streamlit as st

from marketmind_dashboard import experimental, kalshi, live, replay
from marketmind_dashboard.matching import current_quotes
from marketmind_dashboard.models import DataError, Forecast, Game, MarketEvent, Matchup, MatchState, Quote
from marketmind_dashboard.nba import Schedule, ScoreboardScore, fetch_schedule, load_saved_schedule


EASTERN = ZoneInfo("America/New_York")
REPLAY, LIVE = "Replay", "Live today"
LIVE_REFRESH_SECONDS = 15


def eastern_time(stamp: datetime) -> str:
    return stamp.astimezone(EASTERN).strftime("%b %d, %Y at %I:%M %p %Z")


@st.cache_resource(ttl=120, show_spinner=False)
def elo_history() -> Schedule:
    return fetch_schedule()


@st.cache_resource(show_spinner=False)
def _frozen_model(location: str) -> tuple[experimental.FrozenModel | None, str | None]:
    return experimental.configured_model({experimental.ARTIFACT_ENV: location})


def experimental_model() -> tuple[experimental.FrozenModel | None, str | None]:
    """The reviewed MM-902 artifact from MARKETMIND_MM902_FROZEN, or why it is unavailable."""
    return _frozen_model(os.environ.get(experimental.ARTIFACT_ENV, "").strip())


@st.cache_resource(ttl=LIVE_REFRESH_SECONDS, show_spinner="Reading NBA and Kalshi public data...")
def live_slate() -> live.LiveSlate:
    frozen, _ = experimental_model()
    return live.load_live_slate(schedule_loader=elo_history, experimental_model=frozen)


def probability_text(value) -> str:
    return f"{value:.1%}".replace(".0%", "%")


def favorite_caption(game: Game, forecast: Forecast) -> str:
    if forecast.home_win_probability == 0.5:
        return "Model favorite · Tie"
    favorite = game.home if forecast.home_win_probability > 0.5 else game.away
    return f"Model favorite · {favorite.label}"


def render_experimental(
    game: Game,
    result: experimental.ExperimentalForecast | None,
    issue: str | None,
    *,
    started: bool,
    is_replay: bool,
) -> None:
    """MM-908 pilot panel: separate from Elo and from Kalshi prices."""
    st.header(experimental.PANEL_TITLE)
    st.caption("MM-902 logistic model on Elo and recent form. On the 2025–26 holdout it improved "
               "Brier score over Elo but missed the calibration gate, so it stays experimental.")
    if started:
        st.info("The pregame forecast is no longer shown because the game has started.")
        return
    if result is None:
        st.info(issue or "The experimental forecast is unavailable.")
        return
    forecast = result.forecast
    if is_replay:
        st.caption("Historical backtest · same reconstructed history and cutoff as the Elo replay.")
    for column, team, probability in zip(
        st.columns(2), (game.away, game.home),
        (forecast.away_win_probability, forecast.home_win_probability),
    ):
        column.metric(f"{team.label} · experimental", probability_text(probability))
    st.caption(favorite_caption(game, forecast))
    st.caption(f"{forecast.model_version} · freeze {result.short_freeze_id} · "
               f"data cutoff {eastern_time(forecast.cutoff)}")
    available = len(experimental.INPUTS) - len(result.missing)
    with st.expander(f"Model inputs · {available} of {len(experimental.INPUTS)} available"):
        st.table([
            {
                "Input": experimental.INPUT_LABELS[key],
                "Value": "—" if result.values[key] is None else f"{result.values[key]:+.3f}",
                "Status": result.missing.get(key, "available").replace("_", " "),
            }
            for key in experimental.INPUTS
        ])
        st.caption("Missing inputs use the training mean, as in MM-902. Eligible finals before cutoff: "
                   + ", ".join(f"{code} {count}" for code, count in result.history_counts.items()))
        st.caption(f"Not model inputs: {experimental.EXCLUDED_INPUTS}.")


def ask_text(quote: Quote | None) -> str:
    if quote is None:
        return "Unavailable"
    if quote.ask_cents is None:
        return f"No ask ({quote.status})" if quote.status else "No ask"
    return f"{quote.ask_cents.normalize():f}¢"


def render_matchup(
    matchup: Matchup,
    *,
    is_replay: bool,
    note: str | None = None,
    event: MarketEvent | None = None,
    score: ScoreboardScore | None = None,
    pilot: tuple[experimental.ExperimentalForecast | None, str | None] = (None, None),
) -> None:
    game = matchup.game
    st.caption(f"Tipoff · {eastern_time(game.tipoff)}")
    # The live slate is cached, so re-check tipoff against the clock on every render:
    # a matchup fetched pregame stops being a pregame comparison once tipoff passes.
    started = not is_replay and (not game.is_scheduled or live.utc_now() >= game.tipoff)
    pregame = is_replay or (matchup.state is MatchState.MATCHED and not started)

    if not is_replay and not game.is_scheduled:
        st.header("NBA score")
        st.caption(game.status_text)
        for column, team, points in zip(
            st.columns(2), (game.away, game.home),
            (score.away, score.home) if score else (None, None),
        ):
            column.metric(f"{team.label} · score", points if points is not None else "Unavailable")
        if score is not None and game.source:
            st.caption(f"Score observed · {eastern_time(game.source.observed_at)}")

    st.header("Elo Win Forecast")
    forecast = matchup.forecast
    if started:
        st.info("The pregame forecast is no longer shown because the game has started.")
    elif forecast is None:
        reason = matchup.forecast_issue or "No eligible NBA final-score forecast is available."
        st.info(f"Forecast unavailable. {reason}")
    else:
        if is_replay:
            st.caption("Historical Elo backtest · reconstructed using a later NBA schedule capture.")
        for column, team, probability in zip(
            st.columns(2), (game.away, game.home),
            (forecast.away_win_probability, forecast.home_win_probability),
        ):
            column.metric(f"{team.label} · model", probability_text(probability))
        st.caption(favorite_caption(game, forecast))
        st.caption(f"{forecast.model_version} · data cutoff {eastern_time(forecast.cutoff)}")

    render_experimental(game, *pilot, started=started, is_replay=is_replay)

    st.header("Kalshi prices")
    if is_replay:
        st.caption("Historical YES asks captured before tipoff, in cents per contract.")
    else:
        st.caption("YES asks in cents per contract.")
        if matchup.state is MatchState.MATCHED and started:
            st.warning(f"No pregame market comparison: NBA tipoff at {eastern_time(game.tipoff)} "
                       "has passed since these prices were read.")
        elif matchup.state is not MatchState.MATCHED:
            st.warning(f"No pregame market comparison: {matchup.detail}")
    if note:
        st.caption(note)

    in_game: Mapping[str, Quote] = {}
    if started and event:
        candidates = current_quotes(game, event)
        quote_time = event.source.observed_at
        after_tipoff = quote_time >= game.tipoff
        after_status = (
            not game.is_scheduled and game.source is not None
            and quote_time >= game.source.observed_at
        )
        if candidates and (after_tipoff or after_status):
            in_game = candidates
            st.subheader("Current Kalshi YES prices")
            if after_tipoff:
                st.caption("Asks observed at or after scheduled tipoff.")
            else:
                st.caption("Asks observed after the NBA reported the game had started.")
            st.caption("Displayed separately from the pregame comparison and evaluation.")
        elif candidates:
            st.caption("The saved asks predate the confirmed start. Waiting for a fresh market update.")
    shown = matchup.quotes if pregame else in_game
    for column, team in zip(st.columns(2), (game.away, game.home)):
        quote = shown.get(team.code)
        with column:
            st.metric(team.label, ask_text(quote))
            if quote:
                st.markdown(f"[{quote.ticker}]({kalshi.market_url(quote.ticker)})")

    market_source = (matchup.event.source if pregame and matchup.market_available and matchup.event
                     else event.source if in_game and event else None)
    if market_source:
        st.caption(f"Kalshi observation · {eastern_time(market_source.observed_at)}")

    with st.expander("Sources"):
        if game.source:
            st.link_button("View NBA matchup source", game.source.url)
            st.caption(f"NBA observation · {eastern_time(game.source.observed_at)}")
        if forecast and not started and forecast.source:
            st.link_button("View NBA season schedule source", forecast.source.url)
            st.caption(f"Final-score history observed · {eastern_time(forecast.source.observed_at)}")
            if pilot[0] is not None:
                st.caption("The experimental forecast uses the same final-score history and cutoff.")
        if market_source:
            st.link_button("View Kalshi event data", market_source.url)
            st.caption(f"Kalshi observation · {eastern_time(market_source.observed_at)}")


def show_replay() -> None:
    try:
        matchup = replay.load_replay(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
    except replay.ReplayError as error:
        st.error(str(error))
        return
    st.badge(f"Replay · {matchup.game.schedule_date:%b %d, %Y}", color="blue")
    st.selectbox("Matchup", [matchup.game.label])
    render_matchup(matchup, is_replay=True, pilot=replay_experimental(matchup))


def replay_experimental(matchup: Matchup) -> tuple[experimental.ExperimentalForecast | None, str | None]:
    frozen, reason = experimental_model()
    if frozen is None:
        return None, reason
    try:
        schedule = load_saved_schedule(replay.DEFAULT_HISTORY)
    except DataError as error:
        return None, f"Forecast unavailable: {error}."
    return experimental.for_game(frozen, matchup.game, schedule, matchup.forecast, backtest=True)


@st.fragment(run_every=LIVE_REFRESH_SECONDS)
def show_live() -> None:
    try:
        slate = live_slate()
    except DataError as error:
        st.error(f"Live NBA data is unavailable right now; use Replay instead. ({error})")
        return
    st.badge(f"Live · NBA {slate.scoreboard.schedule_date:%b %d, %Y}", color="green")
    if not slate.matchups:
        st.info("No NBA games are on today's scoreboard.")
        return
    by_label = {m.game.label: m for m in slate.matchups}
    matchup = by_label[st.selectbox("Matchup", list(by_label))]
    game_id = matchup.game.game_id
    render_matchup(
        matchup,
        is_replay=False,
        note=slate.errors.get(game_id),
        event=slate.events.get(game_id),
        score=slate.scoreboard.scores.get(game_id),
        pilot=live_experimental(slate, matchup),
    )
    if st.button("Refresh live data"):
        live_slate.clear()
        elo_history.clear()
        st.rerun()


def live_experimental(
    slate: live.LiveSlate, matchup: Matchup,
) -> tuple[experimental.ExperimentalForecast | None, str | None]:
    _, reason = experimental_model()
    game_id = matchup.game.game_id
    if reason:
        return None, reason
    if game_id in slate.experimental:
        return slate.experimental[game_id], None
    return None, slate.experimental_issues.get(
        game_id, "Forecast unavailable: the experimental forecast requires an eligible Elo forecast.")


def main() -> None:
    st.set_page_config(page_title="MarketMind | NBA", layout="centered")
    st.title("MarketMind")
    st.caption("NBA pregame outlook")
    if st.radio("Data", [REPLAY, LIVE], horizontal=True) == LIVE:
        show_live()
    else:
        show_replay()


if __name__ == "__main__":
    main()
