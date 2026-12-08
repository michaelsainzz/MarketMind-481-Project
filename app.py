"""Run with `python -m streamlit run app.py` from the repository root."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Mapping
from zoneinfo import ZoneInfo

import streamlit as st

from marketmind_dashboard import (
    dashboard_insights as di, experimental, game_context as gc, kalshi, live, market_comparison as mc,
    paper_preview as pp, presentation, replay,
)
from marketmind_dashboard.matching import current_quotes
from marketmind_dashboard.models import DataError, Forecast, Game, MarketEvent, Matchup, MatchState, Quote
from marketmind_dashboard.nba import Schedule, ScoreboardScore, fetch_schedule, fetch_scoreboard, load_saved_schedule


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
    """The reviewed MM-902 artifact (MARKETMIND_MM902_FROZEN or the bundled copy), or why not."""
    return _frozen_model(experimental.artifact_location())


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
    decision: tuple[datetime | None, str | None] = (None, None),
) -> None:
    game = matchup.game
    st.caption(f"Tipoff · {eastern_time(game.tipoff)}")
    # The live slate is cached, so re-check tipoff against the clock on every render:
    # a matchup fetched pregame stops being a pregame comparison once tipoff passes.
    now = live.utc_now()  # one clock read per render: the pregame gate and comparison share it
    started = not is_replay and (not game.is_scheduled or now >= game.tipoff)
    pregame = is_replay or (matchup.state is MatchState.MATCHED and not started)
    st.html(header_html(matchup, pilot[0], started=started))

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

    elo_panel, experimental_panel, market_panel = st.columns(3, gap="medium")
    with elo_panel.container(border=True, key="mm-elo"):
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

    with experimental_panel.container(border=True, key="mm-experimental"):
        render_experimental(game, *pilot, started=started, is_replay=is_replay)

    market_box = market_panel.container(border=True, key="mm-market")
    with market_box:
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
        market_box.caption(f"Kalshi observation · {eastern_time(market_source.observed_at)}")

    comparison, decision_issue = (None, None) if started else comparison_for(
        matchup, pilot, is_replay=is_replay, now=now, decision=decision)
    render_paper_preview(game, comparison, started=started)
    render_comparison(comparison, decision_issue, is_replay=is_replay, started=started)
    render_insight(matchup, is_replay=is_replay, started=started, now=now, pilot=pilot, decision=decision)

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


def header_html(
    matchup: Matchup,
    result: experimental.ExperimentalForecast | None,
    *,
    started: bool,
) -> str:
    """MM-909 matchup header. Forecasts are passed only while the pregame gate is open."""
    if started:
        return presentation.matchup_header(
            matchup.game, None, note="Pregame forecasts are withheld because the game has started.")
    if matchup.forecast is None:
        return presentation.matchup_header(
            matchup.game, None, note="No Elo forecast is available for this matchup.")
    return presentation.matchup_header(
        matchup.game, matchup.forecast, result.forecast if result is not None else None)


def age_text(age) -> str:
    seconds = int(age.total_seconds())
    return f"{seconds} s" if seconds < 120 else f"{seconds // 60} min {seconds % 60} s"


def comparison_for(
    matchup: Matchup,
    pilot: tuple[experimental.ExperimentalForecast | None, str | None],
    *,
    is_replay: bool,
    now: datetime,
    decision: tuple[datetime | None, str | None] = (None, None),
) -> tuple[mc.Comparison, str | None]:
    """The MM-908-A comparison for this render, plus any unusable saved decision time.

    Computed once per render so the paper preview and the comparison share the
    same clock, quote eligibility and timestamp checks.
    """
    game = matchup.game
    result, pilot_issue = pilot
    statistical = result.forecast if result is not None else None
    quotes = matchup.quotes if matchup.state is MatchState.MATCHED else {}
    decision_time, decision_issue = decision
    if not is_replay:
        when = now
    elif decision_issue:
        when = None
    else:
        when = mc.replay_comparison_time(game, quotes.values(), (matchup.forecast, statistical),
                                         decision_time=decision_time)
    comparison = mc.compare(
        game, quotes, matchup.forecast, statistical,
        comparison_time=when, historical=is_replay,
        elo_issue=matchup.forecast_issue, experimental_issue=pilot_issue,
        market_issue=None if matchup.state is MatchState.MATCHED else matchup.detail,
    )
    return comparison, decision_issue


PAPER_SELECTION_KEY = "paper_selection"
PAPER_GAME_KEY = "paper_selection_game"
NEITHER = "Neither"


def eligible_quotes(comparison: mc.Comparison) -> dict[str, Quote]:
    """Teams whose YES ask passed every MM-908-A quote and timing check, keyed by team code."""
    if comparison.issue:
        return {}
    return {row.team.code: row.quote for row in comparison.rows
            if row.quote is not None and row.quote_issue is None}


def probability_or_unavailable(value) -> str:
    return "unavailable" if value is None else mc.format_probability(value)


def render_paper_preview(game: Game, comparison: mc.Comparison | None, *, started: bool) -> None:
    """MM-908-B: one hypothetical budget at each team's own ask. Read-only; nothing is saved."""
    st.subheader("Paper budget preview")  # below the MM-909 panels; not an st.header (order stays fixed)
    eligible = {} if started or comparison is None else eligible_quotes(comparison)
    # Start on Neither, and clear the selection on a matchup change or eligibility loss,
    # before any early return so a withdrawn or empty preview also clears it.
    options = [NEITHER] + [team.code for team in (game.away, game.home) if team.code in eligible]
    if (st.session_state.get(PAPER_GAME_KEY) != game.game_id
            or st.session_state.get(PAPER_SELECTION_KEY) not in options):
        st.session_state[PAPER_SELECTION_KEY] = NEITHER
    st.session_state[PAPER_GAME_KEY] = game.game_id
    if started or comparison is None:
        st.info("Withdrawn: the paper preview is pregame only and the game has started.")
        return
    if not eligible:
        reason = comparison.issue or "; ".join(
            f"{row.team.code}: {row.quote_issue}" for row in comparison.rows if row.quote_issue)
        st.info(f"No paper preview: no eligible YES ask. {reason}")
        return

    st.caption("Illustrates committing one budget to either team's YES contract at its observed ask. "
               "The two cards are alternatives, not a combined spend. Nothing is saved, reserved or ordered.")
    budget_column, _ = st.columns([1, 2])
    text = budget_column.text_input("Paper budget (USD)", value=pp.DEFAULT_BUDGET, key="paper_budget")
    try:
        budget = pp.parse_budget(text)
    except pp.BudgetError as error:
        st.error(str(error))
        return

    selected = st.radio("Preview selection", options, key=PAPER_SELECTION_KEY, horizontal=True,
                        help="Highlights one card for comparison. Selecting has no other effect.")

    rows = {row.team.code: row for row in comparison.rows}
    for column, team in zip(st.columns(2, gap="medium"), (game.away, game.home)):
        with column, st.container(border=True, key=f"mm-paper-{team.code.lower()}"):
            row = rows[team.code]
            st.markdown(f"**{team.label}**")
            if team.code not in eligible:
                st.caption(f"Scenario unavailable: {row.quote_issue or 'no eligible YES ask'}.")
                continue
            if selected == team.code:
                st.badge("Selected for preview", color="gray")  # blue means Elo in the MM-909 theme
            quote = eligible[team.code]
            card = pp.card_text(budget, team, quote)  # everything formatted before drawing
            if card is None:
                st.caption(f"Scenario unavailable: {pp.OUT_OF_RANGE}.")
                continue
            st.markdown(f"YES ask **{card.ask}** · observed {eastern_time(quote.observed_at)}")
            st.markdown(f"Win rate needed to break even before fees: **{card.break_even}** · "
                        f"Elo {probability_or_unavailable(row.elo.probability)} · "
                        f"Experimental {probability_or_unavailable(row.experimental.probability)}")
            st.markdown(f"**Whole contracts** · {card.contracts}")
            st.markdown(f"**Amount at risk** ({pp.BEFORE_FEES.lower()}) · {card.at_risk}")
            # Outcomes stacked, each figure on one line, so they stay readable in a narrow card.
            with st.container(border=True, key=f"mm-paper-{team.code.lower()}-win"):
                st.markdown(f"**If {team.code} wins** · _{pp.BEFORE_FEES.lower()}_  \n"
                            f"Payout if they win · **{card.payout_if_win}**  \n"
                            f"Profit if they win · **{card.profit_if_win}**")
            with st.container(border=True, key=f"mm-paper-{team.code.lower()}-lose"):
                st.markdown(f"**If {team.code} loses** · _{pp.BEFORE_FEES.lower()}_  \n"
                            f"Payout if they lose · **{card.payout_if_lose}**  \n"
                            f"Loss if they lose · **{card.loss_if_lose}**")
            st.markdown(f"**Cash left unspent** · {card.unspent}")
            st.caption(card.note)

    st.caption("Before fees and slippage: costs reduce any payout, and quotes can change before a fill. "
               "Each card uses one quoted price with no assumption about deeper prices. "
               "Figures are rounded to the cent for display. A large payout alone says little about "
               "whether the team's chance is high enough for the price; the comparison below shows "
               "each model's gross edge. The experimental estimate missed the MM-902 holdout "
               "calibration gate, and its live calibration is unmeasured. "
               "This preview is not a recommendation and does not project realized returns.")


