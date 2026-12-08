"""MM-AI-004: generating, caching and looking up insights for the dashboard.

Fixtures reuse MM-AI-002's saved Dec 1 IND at CLE replay (and its live-shifted
variant) and the saved NBA results. ``FakeClient`` plays a local model that
returns the first optional catalog claim from its prompt; no Ollama is needed.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from marketmind_dashboard import dashboard_insights as di, game_context as gc, insights, local_llm, nba
from marketmind_dashboard.models import DataError
from marketmind_dashboard.local_llm import (
    FailureKind, GenerationFailure, GenerationResult, InstalledModel, LocalLLMConfig,
)
from tests.test_mm_ai_002_game_context import (
    CUTOFF, DECISION, FROZEN, GAME, MATCHUP, PILOT, RESULTS, final_games, live_inputs, synthetic_final,
)

DIGEST = "d63f830f28d5" + "0" * 52
GAMES = nba.load_saved_schedule(RESULTS).games


def installed(name="qwen3.5:9b", digest=DIGEST):
    return InstalledModel(name=name, digest=digest, size_bytes=1, parameter_size="9.7B", quantization="nvfp4",
                          format="safetensors", family="qwen", modified_at=None)


def corrected_final(home_score, away_score, hours=7):
    """A final observed later than ``synthetic_final``'s default (tipoff + 4 h), as a correction would be."""
    final = synthetic_final(home_score, away_score)
    return replace(final, source=replace(final.source, observed_at=GAME.tipoff + timedelta(hours=hours)))


class FakeClient:
    """A local model that picks the first optional claim offered in the prompt."""

    def __init__(self, *, enabled=True, models=None, failure=None, on_generate=None):
        self.config = LocalLLMConfig(enabled=enabled)
        self.models = [installed()] if models is None else models
        self.failure = failure
        self.on_generate = on_generate
        self.generate_calls = 0
        self.tags_calls = 0

    def installed_models(self):
        self.tags_calls += 1
        return self.models

    def generate(self, prompt, response_schema, *, system=None, allow_fallback=True, **kwargs):
        self.generate_calls += 1
        assert allow_fallback is False
        if self.on_generate:
            self.on_generate()
        if self.failure is not None:
            return self.failure
        first = next(line.split(". ", 1)[1] for line in prompt.splitlines() if line[:3] == "1. ")
        return GenerationResult(data={"schema_version": insights.RESPONSE_SCHEMA_VERSION,
                                      "claims": [json.loads(first)]},
                                requested_model="qwen3.5:9b", model="qwen3.5:9b", used_fallback=False,
                                latency_seconds=1.0)


class NoInference(FakeClient):
    def generate(self, *args, **kwargs):  # pragma: no cover - failing is the point
        raise AssertionError("display must never run the model")


class Clock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.ctx = self.tmp / "ctx"
        self.store = di.InsightStore(self.tmp / "insights")

    def replay(self, client, *, days=5, **kwargs):
        return di.generate_pregame(MATCHUP, mode="replay", pilot=(PILOT, None), frozen=FROZEN,
                                   decision=(DECISION, None), context_root=self.ctx, store=self.store,
                                   client=client, now=Clock(GAME.tipoff + timedelta(days=days)), **kwargs)

    def live(self, client, clock, **kwargs):
        matchup, pilot = live_inputs()
        return di.generate_pregame(matchup, mode="live", pilot=(pilot, None), frozen=FROZEN,
                                   context_root=self.ctx, store=self.store, client=client, now=clock, **kwargs)

    def entries(self):
        return sorted(p.name for p in self.store.root.glob("*.json"))


class CacheHitTest(Fixture):
    def test_generate_then_refreshes_hit_the_cache_without_inference(self):
        client = FakeClient()
        outcome = self.replay(client)
        self.assertEqual((outcome.insight.source, client.generate_calls), ("llm", 1))
        identity, _ = di.model_identity(client)
        self.assertEqual(identity, f"qwen3.5:9b@{DIGEST}")
        for _ in range(3):  # automatic refreshes only read
            shown = di.pregame_display(context_root=self.ctx, store=self.store, game=GAME, mode="replay",
                                       identity=identity, now=GAME.tipoff + timedelta(days=5))
            self.assertEqual(shown.record, outcome.record)
            self.assertEqual(shown.insight, outcome.insight)
        self.assertEqual(client.generate_calls, 1)
        # A later Generate on the replay reuses the saved snapshot instead of saving another.
        again = self.replay(client, days=6)
        self.assertEqual(again.record, outcome.record)
        self.assertEqual(len(list((self.ctx / GAME.game_id / "replay").glob("*.json"))), 1)

    def test_display_never_runs_the_model(self):
        self.replay(FakeClient())
        guard = NoInference()
        identity, _ = di.model_identity(guard)
        shown = di.pregame_display(context_root=self.ctx, store=self.store, game=GAME, mode="replay",
                                   identity=identity, now=GAME.tipoff)
        self.assertEqual(shown.insight.source, "llm")

    def test_fallback_is_cached_and_retry_replaces_it(self):
        down = FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow"))
        first = self.replay(down)
        self.assertEqual((first.insight.source, first.insight.reason), ("fallback", "timeout"))
        identity, _ = di.model_identity(down)
        shown = di.lookup(self.store, first.record, None, identity)
        self.assertEqual((shown.source, shown.reason), ("fallback", "timeout"))
        retried = di.retry(first.record, store=self.store, client=FakeClient(), now=Clock(GAME.tipoff))
        self.assertEqual(retried.insight.source, "llm")
        self.assertEqual(di.lookup(self.store, first.record, None, identity).source, "llm")  # LLM preferred
        self.assertEqual(di.lookup(self.store, first.record, None, None).source, "fallback")  # model unknown


