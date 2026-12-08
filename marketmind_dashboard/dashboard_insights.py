"""Generate, cache and look up game insights for the dashboard (MM-AI-004).

The Streamlit page stays thin; everything it needs is here and runs without
Streamlit or Ollama:

* :class:`InsightStore` is a bounded local cache of accepted insights and
  deterministic fallbacks under the ignored ``data/private/insights``. Each
  entry is one file named by MM-AI-003's ``cache_key`` (evidence, recap type,
  final, catalog fingerprint, model identity and versions), written atomically.
  A cached entry is re-checked against a freshly built catalog before it is
  shown, so a stale or edited file is a miss, never a display.
* :func:`generate_pregame` is the dashboard's explicit Generate: it saves the
  exact pregame evidence first (a live save rechecks tipoff and status), then
  makes at most one bounded request, caches the result and reports whether
  tipoff passed meanwhile. :func:`retry` regenerates for an already saved
  snapshot. :func:`generate_recap` does the same for a verified final.
* :func:`pregame_display` and :func:`recap_display` only read files and the
  cache. Automatic refreshes call these, so they never run the model.

An LLM answer is cached under the exact installed model (tag and digest,
resolved from Ollama when generating and when looking up), a fallback under
``insights.DETERMINISTIC_MODEL``; a lookup prefers the former.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Iterable

from . import game_context as gc
from . import insights
from .local_llm import FailureKind, GenerationFailure, LocalLLMConfigError, OllamaClient, same_model_tag
from .models import Game, Matchup


DEFAULT_INSIGHT_DIR = Path("data/private/insights")
CACHE_VERSION = "mm-ai-004.insight-cache.v1"
MAX_ENTRIES = 500
MAX_ENTRY_BYTES = 256 * 1024
IDENTITY_TIMEOUT_SECONDS = 3.0  # the /api/tags check runs during a render, so it must fail fast
_KEY = re.compile(r"[0-9a-f]{64}")


class InsightCacheError(ValueError):
    """A cache entry cannot be written."""


# --------------------------------------------------------------------------- cached insights


def insight_from_dict(catalog: insights.Catalog, data: Any, *, identity: str | None = None) -> insights.Insight:
    """Rebuild a cached insight from ``Insight.as_dict`` output, or raise ``InsightError``.

    Every claim must be in ``catalog`` and is re-rendered from it; the order must
    be a valid outcome for its source (core then 1-4 distinct optional claims for
    ``llm``; every catalog claim for ``fallback``); notices, hashes and versions
    must match what this code would produce today. Nothing displayed is taken
    from the file as written: a fallback's reason text comes from its reason
    code, and an ``llm`` entry is accepted only for ``identity`` (``tag@digest``)
    and labeled with that tag.
    """
    def require(condition: object, message: str) -> None:
        if not condition:
            raise insights.InsightError(f"cached insight rejected: {message}")

    require(isinstance(data, dict), "not an object")
    require(data.get("insight_version") == insights.INSIGHT_VERSION
            and data.get("prompt_version") == insights.PROMPT_VERSION
            and data.get("response_schema_version") == insights.RESPONSE_SCHEMA_VERSION, "version")
    require(data.get("recap_type") == catalog.recap_type and data.get("evidence_sha256") == catalog.evidence_sha256
            and data.get("final_sha256") == catalog.final_sha256 and data.get("catalog_sha256") == catalog.sha256,
            "evidence")
    source = data.get("source")
    require(source in ("llm", "fallback"), "source")
    raw = data.get("statements")
    require(isinstance(raw, list), "statements")
    claims = []
    for item in raw:
        require(isinstance(item, dict) and isinstance(item.get("claim"), dict), "statement")
        fields = item["claim"]
        require(set(fields) == set(insights.CLAIM_FIELDS) and isinstance(fields.get("evidence"), list), "claim")
        claim = insights.Claim(fields["type"], tuple(fields["evidence"]), fields["model"], fields["team"],
                               fields["input"], fields["value"], fields["unit"])
        require(claim in catalog.text and item.get("text") == catalog.text[claim], "claim not in catalog")
        claims.append(claim)
    if source == "fallback":
        require(tuple(claims) == catalog.claims, "fallback must show every claim")
    else:
        core, chosen = tuple(claims[:len(catalog.core)]), claims[len(catalog.core):]
        require(core == catalog.core, "core")
        require(1 <= len(chosen) <= insights.MAX_EXTRA_CLAIMS and len(set(chosen)) == len(chosen)
                and all(claim in catalog.optional for claim in chosen), "choices")
    notices = tuple(insights.Notice(n["code"], n["text"], tuple(n["evidence"]))
                    for n in data.get("notices", []) if isinstance(n, dict)
                    and isinstance(n.get("evidence"), list))
    require(notices == catalog.notices, "notices")
    if source == "fallback":
        reason = data.get("reason")
        require(reason in insights.FALLBACK_REASONS, "fallback reason")
        reason_text, model = insights.FALLBACK_REASONS[reason], None
    else:
        tag = identity.split("@", 1)[0] if identity else None
        require(tag is not None and data.get("reason") is None and isinstance(data.get("model"), str)
                and same_model_tag(data["model"], tag), "model")
        reason, reason_text, model = None, None, data["model"]
    latency = data.get("latency_seconds")
    return insights.Insight(
        recap_type=catalog.recap_type, source=source,
        statements=tuple(insights.Statement(claim, catalog.text[claim]) for claim in claims),
        notices=catalog.notices, evidence_sha256=catalog.evidence_sha256, final_sha256=catalog.final_sha256,
        catalog_sha256=catalog.sha256, reason=reason, reason_text=reason_text, requested_model=model,
        model=model,
        latency_seconds=latency if isinstance(latency, (int, float)) and not isinstance(latency, bool) else None)


class InsightStore:
    """``<root>/<cache key>.json``; atomic writes, a per-entry size cap and at most ``max_entries`` files."""

    def __init__(self, root: Path = DEFAULT_INSIGHT_DIR, *, max_entries: int = MAX_ENTRIES,
                 clock: Callable[[], datetime] | None = None):
        self.root = Path(root)
        self.max_entries = max_entries
        self._clock = clock or (lambda: datetime.now().astimezone())

    def _path(self, key: str) -> Path:
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            raise InsightCacheError("invalid cache key")
        return self.root / f"{key}.json"

    def get(self, key: str, catalog: insights.Catalog, *, identity: str | None = None) -> insights.Insight | None:
        """The cached insight for ``key`` if it is still valid for ``catalog`` (and ``identity``); otherwise None."""
        path = self._path(key)
        try:
            if self.root.is_symlink() or path.is_symlink() or not path.is_file():
                return None
            if path.stat().st_size > MAX_ENTRY_BYTES:
                return None
            entry = json.loads(path.read_bytes())
            if not isinstance(entry, dict) or entry.get("cache_version") != CACHE_VERSION or entry.get("key") != key:
                return None
            return insight_from_dict(catalog, entry.get("insight"), identity=identity)
        except (OSError, ValueError, TypeError, KeyError, insights.InsightError):
            return None

    def put(self, key: str, insight: insights.Insight) -> Path:
        path = self._path(key)
        if insight.source not in ("llm", "fallback"):
            raise InsightCacheError("only generated insights are cached")
        data = json.dumps({"cache_version": CACHE_VERSION, "key": key, "saved_at": self._clock().isoformat(),
                           "insight": insight.as_dict()}, sort_keys=True, ensure_ascii=True,
                          allow_nan=False).encode("ascii")
        if len(data) > MAX_ENTRY_BYTES:
            raise InsightCacheError("the insight is larger than the cache entry limit")
        if self.root.is_symlink():
            raise InsightCacheError("the cache directory may not be a symbolic link")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.is_symlink():
            raise InsightCacheError("cache entries may not be symbolic links")
        with NamedTemporaryFile(dir=self.root, prefix=".tmp-", delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        self._prune(keep=path)
        return path

    def _prune(self, *, keep: Path) -> None:
        entries = [p for p in self.root.glob("*.json") if _KEY.fullmatch(p.stem) and not p.is_symlink()]
        excess = len(entries) - self.max_entries
        if excess <= 0:
            return
        entries.sort(key=lambda p: (p.stat().st_mtime, p.name))
        for path in [p for p in entries if p != keep][:excess]:
            path.unlink(missing_ok=True)


# --------------------------------------------------------------------------- model identity


class _Unavailable:
    """Stands in for the client when the model cannot be identified, so no inference is attempted."""

    def __init__(self, kind: FailureKind, message: str):
        self._failure = GenerationFailure(kind, message)

    def generate(self, *args, **kwargs) -> GenerationFailure:
        return self._failure


def client_from_env() -> OllamaClient:
    """The configured local client (off unless ``MARKETMIND_LLM_ENABLED`` is true). Makes no request."""
    return OllamaClient.from_env()


def identity_client(client: OllamaClient) -> OllamaClient:
    """``client`` with at most :data:`IDENTITY_TIMEOUT_SECONDS` per request, for the model check on a render."""
    config = getattr(client, "config", None)
    if not isinstance(client, OllamaClient) or config is None or config.timeout_seconds <= IDENTITY_TIMEOUT_SECONDS:
        return client
    try:
        return OllamaClient(replace(config, timeout_seconds=IDENTITY_TIMEOUT_SECONDS))
    except LocalLLMConfigError:
        return client


def model_identity(client: Any) -> tuple[str | None, GenerationFailure | None]:
    """``("<tag>@<digest>", None)`` for the installed configured model, or ``(None, failure)``.

    Disabled or invalid settings return without a request; otherwise this is one
    ``GET /api/tags`` (no inference).
    """
    if client is None:
        return None, GenerationFailure(FailureKind.DISABLED, "no local language model client")
    config = client.config
    if config is None:
        return None, GenerationFailure(FailureKind.INVALID_CONFIG, "the local language model settings are invalid")
    if not config.enabled:
        return None, GenerationFailure(FailureKind.DISABLED, "the local language model is turned off")
    models = client.installed_models()
    if isinstance(models, GenerationFailure):
        return None, models
    for model in models:
        if same_model_tag(model.name, config.model):
            return f"{model.name}@{model.digest}", None
    return None, GenerationFailure(FailureKind.MODEL_MISSING, f"{config.model} is not installed")


def _key(catalog: insights.Catalog, model: str) -> str:
    return insights.cache_key(evidence_sha256=catalog.evidence_sha256, recap_type=catalog.recap_type,
                              final_sha256=catalog.final_sha256, catalog_sha256=catalog.sha256, model=model)


def lookup(store: InsightStore, record: gc.ContextRecord, final: gc.ContextRecord | None,
           identity: str | None) -> insights.Insight | None:
    """A cached insight for this evidence: the identified model's answer first, then a cached fallback."""
    catalog = insights.build_catalog(record, final)
    if identity:
        hit = store.get(_key(catalog, identity), catalog, identity=identity)
        if hit is not None and hit.source == "llm":
            return hit
    hit = store.get(_key(catalog, insights.DETERMINISTIC_MODEL), catalog)
    return hit if hit is not None and hit.source == "fallback" else None