def render_comparison(
    comparison: mc.Comparison | None,
    decision_issue: str | None,
    *,
    is_replay: bool,
    started: bool,
) -> None:
    """MM-908-A: each team's two forecasts beside its own YES ask. Read-only; no recommendation."""
    st.header("Compare forecasts with Kalshi")
    if started or comparison is None:
        st.info("Withdrawn: forecast-to-price comparisons are pregame only and the game has started.")
        return
    if decision_issue:
        st.warning(decision_issue)
    when = comparison.comparison_time
    if when is not None:
        label = "Historical comparison time" if is_replay else "Compared at"
        st.caption(f"{label} · {eastern_time(when)}")
    if comparison.issue:
        st.warning(comparison.issue)
    st.table([
        {
            "Team": row.team.code,
            "Elo": mc.format_probability(row.elo.probability),
            "Experimental": mc.format_probability(row.experimental.probability),
            "Exp. − Elo": mc.format_pp(row.gap_pp),
            "YES ask": mc.format_cents(row.quote.ask_cents) if row.quote else "Unavailable",
            "Elo gross edge": mc.format_pp(row.elo.edge_pp),
            "Exp. gross edge": mc.format_pp(row.experimental.edge_pp),
        }
        for row in comparison.rows
    ])
    st.caption(f"{mc.GROSS_LABEL}. Gross edge = model probability − YES ask, in percentage points. "
               f"Fees and slippage can erase an apparent edge; see the "
               f"[Kalshi fee schedule]({mc.FEE_SCHEDULE_URL}). "
               "This is a comparison, not a recommendation or a promise of a fill or return.")
    for model in mc.MODELS:
        st.markdown(f"**{mc.MODEL_LABELS[model]}** · {comparison.verdicts[model]}")
    if comparison.shared_verdict:
        st.markdown(f"**Both models** · {comparison.shared_verdict}")
    st.caption("The experimental estimate missed the MM-902 holdout calibration gate, "
               "and its live calibration is unmeasured.")
    with st.expander("Expected gross P&L and liquidity"):
        st.table([
            {
                "Contract": row.quote.ticker if row.quote else row.team.code,
                "Elo P&L / contract": mc.format_dollars(row.elo.pnl_dollars),
                "Exp. P&L / contract": mc.format_dollars(row.experimental.pnl_dollars),
                "Liquidity": row.liquidity if row.quote else "—",
                "Quote observed": (f"{eastern_time(row.quote.observed_at)}"
                                   + (f" ({age_text(row.quote_age)} old)" if row.quote_age is not None else ""))
                                  if row.quote else "—",
            }
            for row in comparison.rows
        ])
        st.caption("Expected gross P&L assumes a $1 winner payout and one contract filled at the observed "
                   "ask. With unverified liquidity it is conditional on that fill. Quotes can change "
                   "before a fill. Below one contract of size, the one-contract figure is withheld.")
        for row in comparison.rows:
            notes = {
                "YES ask": row.quote_issue,
                "Exp. − Elo": row.gap_issue if row.gap_pp is None and not comparison.issue else None,
                **{f"{mc.MODEL_LABELS[m]} edge": row.cell(m).issue for m in mc.MODELS},
            }
            reasons = sorted({f"{key}: {text}" for key, text in notes.items() if text and text != comparison.issue})
            if reasons:
                st.caption(f"{row.team.code} · " + " · ".join(reasons))


