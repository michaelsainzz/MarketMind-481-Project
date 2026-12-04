"""MM-909 presentation layer: global CSS and the two-team probability header.

Pure string builders so the header can be tested without Streamlit. The header
plots model probabilities only. Prices stay in the Kalshi panel, and the caller
passes no forecast once the pregame gate closes.
"""

from decimal import Decimal
from html import escape

from .models import Forecast, Game


# Mid-tone series colors that keep at least 3:1 contrast on both the light
# chalk and dark navy grounds defined in .streamlit/config.toml.
ELO_COLOR = "#3F72B8"
EXPERIMENTAL_COLOR = "#1A9A8E"
MARKET_COLOR = "#B5772C"

GLOBAL_CSS = """
<style>
.st-key-mm-elo { border-top: 4px solid #3F72B8 !important; }
.st-key-mm-experimental { border-top: 4px dashed #1A9A8E !important; }
.st-key-mm-market { border-top: 4px solid #B5772C !important; }
.st-key-mm-market [data-testid="stMetricValue"] { color: #B5772C; }
[data-testid="stMetricValue"], .mm-num {
  font-family: "Big Shoulders Display", "Arial Narrow", sans-serif;
  font-variant-numeric: tabular-nums lining-nums;
  letter-spacing: 0.01em;
}
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {
  white-space: normal !important; overflow: visible !important; text-overflow: clip !important;
}
[data-testid="stMetricLabel"] p { font-size: 0.85rem; opacity: 0.8; line-height: 1.25; }
[data-testid="stMarkdownContainer"] a[href*="kalshi.com/trade-api"] {
  font-size: 0.78rem; overflow-wrap: anywhere;
}
[data-testid="stMainBlockContainer"] { max-width: 1180px; }
.mm-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
h1, h2, h3 { letter-spacing: 0.005em; }
.mm-wordmark {
  font-family: "Big Shoulders Display", "Arial Narrow", sans-serif;
  font-weight: 800; font-size: 2.1rem; line-height: 1; margin: 0;
}
.mm-tagline { font-size: 0.9rem; opacity: 0.75; margin: 0.3rem 0 0; }

.mm-header { margin: 0.25rem 0 1.75rem; }
.mm-teams {
  display: grid; grid-template-columns: 1fr auto 1fr; align-items: end; gap: 1rem;
}
.mm-team { min-width: 0; }
.mm-team--home { text-align: right; }
.mm-team-name {
  font-family: "Big Shoulders Display", "Arial Narrow", sans-serif;
  font-weight: 800; font-size: clamp(1.6rem, 4.2vw, 3.1rem); line-height: 0.95;
  margin: 0; overflow-wrap: anywhere;
}
.mm-team-role { font-size: 0.85rem; opacity: 0.7; margin: 0 0 0.35rem; }
.mm-at { font-size: 1rem; opacity: 0.55; padding-bottom: 0.35rem; }
.mm-prob {
  font-size: clamp(2.2rem, 6vw, 4.4rem); font-weight: 700; line-height: 1;
  margin: 0.5rem 0 0;
}
.mm-scale { position: relative; height: 2.25rem; margin: 1rem 0 0.4rem; }
.mm-track {
  position: absolute; left: 0; right: 0; top: 50%; height: 6px; transform: translateY(-50%);
  border-radius: 3px; background: color-mix(in srgb, currentColor 14%, transparent);
}
.mm-midline {
  position: absolute; left: 50%; top: 0.2rem; bottom: 0.2rem; width: 1px;
  background: color-mix(in srgb, currentColor 40%, transparent);
}
.mm-mark {
  position: absolute; top: 50%; width: 18px; height: 18px; border-radius: 50%;
  transform: translate(-50%, -50%); box-sizing: border-box;
}
.mm-mark--elo { background: var(--mm-elo); }
.mm-mark--exp { border: 3px solid var(--mm-exp); background: transparent; width: 22px; height: 22px; }
.mm-legend {
  display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.25rem 1.25rem;
  font-size: 0.88rem; opacity: 0.85;
}
.mm-legend span { display: inline-flex; align-items: center; gap: 0.4rem; }
.mm-key { width: 11px; height: 11px; border-radius: 50%; display: inline-block; box-sizing: border-box; }
.mm-note { font-size: 0.95rem; opacity: 0.8; margin: 0.9rem 0 0; }
@media (max-width: 640px) {
  .mm-teams { grid-template-columns: 1fr 1fr; }
  .mm-at { display: none; }
}
</style>
"""


def _pct(value: Decimal | float) -> str:
    return f"{value:.1%}".replace(".0%", "%")


def _position(home_probability: Decimal | float) -> str:
    clamped = min(max(float(home_probability), 0.0), 1.0)
    return f"{clamped * 100:.2f}%"


def matchup_header(
    game: Game,
    elo: Forecast | None,
    experimental: Forecast | None = None,
    *,
    note: str | None = None,
) -> str:
    """HTML for the scorer's-table header.

    The scale runs from the away team (left) to the home team (right); a mark's
    position is the home team's win probability. Pass ``elo=None`` and
    ``experimental=None`` whenever the pregame gate withholds forecasts: the
    header then shows the teams and ``note`` with no numbers.
    """
    away, home = escape(game.away.label), escape(game.home.label)
    style = f"--mm-elo:{ELO_COLOR};--mm-exp:{EXPERIMENTAL_COLOR};"

    def team(name: str, role: str, side: str, probability: float | None) -> str:
        prob = (f'<p class="mm-prob mm-num"><span class="mm-sr">Elo win probability </span>{_pct(probability)}</p>'
                if probability is not None else "")
        return (f'<div class="mm-team mm-team--{side}"><p class="mm-team-role">{role}</p>'
                f'<p class="mm-team-name">{name}</p>{prob}</div>')

    teams = (
        '<div class="mm-teams">'
        + team(away, "Away", "away", elo.away_win_probability if elo else None)
        + '<div class="mm-at" aria-hidden="true">at</div>'
        + team(home, "Home", "home", elo.home_win_probability if elo else None)
        + "</div>"
    )
    parts = [f'<section class="mm-header" style="{style}" aria-label="{away} at {home}">', teams]
    if elo is not None:
        marks = [f'<span class="mm-mark mm-mark--elo" style="left:{_position(elo.home_win_probability)}" '
                 f'title="Elo: {home} {_pct(elo.home_win_probability)}"></span>']
        legend = [f'<span><i class="mm-key" style="background:var(--mm-elo)"></i>'
                  f'Elo · {home} {_pct(elo.home_win_probability)}</span>']
        if experimental is not None:
            marks.append(
                f'<span class="mm-mark mm-mark--exp" style="left:{_position(experimental.home_win_probability)}" '
                f'title="Experimental: {home} {_pct(experimental.home_win_probability)}"></span>')
            legend.append(f'<span><i class="mm-key" style="border:2px solid var(--mm-exp)"></i>'
                          f'Experimental · {home} {_pct(experimental.home_win_probability)}</span>')
        parts.append('<div class="mm-scale" role="img" aria-label="Model win probabilities, '
                     f'{away} on the left, {home} on the right">'
                     '<div class="mm-track"></div><div class="mm-midline"></div>'
                     + "".join(marks) + "</div>")
        parts.append('<div class="mm-legend">' + "".join(legend)
                     + "<span>Model probabilities, not prices</span></div>")
    if note:
        parts.append(f'<p class="mm-note">{escape(note)}</p>')
    parts.append("</section>")
    return "".join(parts)