class CacheMissTest(Fixture):
    def test_each_key_input_changes_the_entry(self):
        client = FakeClient()
        record = self.replay(client).record
        identity, _ = di.model_identity(client)
        self.assertIsNotNone(di.lookup(self.store, record, None, identity))
        # model: another digest or tag
        self.assertIsNone(di.lookup(self.store, record, None, f"qwen3.5:9b@{'1' * 64}"))
        # prompt or schema version
        with patch.object(insights, "PROMPT_VERSION", "mm-ai-003.prompt.v2"):
            self.assertIsNone(di.lookup(self.store, record, None, identity))
        with patch.object(insights, "RESPONSE_SCHEMA_VERSION", "mm-ai-003.response.v2"):
            self.assertIsNone(di.lookup(self.store, record, None, identity))
        # result: the postgame recap for the same evidence is its own entry
        final, _ = gc.resolve_final(record, final_games())
        self.assertIsNone(di.lookup(self.store, record, final, identity))
        # evidence: a different saved snapshot of the same game
        other = gc.build_pregame(MATCHUP, mode="replay", recorded_at=GAME.tipoff + timedelta(days=9),
                                 experimental=PILOT, frozen=FROZEN, decision_time=DECISION)
        self.assertIsNone(di.lookup(self.store, other, None, identity))
        # catalog: same evidence without the reviewed freeze (contributions withheld)
        with patch.object(gc, "reviewed_frozen", return_value=None):
            self.assertIsNone(di.lookup(self.store, record, None, identity))

    def test_mode_is_part_of_the_entry(self):
        client = FakeClient()
        clock = Clock(CUTOFF + timedelta(seconds=2))
        live = self.live(client, clock)
        replayed = self.replay(client)
        self.assertEqual((live.record.mode, replayed.record.mode), ("live", "replay"))
        self.assertNotEqual(live.insight.catalog_sha256, replayed.insight.catalog_sha256)
        self.assertEqual(len(self.entries()), 2)