# --- MM-AI-004 game insights -----------------------------------------------------

CONTEXT_DIR = gc.DEFAULT_CONTEXT_DIR
INSIGHT_DIR = di.DEFAULT_INSIGHT_DIR
_MARKDOWN_SPECIAL = set("\\`*_{}[]()#+-.!|<>~$")


def plain_markdown(text: str) -> str:
    """Escape Markdown so evidence text is shown as written."""
    return "".join(f"\\{ch}" if ch in _MARKDOWN_SPECIAL else ch for ch in text)


@st.cache_data(ttl=60, show_spinner=False)
def _identity_for(settings: tuple) -> str | None:
    identity, _ = di.model_identity(di.identity_client(di.client_from_env()))
    return identity


def model_identity() -> str | None:
    """The installed configured model (tag@digest), rechecked at most once a minute; None when off."""
    config = di.client_from_env().config
    if config is None or not config.enabled:
        return None
    return _identity_for((config.endpoint, config.model))


def render_insight_outcome(outcome: di.Outcome, *, empty: str) -> None:
    """Labels, statements and notices for one insight, or why there is none. Text is escaped, never HTML."""
    if outcome.message:
        st.info(outcome.message)
    insight, record = outcome.insight, outcome.record
    if insight is None:
        if outcome.message is None:
            st.caption(empty)
        return
    envelope = record.envelope
    badges = []
    if envelope["mode"] == "replay":
        badges.append(("Replay · historical backtest", "blue"))
    if outcome.historical:
        badges.append(("Saved before tipoff · historical, not current", "orange"))
    if insight.source == "llm":
        badges.append((f"Facts chosen by local model · {insight.model}", "green"))
    else:
        badges.append(("Plain summary · local model not used", "gray"))
    if any(n.code == "experimental_model" for n in insight.notices):
        badges.append(("Includes experimental model", "violet"))
    # One line of inline badges, so a long model name wraps instead of being cut off in a narrow column.
    st.markdown(" ".join(f":{color}-badge[{plain_markdown(label)}]" for label, color in badges))
    if insight.source == "fallback" and insight.reason_text:
        st.caption(f"{insight.reason_text} Showing every available fact.")
    st.markdown("\n".join(f"{number}. {plain_markdown(s.text)}"
                          for number, s in enumerate(insight.statements, 1)))
    for notice in insight.notices:
        st.caption(plain_markdown(notice.text))
    st.caption(f"Evidence saved {eastern_time(datetime.fromisoformat(envelope['recorded_at']))} · "
               f"snapshot {record.sha256[:12]}")