def _generate(store: InsightStore, record: gc.ContextRecord, final: gc.ContextRecord | None,
              client: Any) -> insights.Insight:
    identity, failure = model_identity(client)
    caller = client if identity else _Unavailable(failure.kind, failure.message)
    recap = insights.POSTGAME if final is not None else insights.PREGAME
    insight = insights.generate_insight(record, recap_type=recap, final=final, client=caller)
    catalog = insights.build_catalog(record, final)
    model = identity if insight.source == "llm" else insights.DETERMINISTIC_MODEL
    try:
        store.put(_key(catalog, model), insight)
    except (OSError, InsightCacheError):
        pass  # the insight is still shown; only caching failed
    return insight


# --------------------------------------------------------------------------- dashboard flows


@dataclass(frozen=True)
class Outcome:
    """What one Generate, Retry or lookup produced for the page."""

    record: gc.ContextRecord | None
    insight: insights.Insight | None
    message: str | None = None
    historical: bool = False     # the game has started: the saved pregame insight is not current
    final: gc.ContextRecord | None = None
    final_reason: str | None = None


Identity = str | None | Callable[[], str | None]  # a model identity, or a lazy check for one
NO_STATUS = "The NBA game status could not be rechecked, so nothing was saved or generated."


def _resolve(identity) -> str | None:
    return identity() if callable(identity) else identity