class StoreBoundsTest(Fixture):
    def insight(self, record):
        return insights.generate_insight(record)

    def test_atomic_bounded_writes(self):
        store = di.InsightStore(self.tmp / "bounded", max_entries=3)
        record = self.replay(FakeClient()).record
        insight = self.insight(record)
        keys = [f"{i:064x}" for i in range(5)]
        for index, key in enumerate(keys):
            path = store.put(key, insight)
            os.utime(path, (1_000_000 + index, 1_000_000 + index))
        names = sorted(p.name for p in store.root.iterdir())
        self.assertEqual(names, [f"{k}.json" for k in keys[2:]])  # oldest pruned, no temporary files left
        self.assertEqual(oct(store.root.joinpath(names[0]).stat().st_mode & 0o777), "0o600")
        with patch.object(di, "MAX_ENTRY_BYTES", 100):
            with self.assertRaises(di.InsightCacheError):
                store.put("f" * 64, insight)
        with self.assertRaises(di.InsightCacheError):
            store.put("../escape", insight)

    def test_tampered_mismatched_or_linked_entries_are_misses(self):
        record = self.replay(FakeClient()).record
        identity, _ = di.model_identity(FakeClient())
        catalog = insights.build_catalog(record)
        key = insights.cache_key(evidence_sha256=record.sha256, recap_type="pregame", final_sha256=None,
                                 catalog_sha256=catalog.sha256, model=identity)
        path = self.store.root / f"{key}.json"
        original = path.read_text()
        for edit in (
            lambda e: e["insight"]["statements"][0].update(text="Elo gave CLE a 99.9% chance."),
            lambda e: e["insight"]["statements"].pop(),  # core only: not a valid LLM outcome
            lambda e: e["insight"].update(catalog_sha256="0" * 64),
            lambda e: e.update(key="1" * 64),
            lambda e: e["insight"]["notices"].pop(),
            lambda e: e.update(cache_version="mm-ai-004.insight-cache.v0"),
            # core claims out of order: every claim is still in the catalog
            lambda e: e["insight"]["statements"].insert(0, e["insight"]["statements"].pop(1)),
        ):
            entry = json.loads(original)
            edit(entry)
            path.write_text(json.dumps(entry))
            self.assertIsNone(self.store.get(key, catalog, identity=identity))
        path.write_text(original)
        self.assertIsNotNone(self.store.get(key, catalog, identity=identity))
        self.assertIsNone(self.store.get(key, catalog))  # an LLM answer needs the model it is keyed to
        with patch.object(di, "MAX_ENTRY_BYTES", len(original) - 1):  # oversized on disk
            self.assertIsNone(self.store.get(key, catalog, identity=identity))
        path.write_text("{not json")
        self.assertIsNone(self.store.get(key, catalog, identity=identity))
        path.unlink()
        target = self.tmp / "elsewhere.json"
        target.write_text(original)
        path.symlink_to(target)
        self.assertIsNone(self.store.get(key, catalog, identity=identity))


    def test_fallback_entry_must_show_every_claim(self):
        down = FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow"))
        record = self.replay(down).record
        catalog = insights.build_catalog(record)
        key = di._key(catalog, insights.DETERMINISTIC_MODEL)
        path = self.store.root / f"{key}.json"
        self.assertEqual(self.store.get(key, catalog).source, "fallback")
        entry = json.loads(path.read_text())
        entry["insight"]["statements"].pop()
        path.write_text(json.dumps(entry))
        self.assertIsNone(self.store.get(key, catalog))

    def test_a_fallback_in_the_model_slot_is_not_shown_as_the_model(self):
        record = self.replay(FakeClient()).record
        identity, _ = di.model_identity(FakeClient())
        catalog = insights.build_catalog(record)
        fallback = insights.generate_insight(record)  # no client: plain summary
        self.store.put(di._key(catalog, identity), fallback)
        self.assertIsNone(di.lookup(self.store, record, None, identity))


class LiveGateTest(Fixture):
    def test_tipoff_passing_during_generation_marks_the_result_historical(self):
        clock = Clock(CUTOFF + timedelta(seconds=2))
        client = FakeClient(on_generate=lambda: setattr(clock, "now", GAME.tipoff + timedelta(seconds=1)))
        outcome = self.live(client, clock)
        self.assertEqual(outcome.insight.source, "llm")
        self.assertTrue(outcome.historical)  # saved before tipoff, shown as historical now
        self.assertEqual(len(list((self.ctx / GAME.game_id / "live").glob("*.json"))), 1)
        shown = di.pregame_display(context_root=self.ctx, store=self.store, game=GAME, mode="live",
                                   identity=di.model_identity(client)[0], now=clock())
        self.assertTrue(shown.historical)
        retry = di.retry(outcome.record, store=self.store, client=client, now=clock, game=GAME)
        self.assertIsNone(retry.insight)
        self.assertEqual(client.generate_calls, 1)  # no regeneration after tipoff

    def test_generate_after_tipoff_saves_and_sends_nothing(self):
        client = FakeClient()
        outcome = self.live(client, Clock(GAME.tipoff))
        self.assertIsNone(outcome.insight)
        self.assertIn("No pregame evidence was saved", outcome.message)
        self.assertEqual((client.generate_calls, client.tags_calls), (0, 0))
        self.assertFalse((self.ctx / GAME.game_id / "live").exists())

    def test_started_game_status_also_blocks(self):
        matchup, pilot = live_inputs()
        started = replace(matchup, game=replace(matchup.game, status=2))
        client = FakeClient()
        outcome = di.generate_pregame(started, mode="live", pilot=(pilot, None), frozen=FROZEN,
                                      context_root=self.ctx, store=self.store, client=client,
                                      now=Clock(CUTOFF + timedelta(seconds=2)))
        self.assertIsNone(outcome.insight)
        self.assertEqual(client.generate_calls, 0)


    def test_fresh_nba_status_closes_the_gate_before_scheduled_tipoff(self):
        clock = Clock(CUTOFF + timedelta(seconds=2))  # well before the scheduled tipoff
        early = replace(GAME, status=2, status_text="Q1")
        for status, label in ((lambda: early, "started early"), (lambda: None, "not on the scoreboard"),
                              (lambda: (_ for _ in ()).throw(OSError("offline")), "unreadable")):
            with self.subTest(label):
                client = FakeClient()
                outcome = self.live(client, clock, status=status)
                self.assertIsNone(outcome.insight)
                self.assertEqual((client.generate_calls, client.tags_calls), (0, 0))
                self.assertFalse((self.ctx / GAME.game_id / "live").exists())
        client = FakeClient()
        outcome = self.live(client, clock, status=lambda: GAME)  # still scheduled: proceeds
        self.assertEqual(outcome.insight.source, "llm")

    def test_live_retry_rechecks_nba_status(self):
        clock = Clock(CUTOFF + timedelta(seconds=2))
        down = FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow"))
        record = self.live(down, clock).record
        client = FakeClient()
        for status in (lambda: replace(GAME, status=2), lambda: None):
            refused = di.retry(record, store=self.store, client=client, now=clock, game=GAME, status=status)
            self.assertIsNone(refused.insight)
        self.assertEqual(client.generate_calls, 0)
        done = di.retry(record, store=self.store, client=client, now=clock, game=GAME, status=lambda: GAME)
        self.assertEqual(done.insight.source, "llm")

    def test_display_shows_the_selected_latest_snapshot(self):
        client = FakeClient()
        first = self.live(client, Clock(CUTOFF + timedelta(seconds=2))).record
        later = self.live(client, Clock(CUTOFF + timedelta(minutes=30))).record  # e.g. another session
        self.assertNotEqual(first.sha256, later.sha256)
        shown = di.pregame_display(context_root=self.ctx, store=self.store, game=GAME, mode="live",
                                   identity=di.model_identity(client)[0], now=CUTOFF + timedelta(minutes=31))
        expected = gc.select_snapshot(gc.saved_snapshots(self.ctx, GAME.game_id, "live")[0],
                                      game_id=GAME.game_id, mode="live")
        self.assertEqual(shown.record, expected)


    def test_unwritable_evidence_store_sends_nothing(self):
        for mode in ("live", "replay"):
            with self.subTest(mode), patch.object(gc, "save_snapshot", side_effect=PermissionError(13, "denied")):
                client = FakeClient()
                outcome = (self.live(client, Clock(CUTOFF + timedelta(seconds=2))) if mode == "live"
                           else self.replay(client))
                self.assertIsNone(outcome.insight)
                self.assertIn("could not be read or written (denied)", outcome.message)
                self.assertEqual(client.generate_calls, 0)