def _store() -> di.InsightStore:
    return di.InsightStore(INSIGHT_DIR)


def nba_status(game_id: str):
    """A fresh read of this game from today's NBA scoreboard, for the gate in Generate and Retry."""
    def read() -> Game | None:
        return next((g for g in fetch_scoreboard().games if g.game_id == game_id), None)
    return read


def _on_generate(state_key: str, matchup: Matchup, mode: str, pilot, decision) -> None:
    """Button callback: runs before the page redraws, so the result and its controls show at once."""
    frozen, _ = experimental_model()
    outcome = di.generate_pregame(matchup, mode=mode, pilot=pilot, frozen=frozen, decision=decision,
                                  context_root=CONTEXT_DIR, store=_store(), client=di.client_from_env(),
                                  now=live.utc_now, status=nba_status(matchup.game.game_id))
    st.session_state[state_key] = outcome  # shown once, on the redraw this click causes


def _on_retry(state_key: str, record: gc.ContextRecord, game: Game) -> None:
    st.session_state[state_key] = di.retry(record, store=_store(), client=di.client_from_env(),
                                           now=live.utc_now, game=game, status=nba_status(game.game_id))


def render_insight(
    matchup: Matchup,
    *,
    is_replay: bool,
    started: bool,
    now: datetime,
    pilot: tuple[experimental.ExperimentalForecast | None, str | None],
    decision: tuple[datetime | None, str | None],
) -> None:
    """Pregame insight: shown from the cache on every render; the model runs only on Generate or Retry."""
    game = matchup.game
    mode = "replay" if is_replay else "live"
    state_key = f"mm-insight-{mode}-{game.game_id}-outcome"
    with st.container(border=True, key="mm-insight"):
        st.header("Game insight")
        st.caption("Every fact and number comes from the saved pregame evidence. The local model only chooses "
                   "which further facts to show; without it you get the same facts as a plain summary.")
        # The outcome of a click made just now (shown once), else whatever the cache holds.
        shown = st.session_state.pop(state_key, None)
        if shown is None or shown.insight is None and shown.message is None:
            try:
                shown = di.pregame_display(context_root=CONTEXT_DIR, store=_store(), game=game, mode=mode,
                                           identity=model_identity, now=now)
            except (gc.ContextError, OSError) as error:
                st.warning(f"Saved insights could not be read: {error}")
                return
        # Recheck the gate now: the lookup or a click may have taken a while, and tipoff may have passed.
        now = live.utc_now()
        started = started or (not is_replay and (not game.is_scheduled or now >= game.tipoff))
        if shown.record is not None and not shown.historical and di.is_historical(shown.record, now, game):
            shown = replace(shown, historical=True)
        can_generate = (matchup.forecast is not None or pilot[0] is not None) and not started
        generate_column, retry_column = st.columns(2)
        generate_column.button("Generate insight", key=f"mm-generate-{mode}-{game.game_id}",
                               disabled=not can_generate, on_click=_on_generate,
                               args=(state_key, matchup, mode, pilot, decision),
                               help="Saves this matchup's pregame evidence, then asks the local model once.")
        if shown.insight is not None and shown.insight.source == "fallback" and not shown.historical:
            retry_column.button("Retry with local model", key=f"mm-retry-{mode}-{game.game_id}",
                                on_click=_on_retry, args=(state_key, shown.record, game))
        empty = ("Not generated yet." if can_generate else
                 "No saved pregame insight for this game." if started else
                 "No forecast is available to explain.")
        render_insight_outcome(shown, empty=empty)