def _current(game: Game, status: Callable[[], Game | None] | None) -> Game | None:
    """The game as NBA reports it now (``status``), or ``game`` when no recheck is configured."""
    if status is None:
        return game
    try:
        current = status()
    except Exception:  # noqa: BLE001 - any read failure closes the gate
        return None
    return current if isinstance(current, Game) and current.game_id == game.game_id else None


def is_historical(record: gc.ContextRecord, now: datetime, game: Game | None) -> bool:
    """True when ``record`` is a live pregame snapshot whose game has started (by clock or NBA status)."""
    if record.mode != "live":
        return False
    try:
        gc.still_pregame(record, now, game)
    except gc.ContextError:
        return True
    return False


def generate_pregame(matchup: Matchup, *, mode: str, pilot: tuple, frozen, decision: tuple = (None, None),
                     context_root: Path, store: InsightStore, client: Any,
                     now: Callable[[], datetime], status: Callable[[], Game | None] | None = None) -> Outcome:
    """Explicit Generate: save the pregame evidence, then at most one request.

    Live: a new snapshot is built and saved at ``now()``; the save rechecks
    tipoff and status, so nothing is saved or generated once the game has
    started. ``status`` rereads the game from NBA first (an early start closes
    the gate even before the scheduled tipoff); if it cannot be read, nothing
    is saved. Replay: the already saved replay snapshot is reused (its
    evidence is fixed), otherwise one is saved.
    """
    game = matchup.game
    if mode == "live":
        game = _current(game, status)
        if game is None:
            return Outcome(None, None, NO_STATUS)
    result, issue = pilot
    decision_time, decision_issue = decision
    record = None
    try:
        if mode == "replay":
            records, _ = gc.saved_snapshots(context_root, game.game_id, mode)
            record = gc.select_snapshot(records, game_id=game.game_id, mode=mode)
        if record is None:
            record = gc.build_pregame(matchup, mode=mode, recorded_at=now(), experimental=result,
                                      experimental_issue=issue, frozen=frozen,
                                      decision_time=decision_time if mode == "replay" else None,
                                      decision_issue=decision_issue if mode == "replay" else None)
            gc.save_snapshot(context_root, record, now=now(), current_game=game)
    except gc.ContextError as exc:
        return Outcome(None, None, f"No pregame evidence was saved, so nothing was generated: {exc}.")
    except OSError as exc:
        return Outcome(None, None, "No pregame evidence was saved, so nothing was generated: the evidence "
                                   f"could not be read or written ({exc.strerror or type(exc).__name__}).")
    insight = _generate(store, record, None, client)
    return Outcome(record, insight, historical=is_historical(record, now(), game))