class NoOllamaTest(Fixture):
    def test_unavailable_model_falls_back_without_inference(self):
        cases = [
            (FakeClient(enabled=False), "disabled", 0),
            (FakeClient(models=GenerationFailure(FailureKind.SERVER_UNAVAILABLE, "down")), "server_unavailable", 1),
            (FakeClient(models=[installed(name="llama3:8b")]), "model_missing", 1),
        ]
        for client, reason, tags in cases:
            with self.subTest(reason=reason):
                store = di.InsightStore(self.tmp / reason)
                outcome = di.generate_pregame(MATCHUP, mode="replay", pilot=(PILOT, None), frozen=FROZEN,
                                              decision=(DECISION, None), context_root=self.ctx, store=store,
                                              client=client, now=Clock(GAME.tipoff + timedelta(days=5)))
                self.assertEqual((outcome.insight.source, outcome.insight.reason), ("fallback", reason))
                self.assertEqual((client.generate_calls, client.tags_calls), (0, tags))
                self.assertIn("64.4% chance", outcome.insight.statements[0].text)

    def test_model_identity_is_checked_only_with_saved_evidence_and_briefly(self):
        def never():
            raise AssertionError("no saved evidence: the model must not be checked")
        shown = di.pregame_display(context_root=self.ctx, store=self.store, game=GAME, mode="replay",
                                   identity=never, now=GAME.tipoff)
        self.assertIsNone(shown.record)
        self.replay(FakeClient())
        shown = di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id, mode="replay",
                                 games=[], identity=never)  # no verified final: nothing to look up
        self.assertIsNone(shown.final)
        with patch.dict(os.environ, {"MARKETMIND_LLM_ENABLED": "true", "MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "120"}):
            client = di.client_from_env()
        self.assertEqual(client.config.timeout_seconds, 120)
        brief = di.identity_client(client)
        self.assertEqual((brief.config.timeout_seconds, brief.config.model), (di.IDENTITY_TIMEOUT_SECONDS,
                                                                              client.config.model))

    def test_cached_labels_come_from_codes_and_the_installed_model(self):
        down = FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow"))
        record = self.replay(down).record
        catalog = insights.build_catalog(record)
        key = di._key(catalog, insights.DETERMINISTIC_MODEL)
        path = self.store.root / f"{key}.json"
        entry = json.loads(path.read_text())
        entry["insight"]["reason_text"] = "The model says buy CLE now."
        path.write_text(json.dumps(entry))
        self.assertEqual(self.store.get(key, catalog).reason_text, insights.FALLBACK_REASONS["timeout"])
        entry["insight"]["reason"] = "made_up"
        path.write_text(json.dumps(entry))
        self.assertIsNone(self.store.get(key, catalog))
        # an LLM entry claiming another model is rejected for the installed one
        client = FakeClient()
        identity, _ = di.model_identity(client)
        di.retry(record, store=self.store, client=client, now=Clock(GAME.tipoff))
        key = di._key(catalog, identity)
        path = self.store.root / f"{key}.json"
        self.assertEqual(self.store.get(key, catalog, identity=identity).model, "qwen3.5:9b")
        entry = json.loads(path.read_text())
        entry["insight"]["model"] = "gpt-5"
        path.write_text(json.dumps(entry))
        self.assertIsNone(self.store.get(key, catalog, identity=identity))

    def test_real_client_from_default_environment_is_off(self):
        with patch.dict(os.environ, {}, clear=True):
            client = di.client_from_env()
        identity, failure = di.model_identity(client)
        self.assertEqual((identity, failure.kind), (None, FailureKind.DISABLED))


class RecapTest(Fixture):
    def test_saved_game_recap_after_a_verified_final(self):
        self.replay(FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow")))
        self.assertEqual(di.saved_games(self.ctx, "replay"), [(GAME.game_id, "IND at CLE · 2026-12-01")])
        self.assertEqual(di.saved_games(self.ctx, "live"), [])
        client = FakeClient()
        identity, _ = di.model_identity(client)
        shown = di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id, mode="replay",
                                 games=GAMES, identity=identity)
        self.assertIsNotNone(shown.final)
        self.assertIsNone(shown.insight)  # not generated yet
        self.assertTrue(list((self.ctx / GAME.game_id / "replay").glob("*.final.json")))  # verified final saved
        made = di.generate_recap(shown, store=self.store, client=client)
        self.assertEqual((made.insight.source, made.insight.recap_type), ("llm", "postgame"))
        self.assertIn("IND won", made.insight.statements[0].text)
        again = di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id, mode="replay",
                                 games=[], identity=identity)  # final read from disk, recap from cache
        self.assertEqual(again.insight, made.insight)
        self.assertEqual(client.generate_calls, 1)

    def test_saved_final_is_reconciled_with_nba_results(self):
        self.replay(FakeClient())
        client = FakeClient()
        identity, _ = di.model_identity(client)

        def show(games):
            return di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id,
                                    mode="replay", games=games, identity=identity)

        first = show([synthetic_final(99, 101)])
        made = di.generate_recap(first, store=self.store, client=client)
        # the same result observed again keeps the saved final and its cached recap
        same = show([corrected_final(99, 101, hours=6)])
        self.assertEqual((same.final.sha256, same.insight), (first.final.sha256, made.insight))
        # a corrected score is a new final and a new recap (same snapshot, different final hash)
        corrected = show([corrected_final(99, 104)])
        self.assertNotEqual(corrected.final.sha256, first.final.sha256)
        self.assertIsNone(corrected.insight)
        self.assertEqual(show([]).final.sha256, corrected.final.sha256)  # feed outage: saved final
        # a different score observed at the same time as the saved final does not replace it
        self.assertEqual(show([corrected_final(120, 101)]).final.sha256, corrected.final.sha256)
        # an older read of the superseded score (a stale cache) never undoes the correction
        self.assertEqual(show([synthetic_final(99, 101)]).final.sha256, corrected.final.sha256)
        final_file = next((self.ctx / GAME.game_id / "replay").glob("*.final.json"))
        self.assertEqual(gc.load_final(final_file).sha256, corrected.final.sha256)
        # a newer read confirming the saved score advances the latest observation, so a delayed
        # read of another score observed between the two never replaces it
        self.assertEqual(show([corrected_final(99, 104, hours=9)]).final.sha256, corrected.final.sha256)
        self.assertEqual(show([corrected_final(99, 103, hours=8)]).final.sha256, corrected.final.sha256)
        self.assertEqual(gc.load_final(final_file).sha256, corrected.final.sha256)
        later = show([corrected_final(99, 103, hours=10)])  # a genuinely later correction still applies
        self.assertEqual(later.final.envelope["final"]["away_score"], 103)
        corrected = later
        # conflicting finals withhold the recap even though one is saved
        conflict = show([corrected_final(99, 104), corrected_final(120, 101)])
        self.assertEqual((conflict.final, conflict.final_reason), (None, "final_ambiguous"))
        self.assertEqual(client.generate_calls, 1)

    def test_failed_marker_write_leaves_no_temporary_file(self):
        self.replay(FakeClient())
        real_replace = os.replace

        def replace_file(source, target):  # only the marker's write fails
            if str(target).endswith(".final-seen.json"):
                raise OSError("disk full")
            return real_replace(source, target)

        with patch.object(di.os, "replace", replace_file):
            di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id, mode="replay",
                             games=[synthetic_final(99, 101)], identity=None)
        directory = self.ctx / GAME.game_id / "replay"
        self.assertEqual(len(list(directory.glob("*.final.json"))), 1)  # the final itself was saved
        self.assertEqual(list(directory.glob(".tmp-*")), [])
        self.assertEqual(list(directory.glob("*.final-seen.json")), [])

    def test_overlapping_renders_keep_the_newest_final(self):
        self.replay(FakeClient())
        show = lambda games: di.recap_display(context_root=self.ctx, store=self.store,  # noqa: E731
                                              game_id=GAME.game_id, mode="replay", games=games, identity=None)
        show([synthetic_final(99, 101)])  # saved: 99-101 at tipoff + 4 h
        newer, older = corrected_final(99, 104, hours=7), corrected_final(99, 103, hours=6)
        load, save = gc.load_final, gc.save_final
        both_loaded = threading.Event()
        loads = []

        def slow_load(path):  # the first reader waits for a second (unless the second is locked out)
            record = load(path)
            loads.append(record)
            if len(loads) == 1:
                both_loaded.wait(0.5)
            else:
                both_loaded.set()
            return record

        def slow_save(root, final):  # the older correction's write finishes last
            if final.envelope["final"]["away_score"] == 103:
                time.sleep(0.2)
            return save(root, final)

        shown = {}
        with patch.object(gc, "load_final", slow_load), patch.object(gc, "save_final", slow_save):
            first = threading.Thread(target=show, args=([older],))
            first.start()
            time.sleep(0.05)
            second = threading.Thread(target=lambda: shown.update(newer=show([newer])))
            second.start()
            first.join()
            second.join()
        final_file = next((self.ctx / GAME.game_id / "replay").glob("*.final.json"))
        self.assertEqual(gc.load_final(final_file).envelope["final"]["away_score"], 104)
        self.assertEqual(shown["newer"].final.envelope["final"]["away_score"], 104)  # what that session shows
        self.assertEqual(show([]).final.envelope["final"]["away_score"], 104)

    def test_generate_recap_reconciles_results_at_the_click(self):
        self.replay(FakeClient())
        shown = di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id, mode="replay",
                                 games=[synthetic_final(99, 101)], identity=None)
        client = FakeClient()

        def click(games):
            return di.generate_recap_now(context_root=self.ctx, store=self.store, game_id=GAME.game_id,
                                         mode="replay", games=games, client=client)

        # results contradicted after the button was drawn: nothing is sent
        conflicted = click([corrected_final(99, 104), corrected_final(120, 101)])
        self.assertEqual((conflicted.insight, conflicted.final_reason), (None, "final_ambiguous"))
        self.assertEqual(client.generate_calls, 0)
        # results corrected after the button was drawn: the recap uses the corrected final
        corrected = click([corrected_final(99, 104)])
        self.assertNotEqual(corrected.final.sha256, shown.final.sha256)
        self.assertEqual(corrected.insight.final_sha256, corrected.final.sha256)
        self.assertIn("104", corrected.insight.statements[0].text)
        self.assertEqual(client.generate_calls, 1)

    def test_no_final_means_no_recap_and_no_request(self):
        self.replay(FakeClient())
        shown = di.recap_display(context_root=self.ctx, store=self.store, game_id=GAME.game_id, mode="replay",
                                 games=[], identity=None)
        self.assertIsNone(shown.final)
        self.assertEqual(shown.final_reason, "final_not_available")
        self.assertIn("No verified NBA final", shown.message)
        client = FakeClient()
        self.assertEqual(di.generate_recap(shown, store=self.store, client=client), shown)
        self.assertEqual(client.generate_calls, 0)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- the Streamlit page