def _load_results(games_loader) -> list[Game]:
    try:
        return games_loader()
    except DataError:
        return []  # a saved final is still used when the results hold none


def _on_recap(state_key: str, mode: str, game_id: str, games_loader) -> None:
    """Reconcile the snapshot with a fresh read of the NBA results at the click.

    A verified correction is used, conflicting results withhold the recap, and a
    saved final is used alone only when the results hold no final for the game.
    """
    st.session_state[state_key] = di.generate_recap_now(
        context_root=CONTEXT_DIR, store=_store(), game_id=game_id, mode=mode,
        games=_load_results(games_loader), client=di.client_from_env())


def render_recaps(mode: str, games_loader, fresh_loader=None) -> None:
    """Final recaps for previously saved games; generated only on an explicit click.

    ``games_loader`` may be cached for display; ``fresh_loader`` (default: the same)
    is read again when a recap is generated.
    """
    with st.container(border=True, key="mm-recap"):
        st.header("Final recap")
        try:
            saved = di.saved_games(CONTEXT_DIR, mode)
        except OSError as error:
            st.warning(f"Saved games could not be read: {error}")
            return
        if not saved:
            st.caption("Generate a pregame insight to save a game. Its recap becomes available after a verified "
                       "NBA final.")
            return
        labels = {label: game_id for game_id, label in saved}
        game_id = labels[st.selectbox("Saved game", list(labels), key=f"mm-recap-game-{mode}")]
        state_key = f"mm-recap-{mode}-{game_id}-outcome"
        shown = st.session_state.pop(state_key, None)
        if shown is None:
            try:
                games = games_loader()
            except DataError as error:
                st.caption(f"NBA results are unavailable right now ({error}); showing any saved final.")
                games = []
            shown = di.recap_display(context_root=CONTEXT_DIR, store=_store(), game_id=game_id, mode=mode,
                                     games=games, identity=model_identity)
        if shown.final is not None:
            label = ("Retry with local model" if shown.insight is not None and shown.insight.source == "fallback"
                     else None if shown.insight is not None else "Generate recap")
            if label:
                st.button(label, key=f"mm-recap-generate-{mode}-{game_id}", on_click=_on_recap,
                          args=(state_key, mode, game_id, fresh_loader or games_loader))
        render_insight_outcome(shown, empty="Not generated yet.")