def retry(record: gc.ContextRecord, *, final: gc.ContextRecord | None = None, store: InsightStore, client: Any,
          now: Callable[[], datetime], game: Game | None = None,
          status: Callable[[], Game | None] | None = None) -> Outcome:
    """Explicit Retry for an already saved snapshot (and final). A live pregame retry needs the gate open."""
    if final is None and record.mode == "live" and game is not None:
        game = _current(game, status)
        if game is None:
            return Outcome(record, None, NO_STATUS.replace("saved or generated", "regenerated"), historical=False)
    if final is None and is_historical(record, now(), game):
        return Outcome(record, None, "The game has started, so the pregame insight is not regenerated.",
                       historical=True)
    insight = _generate(store, record, final, client)
    return Outcome(record, insight, historical=final is None and is_historical(record, now(), game), final=final)


def pregame_display(*, context_root: Path, store: InsightStore, game: Game, mode: str, identity: Identity,
                    now: datetime) -> Outcome:
    """MM-AI-002's selected snapshot for this game and its cached insight.

    ``identity`` may be a callable: it is called (one ``/api/tags`` check) only
    when there is saved evidence to look up.
    """
    records, _ = gc.saved_snapshots(context_root, game.game_id, mode)
    record = gc.select_snapshot(records, game_id=game.game_id, mode=mode)
    if record is None:
        return Outcome(None, None)
    return Outcome(record, lookup(store, record, None, _resolve(identity)),
                   historical=is_historical(record, now, game))


def saved_games(context_root: Path, mode: str) -> list[tuple[str, str]]:
    """``(game_id, label)`` for every game with a valid saved snapshot in ``mode``, newest tipoff first."""
    root = Path(context_root)
    found = []
    if not root.is_dir() or root.is_symlink():
        return found
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.is_symlink():
            continue
        try:
            records, _ = gc.saved_snapshots(root, directory.name, mode)
        except gc.ContextError:
            continue
        record = gc.select_snapshot(records, game_id=directory.name, mode=mode)
        if record is None:
            continue
        game = record.envelope["game"]
        found.append((game["tipoff"], directory.name,
                      f"{game['away']['code']} at {game['home']['code']} · {game['schedule_date']}"))
    found.sort(reverse=True)
    return [(game_id, label) for _, game_id, label in found]


# Streamlit sessions are threads of one server process: one lock makes each final's
# read-compare-write atomic, so overlapping renders keep the newest verified final.
_FINAL_LOCK = threading.Lock()


def _same_result(a: gc.ContextRecord, b: gc.ContextRecord) -> bool:
    keys = ("home_score", "away_score", "winner")
    return all(a.envelope["final"][k] == b.envelope["final"][k] for k in keys)