import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from marketmind_dashboard import live  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app.py"


def offline_schedule(**_):
    raise DataError("no network in tests")


class DashboardTest(Fixture):
    def setUp(self):
        super().setUp()
        st.cache_resource.clear()
        st.cache_data.clear()
        for patcher in (patch.object(gc, "DEFAULT_CONTEXT_DIR", self.ctx),
                        patch.object(di, "DEFAULT_INSIGHT_DIR", self.store.root)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self, client):
        with patch.object(di, "client_from_env", lambda: client):
            return AppTest.from_file(str(APP), default_timeout=20).run()

    def rerun(self, app, client):
        with patch.object(di, "client_from_env", lambda: client):
            return app.run()

    def click(self, app, client, label):
        with patch.object(di, "client_from_env", lambda: client):
            return next(b for b in app.button if b.label == label).click().run()

    def markdown(self, app):
        return "\n".join(m.value for m in app.markdown)

    def captions(self, app):
        return "\n".join(c.value for c in app.caption)

    def test_generate_once_then_refreshes_show_the_cached_insight(self):
        client = FakeClient()
        app = self.open(client)
        self.assertFalse(app.exception)
        self.assertIn("Not generated yet.", self.captions(app))
        for _ in range(2):
            app = self.rerun(app, client)
        self.assertEqual(client.generate_calls, 0)  # rendering never runs the model
        app = self.click(app, client, "Generate insight")
        self.assertEqual(client.generate_calls, 1)
        text = self.markdown(app)
        self.assertIn("64\\.4% chance", text)
        badges = text  # st.badge renders as :color-badge[label] Markdown
        self.assertIn("Facts chosen by local model", badges)
        self.assertIn("Replay", badges)
        self.assertIn("Includes experimental model", badges)
        for _ in range(3):  # automatic refreshes and reruns
            app = self.rerun(app, client)
            self.assertIn("64\\.4% chance", self.markdown(app))
        self.assertEqual(client.generate_calls, 1)
        fresh = self.open(NoInference())  # a new session reads the same cache
        self.assertIn("64\\.4% chance", self.markdown(fresh))

    def test_without_ollama_the_dashboard_and_plain_summary_work(self):
        client = FakeClient(enabled=False)
        app = self.open(client)
        headers = [h.value for h in app.header]
        for panel in ("Elo Win Forecast", "Kalshi prices", "Game insight", "Final recap"):
            self.assertIn(panel, headers)
        self.assertIn("55¢", [m.value for m in app.metric])  # market panel unchanged
        app = self.click(app, client, "Generate insight")
        self.assertEqual(client.generate_calls, 0)
        self.assertIn("turned off", self.captions(app))
        self.assertIn("Retry with local model", [b.label for b in app.button])
        self.assertIn("64\\.4% chance", self.markdown(app))
        app = self.click(app, FakeClient(), "Retry with local model")
        self.assertNotIn("Retry with local model", [b.label for b in app.button])

    def test_recap_for_a_saved_game_after_its_final(self):
        client = FakeClient()
        app = self.open(client)
        self.assertIn("Generate a pregame insight to save a game", self.captions(app))
        app = self.click(app, client, "Generate insight")
        self.assertIn("IND at CLE · 2026-12-01", app.selectbox[-1].options)
        app = self.click(app, client, "Generate recap")
        self.assertIn("IND won", self.markdown(app))
        self.assertEqual(client.generate_calls, 2)
        app = self.rerun(app, client)
        self.assertEqual(client.generate_calls, 2)

    def test_live_generate_is_disabled_after_tipoff_and_refresh_runs_no_model(self):
        from tests.test_nba_003_dashboard import TIPOFF, forecast_slate
        client = FakeClient()
        with patch.object(live, "load_live_slate", lambda **_: forecast_slate()), \
                patch.object(nba, "fetch_schedule", offline_schedule), \
                patch.object(live, "utc_now", lambda: TIPOFF + timedelta(seconds=5)), \
                patch.object(di, "client_from_env", lambda: client):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            button = next(b for b in app.button if b.label == "Generate insight")
            self.assertTrue(button.disabled)
            self.assertIn("No saved pregame insight for this game.", self.captions(app))
            app.run()
        self.assertEqual(client.generate_calls, 0)

    def test_live_insight_turns_historical_on_the_next_render_after_tipoff(self):
        from tests.test_nba_003_dashboard import forecast_slate
        matchup, _ = live_inputs()
        slate = replace(forecast_slate(), matchups=(matchup,))
        clock = Clock(CUTOFF + timedelta(seconds=2))
        client = FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow"))
        board = SimpleNamespace(games=(GAME,))
        with patch.object(live, "load_live_slate", lambda **_: slate), \
                patch.object(live, "utc_now", clock), \
                patch.object(nba, "fetch_scoreboard", lambda **_: board), \
                patch.object(nba, "fetch_schedule", offline_schedule), \
                patch.object(di, "client_from_env", lambda: client):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            next(b for b in app.button if b.label == "Generate insight").click().run()
            self.assertFalse(app.exception)
            self.assertIn("Retry with local model", [b.label for b in app.button])
            self.assertNotIn("historical, not current", self.markdown(app))
            clock.now = GAME.tipoff + timedelta(seconds=1)  # the cached slate still says scheduled
            app.run()
            self.assertIn("historical, not current", self.markdown(app))
            self.assertNotIn("Retry with local model", [b.label for b in app.button])
            self.assertTrue(next(b for b in app.button if b.label == "Generate insight").disabled)
        self.assertEqual(client.generate_calls, 1)

    def test_live_recaps_render_without_todays_slate(self):
        from tests.test_nba_003_dashboard import forecast_slate
        self.live(FakeClient(), Clock(CUTOFF + timedelta(seconds=2)))  # a saved live game (Dec 1)
        history = nba.load_saved_schedule(RESULTS)

        def unavailable(**_):
            raise DataError("scoreboard down")

        for label, loader in (("slate error", unavailable),
                              ("no games today", lambda **_: replace(forecast_slate(), matchups=()))):
            with self.subTest(label):
                st.cache_resource.clear()
                client = FakeClient()
                with patch.object(live, "load_live_slate", loader), \
                        patch.object(nba, "fetch_schedule", lambda **_: history), \
                        patch.object(di, "client_from_env", lambda: client):
                    app = AppTest.from_file(str(APP), default_timeout=20).run()
                    app.sidebar.radio[0].set_value("Live today").run()
                    self.assertFalse(app.exception)
                    self.assertIn("Final recap", [h.value for h in app.header])
                    self.assertIn("IND at CLE · 2026-12-01", app.selectbox[-1].options)
                    next(b for b in app.button if b.label == "Generate recap").click().run()
                    self.assertIn("IND won", self.markdown(app))
                self.assertEqual(client.generate_calls, 1)
                for path in self.store.root.glob("*.json"):
                    path.unlink()  # the next case generates again

    def test_tipoff_passing_during_the_model_check_is_caught_before_display(self):
        from tests.test_nba_003_dashboard import forecast_slate
        matchup, _ = live_inputs()
        slate = replace(forecast_slate(), matchups=(matchup,))
        clock = Clock(CUTOFF + timedelta(seconds=2))
        client = FakeClient(failure=GenerationFailure(FailureKind.TIMEOUT, "slow"))
        tags = client.installed_models
        armed = []

        def slow_tags():  # the display's model check spans tipoff
            if armed:
                clock.now = GAME.tipoff + timedelta(seconds=1)
            return tags()

        client.installed_models = slow_tags
        board = SimpleNamespace(games=(GAME,))
        with patch.object(live, "load_live_slate", lambda **_: slate), \
                patch.object(live, "utc_now", clock), \
                patch.object(nba, "fetch_scoreboard", lambda **_: board), \
                patch.object(nba, "fetch_schedule", offline_schedule), \
                patch.object(di, "client_from_env", lambda: client):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            next(b for b in app.button if b.label == "Generate insight").click().run()
            self.assertNotIn("historical, not current", self.markdown(app))
            st.cache_data.clear()  # so this render checks the model again
            armed.append(True)
            calls = client.tags_calls
            app.run()  # this render starts before tipoff; the check ends after it
            self.assertEqual(client.tags_calls, calls + 1)
            self.assertIn("historical, not current", self.markdown(app))
            self.assertNotIn("Retry with local model", [b.label for b in app.button])
        self.assertEqual(client.generate_calls, 1)

    def test_unwritable_evidence_keeps_the_page_working(self):
        client = FakeClient()
        with patch.object(gc, "save_snapshot", side_effect=PermissionError(13, "denied")):
            app = self.open(client)
            app = self.click(app, client, "Generate insight")
        self.assertFalse(app.exception)
        self.assertIn("could not be read or written", "\n".join(i.value for i in app.info))
        headers = [h.value for h in app.header]
        for panel in ("Elo Win Forecast", "Kalshi prices", "Compare forecasts with Kalshi", "Game insight"):
            self.assertIn(panel, headers)
        self.assertEqual(client.generate_calls, 0)

    def test_live_recap_click_reads_fresh_results_despite_the_display_cache(self):
        self.live(FakeClient(), Clock(CUTOFF + timedelta(seconds=2)))  # a saved live game (Dec 1)
        history = nba.load_saved_schedule(RESULTS)
        upstream = {"game": synthetic_final(99, 101)}

        def schedule(**_):
            return replace(history, games=(upstream["game"],))

        client = FakeClient()
        from tests.test_nba_003_dashboard import forecast_slate
        with patch.object(live, "load_live_slate", lambda **_: replace(forecast_slate(), matchups=())), \
                patch.object(nba, "fetch_schedule", schedule), \
                patch.object(di, "client_from_env", lambda: client):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.assertIn("Generate recap", [b.label for b in app.button])  # verified 99-101 (cached display)
            upstream["game"] = corrected_final(99, 104)  # NBA corrects the score; display cache still warm
            next(b for b in app.button if b.label == "Generate recap").click().run()
            self.assertFalse(app.exception)
            corrected = "\\(IND\\) 104, Cleveland Cavaliers \\(CLE\\) 99"
            self.assertIn(corrected, self.markdown(app))
            app.run()  # automatic refresh: the display cache still holds the older 99-101 read
            self.assertIn(corrected, self.markdown(app))
        final_file = next((self.ctx / GAME.game_id / "live").glob("*.final.json"))
        self.assertEqual(gc.load_final(final_file).envelope["final"]["away_score"], 104)
        self.assertEqual(client.generate_calls, 1)