def replay_results() -> list[Game]:
    return list(load_saved_schedule(replay.DEFAULT_RESULTS).games)


def live_results() -> list[Game]:
    return list(elo_history().games)


def live_results_now() -> list[Game]:
    """An uncached read of the NBA season results, for a recap click."""
    return list(fetch_schedule().games)


def show_replay() -> None:
    try:
        matchup, schedule, decision = replay.load_replay_bundle(
            replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
    except replay.ReplayError as error:
        st.error(str(error))
        return
    st.badge(f"Replay · {matchup.game.schedule_date:%b %d, %Y}", color="blue")
    st.selectbox("Matchup", [matchup.game.label])
    render_matchup(matchup, is_replay=True, pilot=replay_experimental(matchup, schedule), decision=decision)
    render_recaps("replay", replay_results)


def replay_experimental(
    matchup: Matchup, schedule: Schedule | None,
) -> tuple[experimental.ExperimentalForecast | None, str | None]:
    frozen, reason = experimental_model()
    if frozen is None:
        return None, reason
    return experimental.for_game(frozen, matchup.game, schedule, matchup.forecast, backtest=True)


@st.fragment(run_every=LIVE_REFRESH_SECONDS)
def show_live() -> None:
    show_live_slate()
    render_recaps("live", live_results, live_results_now)  # reachable without today's slate


def show_live_slate() -> None:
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
    st.set_page_config(page_title="MarketMind | NBA", page_icon="🏀", layout="wide")
    st.html(presentation.GLOBAL_CSS)
    with st.sidebar:
        st.html('<p class="mm-wordmark">MarketMind</p>'
                '<p class="mm-tagline">NBA pregame win forecasts beside Kalshi prices</p>')
        mode = st.radio("Data", [REPLAY, LIVE], horizontal=True)
    if mode == LIVE:
        show_live()
    else:
        show_replay()


if __name__ == "__main__":
    main()