def _observed(final: gc.ContextRecord) -> datetime:
    return datetime.fromisoformat(final.envelope["final"]["observed_at"].replace("Z", "+00:00"))


def _read_seen(path: Path) -> datetime | None:
    """The latest verified observation of this game's final, or None if absent or unreadable."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
            return None
        stamp = datetime.fromisoformat(json.loads(path.read_text())["observed_at"])
        return stamp if stamp.tzinfo is not None else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _write_seen(path: Path, stamp: datetime) -> None:
    """Record ``stamp`` as the latest verified observation (atomic; best effort)."""
    temporary = None
    try:
        if path.is_symlink():
            return
        with NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump({"observed_at": stamp.isoformat()}, handle)
        os.replace(temporary, path)
    except OSError:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _save_final(context_root: Path, final: gc.ContextRecord, seen_path: Path) -> gc.ContextRecord:
    try:
        gc.save_final(context_root, final)
        _write_seen(seen_path, _observed(final))
    except (gc.ContextError, OSError):
        pass  # the verified final is still used for this render
    return final


def recap_display(*, context_root: Path, store: InsightStore, game_id: str, mode: str, games: Iterable[Game],
                  identity: Identity, now: datetime | None = None) -> Outcome:
    """The selected snapshot, its verified final and any cached recap. No inference.

    The NBA results in ``games`` are always reconciled with a saved final: the
    same result keeps the saved final (and its cached recap); a different
    verified result replaces it; conflicting or invalid evidence withholds the
    recap. A different result replaces the saved final only if it was
    observed after the latest verified observation of this game (a newer read
    of the same score also advances that time, beside the final), so an older
    or delayed read never undoes a correction. Only when the results hold no
    final for the game (for example, a feed outage) is the saved final used
    alone, provided it had already been observed by the current as-of time.
    """
    records, _ = gc.saved_snapshots(context_root, game_id, mode)
    record = gc.select_snapshot(records, game_id=game_id, mode=mode)
    if record is None:
        return Outcome(None, None, "No valid saved pregame evidence for this game.")
    final_path = Path(context_root) / game_id / mode / f"{record.sha256}.final.json"
    seen_path = final_path.with_name(f"{record.sha256}.final-seen.json")
    now = now or datetime.now(timezone.utc)
    final, reason = gc.resolve_final(record, games, now=now)
    with _FINAL_LOCK:
        saved = None
        if final_path.is_file():
            try:
                saved = gc.load_final(final_path)
                if _observed(saved) > now:
                    saved = None
                    if reason == "final_not_available":
                        reason = "final_observed_in_future"
            except gc.ContextError:
                saved = None
        if final is None and reason == "final_not_available" and saved is not None:
            final, reason = saved, None
        elif final is not None and saved is not None:
            latest = max(filter(None, (_observed(saved), _read_seen(seen_path))))
            if _observed(final) <= latest:
                final = saved  # not newer than what was already verified
            elif _same_result(final, saved):
                _write_seen(seen_path, _observed(final))
                final = saved  # confirmed: keep the saved final and its cached recap
            else:
                final = _save_final(context_root, final, seen_path)
        elif final is not None:
            final = _save_final(context_root, final, seen_path)
    if final is None:
        return Outcome(record, None, insights.FINAL_REASONS.get(reason, "The NBA final could not be verified."),
                       final_reason=reason)
    return Outcome(record, lookup(store, record, final, _resolve(identity)), final=final)


def generate_recap_now(*, context_root: Path, store: InsightStore, game_id: str, mode: str,
                       games: Iterable[Game], client: Any, now: datetime | None = None) -> Outcome:
    """Explicit Generate or Retry recap: reconcile the selected snapshot and ``games`` again, then generate.

    The final shown when the button was drawn may since have been corrected or
    contradicted; only a final that verifies now is used, otherwise nothing is sent.
    """
    try:
        current = recap_display(context_root=context_root, store=store, game_id=game_id, mode=mode,
                                games=games, identity=None, now=now)
    except (gc.ContextError, OSError) as exc:
        return Outcome(None, None, f"The saved game could not be read, so nothing was generated: {exc}.")
    return generate_recap(current, store=store, client=client)


def generate_recap(outcome: Outcome, *, store: InsightStore, client: Any) -> Outcome:
    """Explicit Generate or Retry for a verified final shown by :func:`recap_display`."""
    if outcome.record is None or outcome.final is None:
        return outcome
    insight = _generate(store, outcome.record, outcome.final, client)
    return Outcome(outcome.record, insight, final=outcome.final)
