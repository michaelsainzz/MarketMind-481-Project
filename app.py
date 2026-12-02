"""Run with `python -m streamlit run app.py` from the repository root."""

from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from marketmind_dashboard import kalshi, live, replay
from marketmind_dashboard.models import DataError, Matchup, MatchState


EASTERN = ZoneInfo("America/New_York")
REPLAY, LIVE = "Replay", "Live today"


def eastern_time(stamp: datetime) -> str:
    return stamp.astimezone(EASTERN).strftime("%b %d, %Y at %I:%M %p %Z")


@st.cache_resource(ttl=60, show_spinner="Reading NBA and Kalshi public data...")
def live_slate() -> live.LiveSlate:
    return live.load_live_slate()


def render_matchup(matchup: Matchup, *, is_replay: bool, note: str | None = None) -> None:
    game = matchup.game
    st.caption(f"Tipoff · {eastern_time(game.tipoff)}")

    st.header("Win forecast")
    forecast = matchup.forecast
    if forecast is None:
        st.info("Forecast unavailable. No Elo forecast was saved for this replay."
                if is_replay else "Forecast unavailable. The Elo model (NBA-006) is not connected yet.")
    else:
        for column, team, probability in zip(
            st.columns(2), (game.away, game.home),
            (forecast.away_win_probability, forecast.home_win_probability),
        ):
            column.metric(f"{team.label} · model", f"{probability:.0%}")
        st.caption(f"{forecast.model_version} · data cutoff {eastern_time(forecast.cutoff)}")

    st.header("Kalshi prices")
    if is_replay:
        st.caption("Historical YES asks captured before tipoff, in cents per contract.")
    else:
        st.caption("Current YES asks before tipoff, in cents per contract. Prices are not probabilities.")
        if matchup.state is not MatchState.MATCHED:
            st.warning(f"No pregame market comparison: {matchup.detail}")
    if note:
        st.caption(note)
    for column, team in zip(st.columns(2), (game.away, game.home)):
        quote = matchup.quote_for(team)
        with column:
            st.metric(team.label, f"{quote.ask_cents.normalize():f}¢" if quote else "Unavailable")
            if quote:
                st.markdown(f"[{quote.ticker}]({kalshi.market_url(quote.ticker)})")

    market_source = matchup.event.source if matchup.market_available and matchup.event else None
    if market_source:
        st.caption(f"Kalshi observation · {eastern_time(market_source.observed_at)}")

    with st.expander("Sources"):
        if game.source:
            st.link_button("View NBA scoreboard data", game.source.url)
            st.caption(f"NBA observation · {eastern_time(game.source.observed_at)}")
        if market_source:
            st.link_button("View Kalshi event data", market_source.url)
            st.caption(f"Kalshi observation · {eastern_time(market_source.observed_at)}")


def show_replay() -> None:
    try:
        matchup = replay.load_replay(replay.DEFAULT_SNAPSHOT)
    except replay.ReplayError as error:
        st.error(str(error))
        return
    st.badge(f"Replay · {matchup.game.schedule_date:%b %d, %Y}", color="blue")
    st.selectbox("Matchup", [matchup.game.label])
    render_matchup(matchup, is_replay=True)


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
    render_matchup(matchup, is_replay=False, note=slate.errors.get(matchup.game.game_id))
    if st.button("Refresh live data"):
        live_slate.clear()
        st.rerun()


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
