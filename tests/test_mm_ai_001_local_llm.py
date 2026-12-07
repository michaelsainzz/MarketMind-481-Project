"""MM-AI-001: bounded, loopback-only local Ollama client with typed failures.

Most cases use a fake transport, so no Ollama server is needed. The
``RealTransportTest`` cases start a throwaway HTTP server on 127.0.0.1 to prove
the standard-library transport refuses redirects, ignores proxies and enforces
its time and size limits.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch

from marketmind_dashboard import local_llm
from marketmind_dashboard.local_llm import (
    FailureKind,
    GenerationFailure,
    GenerationResult,
    HttpRequest,
    HttpResponse,
    LocalLLMConfig,
    LocalLLMConfigError,
    OllamaClient,
    ResponseTooLarge,
    TransportTimeout,
    TransportUnavailable,
)


SCHEMA = {
    "type": "object",
    "properties": {"favored_team": {"type": "string"}},
    "required": ["favored_team"],
    "additionalProperties": False,
}


def chat_body(content: str = '{"favored_team": "Team A"}', **overrides) -> bytes:
    payload = {
        "model": "qwen3.5:9b",
        "created_at": "2026-12-07T00:00:00Z",
        "message": {"role": "assistant", "content": content},
        "done": True,
        "done_reason": "stop",
        "total_duration": 2_500_000_000,
        "load_duration": 1_000_000_000,
        "prompt_eval_count": 42,
        "eval_count": 9,
        "eval_duration": 450_000_000,
    }
    payload.update(overrides)
    return json.dumps(payload).encode()


def missing_model_body(name: str) -> bytes:
    # Shape observed from Ollama 0.40.21: HTTP 404 {"error":"model 'nope:1b' not found"}
    return json.dumps({"error": f"model '{name}' not found"}).encode()


class FakeTransport:
    """Returns queued responses (or raises queued exceptions) and records requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[HttpRequest] = []

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def ok(body: bytes = None, status: int = 200, headers=None) -> HttpResponse:
    return HttpResponse(status=status, body=chat_body() if body is None else body, headers=headers or {})


def enabled(**changes) -> LocalLLMConfig:
    return LocalLLMConfig(enabled=True, **changes)


class ConfigTest(unittest.TestCase):
    def test_defaults_are_disabled_loopback_qwen(self):
        config = LocalLLMConfig()
        self.assertFalse(config.enabled)
        self.assertEqual(config.endpoint, "http://127.0.0.1:11434")
        self.assertEqual(config.model, "qwen3.5:9b")
        self.assertIsNone(config.fallback_model)

    def test_from_env_reads_every_setting(self):
        config = LocalLLMConfig.from_env({
            "MARKETMIND_LLM_ENABLED": "true",
            "MARKETMIND_OLLAMA_ENDPOINT": "http://localhost:11500",
            "MARKETMIND_OLLAMA_MODEL": "qwen3.5:9b-q4_K_M",
            "MARKETMIND_OLLAMA_FALLBACK_MODEL": "qwen3.5:4b",
            "MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "45.5",
            "MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS": "256",
            "MARKETMIND_OLLAMA_CONTEXT_TOKENS": "8192",
        })
        self.assertTrue(config.enabled)
        self.assertEqual(config.endpoint, "http://localhost:11500")
        self.assertEqual(config.model, "qwen3.5:9b-q4_K_M")
        self.assertEqual(config.fallback_model, "qwen3.5:4b")
        self.assertEqual(config.timeout_seconds, 45.5)
        self.assertEqual(config.max_output_tokens, 256)
        self.assertEqual(config.context_tokens, 8192)

    def test_from_env_empty_means_defaults(self):
        self.assertEqual(LocalLLMConfig.from_env({}), LocalLLMConfig())
        blank = LocalLLMConfig.from_env({name: "  " for name in (
            "MARKETMIND_LLM_ENABLED", "MARKETMIND_OLLAMA_ENDPOINT", "MARKETMIND_OLLAMA_MODEL",
            "MARKETMIND_OLLAMA_FALLBACK_MODEL", "MARKETMIND_OLLAMA_TIMEOUT_SECONDS",
            "MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS", "MARKETMIND_OLLAMA_CONTEXT_TOKENS")})
        self.assertEqual(blank, LocalLLMConfig())
        self.assertIsNone(blank.fallback_model)

    def test_enabled_flag_parsing(self):
        for raw, expected in [("1", True), ("YES", True), ("on", True), ("0", False),
                              ("false", False), ("no", False), ("", False)]:
            with self.subTest(raw=raw):
                self.assertIs(LocalLLMConfig.from_env({"MARKETMIND_LLM_ENABLED": raw}).enabled, expected)
        with self.assertRaises(LocalLLMConfigError):
            LocalLLMConfig.from_env({"MARKETMIND_LLM_ENABLED": "maybe"})

    def test_rejects_bad_limits(self):
        bad = [
            {"MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "abc"},
            {"MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "0"},
            {"MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "nan"},
            {"MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "inf"},
            {"MARKETMIND_OLLAMA_TIMEOUT_SECONDS": "301"},
            {"MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS": "0"},
            {"MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS": "1.5"},
            {"MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS": "100000"},
            {"MARKETMIND_OLLAMA_CONTEXT_TOKENS": "64"},
            {"MARKETMIND_OLLAMA_MODEL": "bad tag with spaces"},
            {"MARKETMIND_OLLAMA_MODEL": "-leading-dash"},
            {"MARKETMIND_OLLAMA_FALLBACK_MODEL": "x;rm -rf"},
        ]
        for env in bad:
            with self.subTest(env=env), self.assertRaises(LocalLLMConfigError):
                LocalLLMConfig.from_env(env)

    def test_accepts_only_loopback_http_endpoints(self):
        for endpoint, host, port in [
            ("http://127.0.0.1:11434", "127.0.0.1", 11434),
            ("http://127.0.0.1", "127.0.0.1", 11434),
            ("http://127.0.0.1:11434/", "127.0.0.1", 11434),
            ("http://localhost:8080", "127.0.0.1", 8080),
            ("http://LOCALHOST:8080", "127.0.0.1", 8080),
            ("http://[::1]:11434", "::1", 11434),
        ]:
            with self.subTest(endpoint=endpoint):
                self.assertEqual(LocalLLMConfig(endpoint=endpoint).address, (host, port))

    def test_rejects_non_loopback_or_unsafe_endpoints(self):
        for endpoint in [
            "http://192.168.1.20:11434",
            "http://0.0.0.0:11434",
            "http://10.0.0.1",
            "http://example.com:11434",
            "http://127.0.0.1.example.com:11434",
            "http://localhost.example.com",
            "http://127.0.0.2:11434",
            "https://127.0.0.1:11434",
            "ftp://127.0.0.1",
            "http://user:pw@127.0.0.1:11434",
            "http://127.0.0.1:11434/api",
            "http://127.0.0.1:11434?x=1",
            "http://127.0.0.1:11434#frag",
            "http://127.0.0.1:0",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:port",
            "127.0.0.1:11434",
            "",
            "http://[::1",
            "http://[::1]suffix:11434",
            "http://localhost:",
            "http://127.0.0.1\uff1a11434",
            "http://127.0.0.1:11434:1",
            "http://[0:0:0:0:0:0:0:1]:11434",
            "http://127.1:11434",
            "http://localhost.:11434",
            "http://%6cocalhost:11434",
            "http://localho\u017ft:11434",
            "http://local\nhost:11434",
            "http://127.0.0.1:11434\n",
            "\thttp://127.0.0.1:11434",
            "http://127.0.0.1:11434 ",
            "http://127.0.0.1:1\r1434",
        ]:
            with self.subTest(endpoint=endpoint), self.assertRaises(LocalLLMConfigError):
                LocalLLMConfig(endpoint=endpoint)


class StartupIndependenceTest(unittest.TestCase):
    def test_constructing_a_client_makes_no_requests(self):
        transport = FakeTransport()
        OllamaClient(enabled(), transport=transport)
        OllamaClient.from_env({"MARKETMIND_LLM_ENABLED": "1"}, transport=transport)
        self.assertEqual(transport.requests, [])

    def test_disabled_client_never_touches_the_transport(self):
        transport = FakeTransport()
        client = OllamaClient(LocalLLMConfig(), transport=transport)
        for outcome in (client.generate("hi", SCHEMA), client.version(), client.installed_models(),
                        client.model_details("qwen3.5:9b")):
            self.assertIsInstance(outcome, GenerationFailure)
            self.assertEqual(outcome.kind, FailureKind.DISABLED)
            self.assertFalse(outcome.ok)
        self.assertEqual(transport.requests, [])

    def test_invalid_environment_becomes_a_typed_failure_not_an_exception(self):
        transport = FakeTransport()
        client = OllamaClient.from_env({"MARKETMIND_LLM_ENABLED": "1",
                                        "MARKETMIND_OLLAMA_ENDPOINT": "http://10.1.2.3:11434"},
                                       transport=transport)
        outcome = client.generate("hi", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.INVALID_CONFIG)
        self.assertIn("loopback", outcome.message)
        self.assertEqual(client.version().kind, FailureKind.INVALID_CONFIG)
        self.assertEqual(transport.requests, [])

    def test_malformed_endpoint_in_environment_is_a_typed_failure(self):
        for endpoint in ("http://[::1", "http://127.0.0.1\uff1a11434"):
            with self.subTest(endpoint=endpoint):
                client = OllamaClient.from_env({"MARKETMIND_LLM_ENABLED": "1",
                                                "MARKETMIND_OLLAMA_ENDPOINT": endpoint})
                self.assertEqual(client.generate("hi", SCHEMA).kind, FailureKind.INVALID_CONFIG)

    def test_importing_the_module_opens_no_connection(self):
        import importlib

        with patch.object(socket, "create_connection", side_effect=AssertionError("network at import")):
            importlib.reload(local_llm)


class GenerateRequestTest(unittest.TestCase):
    def test_success_returns_parsed_json_and_metadata(self):
        transport = FakeTransport(ok())
        outcome = OllamaClient(enabled(), transport=transport).generate("Who is favored?", SCHEMA)
        self.assertIsInstance(outcome, GenerationResult)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.data, {"favored_team": "Team A"})
        self.assertEqual(outcome.requested_model, "qwen3.5:9b")
        self.assertEqual(outcome.model, "qwen3.5:9b")
        self.assertFalse(outcome.used_fallback)
        self.assertEqual(outcome.prompt_tokens, 42)
        self.assertEqual(outcome.output_tokens, 9)
        self.assertAlmostEqual(outcome.server_total_seconds, 2.5)
        self.assertAlmostEqual(outcome.load_seconds, 1.0)
        self.assertAlmostEqual(outcome.eval_seconds, 0.45)
        self.assertAlmostEqual(outcome.output_tokens_per_second, 20.0)
        self.assertGreaterEqual(outcome.latency_seconds, 0.0)

    def test_sends_one_bounded_nonstreaming_chat_request_to_loopback(self):
        transport = FakeTransport(ok())
        config = enabled(endpoint="http://localhost:11500", timeout_seconds=12,
                         max_output_tokens=300, context_tokens=2048)
        OllamaClient(config, transport=transport).generate("Prompt text", SCHEMA, system="Rules")
        [request] = transport.requests
        self.assertEqual((request.method, request.host, request.port, request.path),
                         ("POST", "127.0.0.1", 11500, "/api/chat"))
        self.assertEqual(request.timeout, 12)
        body = json.loads(request.body)
        self.assertEqual(body["model"], "qwen3.5:9b")
        self.assertEqual(body["messages"], [{"role": "system", "content": "Rules"},
                                            {"role": "user", "content": "Prompt text"}])
        self.assertEqual(body["format"], SCHEMA)
        self.assertIs(body["stream"], False)
        self.assertIs(body["think"], False)
        self.assertEqual(body["options"]["num_predict"], 300)
        self.assertEqual(body["options"]["num_ctx"], 2048)
        self.assertEqual(body["options"]["temperature"], 0)
        self.assertIn("seed", body["options"])

    def test_system_message_is_optional(self):
        transport = FakeTransport(ok())
        OllamaClient(enabled(), transport=transport).generate("Prompt", SCHEMA)
        body = json.loads(transport.requests[0].body)
        self.assertEqual(body["messages"], [{"role": "user", "content": "Prompt"}])

    def test_thinking_text_is_not_returned_as_data(self):
        body = chat_body()
        payload = json.loads(body)
        payload["message"]["thinking"] = "secret reasoning"
        transport = FakeTransport(ok(json.dumps(payload).encode()))
        outcome = OllamaClient(enabled(), transport=transport).generate("p", SCHEMA)
        self.assertEqual(outcome.data, {"favored_team": "Team A"})

    def test_rejects_invalid_requests_before_sending(self):
        transport = FakeTransport()
        client = OllamaClient(enabled(), transport=transport)
        cases = [
            ("", SCHEMA, {}),
            ("   ", SCHEMA, {}),
            (123, SCHEMA, {}),
            ("p" * (local_llm.MAX_PROMPT_CHARS + 1), SCHEMA, {}),
            ("p", "not a schema", {}),
            ("p", {"type": "object", "bad": {1, 2}}, {}),
            ("p", {"type": "string"}, {}),
            ("p", {"type": "object", "pad": "x" * local_llm.MAX_SCHEMA_BYTES}, {}),
            ("p", SCHEMA, {"system": 5}),
            ("p", SCHEMA, {"model": "bad tag"}),
        ]
        for prompt, schema, kwargs in cases:
            with self.subTest(prompt=str(prompt)[:20], schema=str(schema)[:30], kwargs=kwargs):
                outcome = client.generate(prompt, schema, **kwargs)
                self.assertEqual(outcome.kind, FailureKind.INVALID_REQUEST)
        self.assertEqual(transport.requests, [])


class GenerateFailureTest(unittest.TestCase):
    def generate(self, *replies, config=None):
        transport = FakeTransport(*replies)
        outcome = OllamaClient(config or enabled(), transport=transport).generate("p", SCHEMA)
        return outcome, transport

    def test_missing_model(self):
        outcome, transport = self.generate(ok(missing_model_body("qwen3.5:9b"), status=404))
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)
        self.assertEqual(outcome.status, 404)
        self.assertIn("qwen3.5:9b", outcome.message)
        self.assertIn("ollama pull", outcome.message)
        self.assertEqual(len(transport.requests), 1)

    def test_other_404_is_not_called_missing_model(self):
        for body in (b'{"error": "page not found"}', b"<html>404</html>",
                     missing_model_body("other:1b"),
                     json.dumps({"error": "model 'qwen3.5:9b' not found; also the disk is full"}).encode()):
            with self.subTest(body=body):
                outcome, transport = self.generate(ok(body, status=404),
                                                   config=enabled(fallback_model="qwen3.5:4b"))
                self.assertEqual(outcome.kind, FailureKind.HTTP_ERROR)
                self.assertEqual(len(transport.requests), 1)

    def test_older_missing_model_wording_is_recognised(self):
        body = json.dumps({"error": 'model "qwen3.5:9b" not found, try pulling it first'}).encode()
        outcome, _ = self.generate(ok(body, status=404))
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)

    def test_missing_reported_model_is_invalid(self):
        for model in (None, "", 5):
            with self.subTest(model=model):
                payload = json.loads(chat_body())
                if model is None:
                    del payload["model"]
                else:
                    payload["model"] = model
                outcome, _ = self.generate(ok(json.dumps(payload).encode()))
                self.assertEqual(outcome.kind, FailureKind.INVALID_RESPONSE)

    def test_non_finite_and_hostile_json_are_typed_failures(self):
        for content in ('{"a": 1e999}', '{"a": -1e999}', "[" * 100_000 + "]" * 100_000,
                        '{"a": ' + "1" * 5000 + "}"):
            with self.subTest(content=content[:20]):
                outcome, _ = self.generate(ok(chat_body(content)))
                self.assertEqual(outcome.kind, FailureKind.INVALID_JSON)
        outcome, _ = self.generate(ok(b"[" * 100_000))
        self.assertEqual(outcome.kind, FailureKind.INVALID_RESPONSE)

    def test_absurd_timing_metadata_is_dropped_not_fatal(self):
        outcome, _ = self.generate(ok(chat_body(total_duration=10**400, load_duration=-5,
                                                eval_duration=True, eval_count=10**400)))
        self.assertTrue(outcome.ok, outcome)
        self.assertIsNone(outcome.server_total_seconds)
        self.assertIsNone(outcome.load_seconds)
        self.assertIsNone(outcome.eval_seconds)
        self.assertIsNone(outcome.output_tokens)

    def test_server_unavailable(self):
        outcome, _ = self.generate(TransportUnavailable("Connection refused"))
        self.assertEqual(outcome.kind, FailureKind.SERVER_UNAVAILABLE)
        self.assertIn("ollama serve", outcome.message)

    def test_timeout(self):
        outcome, _ = self.generate(TransportTimeout("timed out"))
        self.assertEqual(outcome.kind, FailureKind.TIMEOUT)

    def test_oversized_response(self):
        outcome, _ = self.generate(ResponseTooLarge("too big"))
        self.assertEqual(outcome.kind, FailureKind.RESPONSE_TOO_LARGE)

    def test_redirect_is_never_followed(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                outcome, transport = self.generate(
                    ok(b"", status=status, headers={"Location": "http://evil.example/api/chat"}))
                self.assertEqual(outcome.kind, FailureKind.REDIRECT)
                self.assertEqual(len(transport.requests), 1)
                self.assertNotIn("evil.example", outcome.message)

    def test_server_error_status(self):
        outcome, _ = self.generate(ok(b'{"error": "out of memory"}', status=500))
        self.assertEqual(outcome.kind, FailureKind.HTTP_ERROR)
        self.assertEqual(outcome.status, 500)
        self.assertIn("out of memory", outcome.message)

    def test_error_text_is_bounded(self):
        outcome, _ = self.generate(ok(json.dumps({"error": "x" * 5000}).encode(), status=500))
        self.assertLess(len(outcome.message), 400)

    def test_malformed_outer_json(self):
        for body in (b"not json", b"[1, 2]", b"\xff\xfe", b"",
                     json.dumps({"done": True, "done_reason": "stop"}).encode(),
                     chat_body(message="text"),
                     chat_body(message={"role": "assistant", "content": 5}),
                     chat_body(done=False),
                     chat_body(done_reason="unload")):
            with self.subTest(body=body[:40]):
                outcome, _ = self.generate(ok(body))
                self.assertEqual(outcome.kind, FailureKind.INVALID_RESPONSE)

    def test_malformed_inner_json(self):
        for content in ("", "Team A is favored.", '{"favored_team": ', "[1, 2]", '"just a string"',
                        "<think>hmm</think>{}", '{"a": NaN}'):
            with self.subTest(content=content):
                outcome, _ = self.generate(ok(chat_body(content)))
                self.assertEqual(outcome.kind, FailureKind.INVALID_JSON)

    def test_truncated_output(self):
        outcome, _ = self.generate(ok(chat_body('{"favored_team": "Te', done_reason="length")))
        self.assertEqual(outcome.kind, FailureKind.TRUNCATED)
        # Even if the cut-off text happens to parse, a length stop is not trusted.
        outcome, _ = self.generate(ok(chat_body("{}", done_reason="length")))
        self.assertEqual(outcome.kind, FailureKind.TRUNCATED)

    def test_failures_report_requested_model_and_latency(self):
        outcome, _ = self.generate(TransportTimeout("timed out"))
        self.assertEqual(outcome.requested_model, "qwen3.5:9b")
        self.assertGreaterEqual(outcome.latency_seconds, 0.0)


class FallbackModelTest(unittest.TestCase):
    def test_uses_configured_fallback_once_when_primary_is_missing(self):
        transport = FakeTransport(ok(missing_model_body("qwen3.5:9b"), status=404),
                                  ok(chat_body(model="qwen3.5:4b")))
        config = enabled(fallback_model="qwen3.5:4b")
        outcome = OllamaClient(config, transport=transport).generate("p", SCHEMA)
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.used_fallback)
        self.assertEqual(outcome.requested_model, "qwen3.5:4b")
        self.assertEqual(outcome.model, "qwen3.5:4b")
        self.assertEqual([json.loads(r.body)["model"] for r in transport.requests],
                         ["qwen3.5:9b", "qwen3.5:4b"])

    def test_both_missing_reports_both_tags(self):
        transport = FakeTransport(ok(missing_model_body("qwen3.5:9b"), status=404),
                                  ok(missing_model_body("qwen3.5:4b"), status=404))
        outcome = OllamaClient(enabled(fallback_model="qwen3.5:4b"), transport=transport).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)
        self.assertIn("qwen3.5:9b", outcome.message)
        self.assertIn("qwen3.5:4b", outcome.message)
        self.assertEqual(len(transport.requests), 2)

    def test_no_fallback_after_an_inference_failure(self):
        # A timeout or bad output means inference may have run; never spend a second attempt.
        for reply in (TransportTimeout("t"), ok(chat_body("nope")), TransportUnavailable("down"),
                      ok(b'{"error": "boom"}', status=500)):
            with self.subTest(reply=reply):
                transport = FakeTransport(reply)
                outcome = OllamaClient(enabled(fallback_model="qwen3.5:4b"),
                                       transport=transport).generate("p", SCHEMA)
                self.assertFalse(outcome.ok)
                self.assertEqual(len(transport.requests), 1)

    def test_explicit_model_selection_skips_fallback(self):
        transport = FakeTransport(ok(missing_model_body("qwen3.5:27b"), status=404))
        outcome = OllamaClient(enabled(fallback_model="qwen3.5:4b"),
                               transport=transport).generate("p", SCHEMA, model="qwen3.5:27b")
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)
        self.assertEqual(json.loads(transport.requests[0].body)["model"], "qwen3.5:27b")
        self.assertEqual(len(transport.requests), 1)

    def test_fallback_can_be_turned_off_per_call(self):
        transport = FakeTransport(ok(missing_model_body("qwen3.5:9b"), status=404))
        outcome = OllamaClient(enabled(fallback_model="qwen3.5:4b"),
                               transport=transport).generate("p", SCHEMA, allow_fallback=False)
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)
        self.assertEqual(len(transport.requests), 1)

    def test_fallback_equal_to_primary_is_not_retried(self):
        transport = FakeTransport(ok(missing_model_body("qwen3.5:9b"), status=404))
        outcome = OllamaClient(enabled(fallback_model="qwen3.5:9b"),
                               transport=transport).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)
        self.assertEqual(len(transport.requests), 1)


class IdentityLookupTest(unittest.TestCase):
    TAGS = {
        "models": [{
            "name": "qwen3.5:9b", "model": "qwen3.5:9b", "size": 7_600_000_000,
            "digest": "fdf5fd4cd409" + "0" * 52, "modified_at": "2026-12-07T00:00:00Z",
            "details": {"format": "gguf", "family": "qwen35", "parameter_size": "9.7B",
                        "quantization_level": "Q4_K_M"},
        }, {"name": "broken-entry"}],
    }

    def test_installed_models(self):
        transport = FakeTransport(ok(json.dumps(self.TAGS).encode()))
        models = OllamaClient(enabled(), transport=transport).installed_models()
        [request] = transport.requests
        self.assertEqual((request.method, request.path, request.body), ("GET", "/api/tags", None))
        self.assertEqual(len(models), 1)
        model = models[0]
        self.assertEqual(model.name, "qwen3.5:9b")
        self.assertEqual(model.digest, "fdf5fd4cd409" + "0" * 52)
        self.assertEqual(model.size_bytes, 7_600_000_000)
        self.assertEqual(model.parameter_size, "9.7B")
        self.assertEqual(model.quantization, "Q4_K_M")
        self.assertEqual(model.format, "gguf")

    def test_find_installed_model(self):
        transport = FakeTransport(ok(json.dumps(self.TAGS).encode()), ok(json.dumps(self.TAGS).encode()))
        client = OllamaClient(enabled(), transport=transport)
        self.assertEqual(client.find_installed_model("qwen3.5:9b").name, "qwen3.5:9b")
        outcome = client.find_installed_model("qwen3.5:4b")
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)

    # Shape observed from Ollama 0.40.21 POST /api/show for the MLX qwen3.5:9b build (trimmed).
    SHOW = {
        "details": {"parent_model": "", "format": "safetensors", "family": "qwen3_5", "families": None,
                    "parameter_size": "9.7B", "quantization_level": "nvfp4", "runner": "mlx"},
        "model_info": {"general.architecture": "qwen3_5", "qwen3_5.context_length": 262144},
        "capabilities": ["completion", "vision", "tools", "thinking"],
        "thinking": {"values": [False, True], "default": True},
        "template": "{{ .Prompt }}",
    }

    def test_model_details(self):
        transport = FakeTransport(ok(json.dumps(self.SHOW).encode()))
        details = OllamaClient(enabled(), transport=transport).model_details("qwen3.5:9b")
        [request] = transport.requests
        self.assertEqual((request.method, request.path), ("POST", "/api/show"))
        self.assertEqual(json.loads(request.body), {"model": "qwen3.5:9b"})
        self.assertEqual(details.name, "qwen3.5:9b")
        self.assertEqual(details.family, "qwen3_5")
        self.assertEqual(details.parameter_size, "9.7B")
        self.assertEqual(details.quantization, "nvfp4")
        self.assertEqual(details.format, "safetensors")
        self.assertEqual(details.runner, "mlx")
        self.assertEqual(details.context_length, 262144)
        self.assertEqual(details.capabilities, ("completion", "vision", "tools", "thinking"))
        self.assertTrue(details.can_disable_thinking)

    def test_model_details_tolerates_missing_fields(self):
        transport = FakeTransport(ok(b'{"details": {"quantization_level": ""}}'))
        details = OllamaClient(enabled(), transport=transport).model_details("m:1b")
        self.assertIsNone(details.quantization)
        self.assertIsNone(details.context_length)
        self.assertEqual(details.capabilities, ())
        self.assertIsNone(details.can_disable_thinking)

    def test_model_details_missing_model(self):
        transport = FakeTransport(ok(missing_model_body("m:1b"), status=404))
        outcome = OllamaClient(enabled(), transport=transport).model_details("m:1b")
        self.assertEqual(outcome.kind, FailureKind.MODEL_MISSING)

    def test_model_details_rejects_bad_tag_without_sending(self):
        transport = FakeTransport()
        outcome = OllamaClient(enabled(), transport=transport).model_details("bad tag")
        self.assertEqual(outcome.kind, FailureKind.INVALID_REQUEST)
        self.assertEqual(transport.requests, [])

    def test_untagged_name_finds_the_latest_tag(self):
        tags = {"models": [{"name": "qwen3.5:latest", "digest": "a" * 64}]}
        transport = FakeTransport(ok(json.dumps(tags).encode()), ok(json.dumps(tags).encode()))
        client = OllamaClient(enabled(), transport=transport)
        self.assertEqual(client.find_installed_model("qwen3.5").name, "qwen3.5:latest")
        self.assertEqual(client.find_installed_model("qwen3.5:9b").kind, FailureKind.MODEL_MISSING)

    def test_same_model_tag(self):
        self.assertTrue(local_llm.same_model_tag("qwen3.5", "qwen3.5:latest"))
        self.assertTrue(local_llm.same_model_tag("library/qwen3.5:9b", "library/qwen3.5:9b"))
        self.assertFalse(local_llm.same_model_tag("qwen3.5:4b", "qwen3.5:9b"))
        self.assertFalse(local_llm.same_model_tag(None, "qwen3.5"))

    def test_version(self):
        transport = FakeTransport(ok(b'{"version": "0.40.21"}'))
        self.assertEqual(OllamaClient(enabled(), transport=transport).version(), "0.40.21")
        self.assertEqual(transport.requests[0].path, "/api/version")

    def test_identity_lookups_share_failure_handling(self):
        for reply, kind in [(TransportUnavailable("down"), FailureKind.SERVER_UNAVAILABLE),
                            (ok(b"[]"), FailureKind.INVALID_RESPONSE),
                            (ok(b"", status=302), FailureKind.REDIRECT)]:
            with self.subTest(kind=kind):
                client = OllamaClient(enabled(), transport=FakeTransport(reply, reply))
                self.assertEqual(client.version().kind, kind)
                self.assertEqual(client.installed_models().kind, kind)
                client = OllamaClient(enabled(), transport=FakeTransport(reply))
                self.assertEqual(client.model_details("qwen3.5:9b").kind, kind)


class DeadlineTest(unittest.TestCase):
    """Completion and watchdog expiry are mutually exclusive, whichever happens first."""

    def setUp(self):
        self.now = 100.0
        self.expired_calls = 0

    def deadline(self, seconds=5.0):
        d = local_llm._Deadline(seconds, clock=lambda: self.now)
        d.on_expire = self.count_expiry
        return d

    def count_expiry(self):
        self.expired_calls += 1

    def test_completion_first_makes_a_late_watchdog_a_no_op(self):
        d = self.deadline()
        d.complete()
        d.expire()
        self.assertEqual(self.expired_calls, 0)
        self.assertFalse(d.expired)

    def test_watchdog_first_turns_completion_into_a_timeout(self):
        d = self.deadline()
        d.expire()
        self.assertEqual(self.expired_calls, 1)
        with self.assertRaises(TransportTimeout):
            d.complete()

    def test_remaining_counts_down_and_raises_at_the_deadline(self):
        d = self.deadline(5.0)
        self.now += 2.0
        self.assertAlmostEqual(d.remaining(), 3.0)
        self.now += 3.0
        with self.assertRaises(TransportTimeout):
            d.remaining()

    def test_remaining_raises_once_expired(self):
        d = self.deadline(5.0)
        d.expire()
        with self.assertRaises(TransportTimeout):
            d.remaining()

    def test_completion_after_the_cutoff_is_a_timeout_even_if_the_watchdog_is_late(self):
        d = self.deadline(5.0)
        self.now += 5.0
        with self.assertRaises(TransportTimeout):
            d.complete()

    def test_expiry_runs_its_callback_once(self):
        d = self.deadline()
        d.expire()
        d.expire()
        self.assertEqual(self.expired_calls, 1)


class _Handler(BaseHTTPRequestHandler):
    behaviour = "ok"
    hits: list[str] = []

    def log_message(self, *args):
        pass

    def handle(self):
        # The client closes early on purpose in several cases; keep the server quiet.
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass

    def _reply(self):
        type(self).hits.append(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.behaviour == "redirect":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.behaviour == "slow":
            time.sleep(1.5)
            self._send(chat_body())
        elif self.behaviour == "drip":
            body = chat_body()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for byte in body[:30]:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(0.1)
            except (BrokenPipeError, ConnectionResetError):
                return
        elif self.behaviour == "redirect-stalled":
            self.send_response(302)
            self.send_header("Location", "http://evil.example/")
            self.send_header("Content-Length", str(local_llm.MAX_RESPONSE_BYTES * 4))
            self.end_headers()
            try:
                self.wfile.write(b"x" * 10)
                self.wfile.flush()
                time.sleep(3)
            except (BrokenPipeError, ConnectionResetError):
                return
        elif self.behaviour == "slow-headers":
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                for index in range(40):
                    self.wfile.write(f"X-Pad-{index}: y\r\n".encode())
                    self.wfile.flush()
                    time.sleep(0.1)
            except (BrokenPipeError, ConnectionResetError):
                return
        elif self.behaviour == "short-body":
            body = chat_body()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body) + 500))
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
        elif self.behaviour in ("chunked", "chunked-drip", "chunked-huge"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                if self.behaviour == "chunked":
                    body = chat_body()
                    for start in range(0, len(body), 50):
                        part = body[start:start + 50]
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                elif self.behaviour == "chunked-drip":
                    for _ in range(40):
                        self.wfile.write(b"1\r\n \r\n")
                        self.wfile.flush()
                        time.sleep(0.1)
                else:
                    chunk = b"x" * 65536
                    for _ in range(local_llm.MAX_RESPONSE_BYTES // len(chunk) + 2):
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return
        elif self.behaviour in ("dup-length", "odd-length", "long-length", "te-and-cl"):
            body = missing_model_body("qwen3.5:9b")
            self.send_response(404)
            if self.behaviour == "dup-length":
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Length", str(len(body) + 1))
            elif self.behaviour == "odd-length":
                self.send_header("Content-Length", "\u00b2")
            elif self.behaviour == "long-length":
                self.send_header("Content-Length", "9" * 5000)
            else:
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
        elif self.behaviour == "chunked-no-terminator":
            body = missing_model_body("qwen3.5:9b")
            self.send_response(404)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"%x\r\n%s\r\n0\r\n" % (len(body), body))
            self.close_connection = True
        elif self.behaviour == "chunked-big-trailer":
            body = chat_body()
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"%x\r\n%s\r\n0\r\n" % (len(body), body))
            try:
                for index in range(200):
                    self.wfile.write(b"X-T-%d: %s\r\n" % (index, b"z" * 100))
                self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return
        elif self.behaviour == "huge":
            self._send(b"x" * (local_llm.MAX_RESPONSE_BYTES + 10))
        elif self.behaviour == "huge-chunked":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()  # no Content-Length: read until close
            chunk = b"x" * 65536
            for _ in range(local_llm.MAX_RESPONSE_BYTES // len(chunk) + 2):
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
        else:
            self._send(chat_body())

    def _send(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = _reply
    do_POST = _reply


class RealTransportTest(unittest.TestCase):
    protocol = "HTTP/1.0"

    def setUp(self):
        _Handler.hits = []
        _Handler.protocol_version = self.protocol
        self.addCleanup(setattr, _Handler, "protocol_version", "HTTP/1.0")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def client(self, behaviour: str, timeout: float = 5.0) -> OllamaClient:
        _Handler.behaviour = behaviour
        return OllamaClient(enabled(endpoint=f"http://127.0.0.1:{self.port}", timeout_seconds=timeout))

    def test_success_over_a_real_socket(self):
        outcome = self.client("ok").generate("p", SCHEMA)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.data, {"favored_team": "Team A"})
        self.assertEqual(_Handler.hits, ["/api/chat"])

    def test_redirect_is_not_followed_over_a_real_socket(self):
        outcome = self.client("redirect").generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.REDIRECT)
        self.assertEqual(_Handler.hits, ["/api/chat"])

    def test_environment_proxies_are_ignored(self):
        proxies = {"HTTP_PROXY": "http://10.255.255.1:9", "http_proxy": "http://10.255.255.1:9",
                   "ALL_PROXY": "http://10.255.255.1:9", "NO_PROXY": ""}
        with patch.dict(os.environ, proxies):
            outcome = self.client("ok").generate("p", SCHEMA)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(_Handler.hits, ["/api/chat"])

    def test_slow_server_times_out(self):
        started = time.monotonic()
        outcome = self.client("slow", timeout=0.5).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.TIMEOUT)
        self.assertLess(time.monotonic() - started, 1.4)

    def test_dripping_body_hits_the_overall_deadline(self):
        # Each byte arrives well inside the timeout; the total read does not.
        started = time.monotonic()
        outcome = self.client("drip", timeout=1.0).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.TIMEOUT)
        self.assertLess(time.monotonic() - started, 2.5)

    def test_response_size_is_capped(self):
        for behaviour in ("huge", "huge-chunked"):
            with self.subTest(behaviour=behaviour):
                outcome = self.client(behaviour).generate("p", SCHEMA)
                self.assertEqual(outcome.kind, FailureKind.RESPONSE_TOO_LARGE)

    def test_redirect_is_classified_without_reading_its_body(self):
        started = time.monotonic()
        outcome = self.client("redirect-stalled", timeout=2.0).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.REDIRECT)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_slow_headers_hit_the_overall_deadline(self):
        started = time.monotonic()
        outcome = self.client("slow-headers", timeout=1.0).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.TIMEOUT)
        self.assertLess(time.monotonic() - started, 1.8)

    def test_body_shorter_than_declared_is_not_accepted(self):
        client = OllamaClient(enabled(endpoint=f"http://127.0.0.1:{self.port}", timeout_seconds=5,
                                      fallback_model="qwen3.5:4b"))
        _Handler.behaviour = "short-body"
        result = client.generate("p", SCHEMA)
        self.assertEqual(result.kind, FailureKind.SERVER_UNAVAILABLE)
        self.assertEqual(_Handler.hits, ["/api/chat"])

    def fallback_client(self, behaviour):
        _Handler.behaviour = behaviour
        return OllamaClient(enabled(endpoint=f"http://127.0.0.1:{self.port}", timeout_seconds=5,
                                    fallback_model="qwen3.5:4b"))

    def test_malformed_content_length_is_invalid_and_never_falls_back(self):
        for behaviour in ("dup-length", "odd-length", "long-length"):
            with self.subTest(behaviour=behaviour):
                _Handler.hits = []
                outcome = self.fallback_client(behaviour).generate("p", SCHEMA)
                self.assertEqual(outcome.kind, FailureKind.INVALID_RESPONSE)
                self.assertEqual(_Handler.hits, ["/api/chat"])

    def test_closed_port_is_server_unavailable(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        client = OllamaClient(enabled(endpoint=f"http://127.0.0.1:{port}", timeout_seconds=2))
        self.assertEqual(client.generate("p", SCHEMA).kind, FailureKind.SERVER_UNAVAILABLE)


class RealTransportHttp11Test(RealTransportTest):
    """The same cases on HTTP/1.1 keep-alive, plus chunked transfer encoding."""

    protocol = "HTTP/1.1"

    def test_chunked_success(self):
        outcome = self.client("chunked").generate("p", SCHEMA)
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(outcome.data, {"favored_team": "Team A"})

    def test_chunked_drip_hits_the_overall_deadline(self):
        started = time.monotonic()
        outcome = self.client("chunked-drip", timeout=1.0).generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.TIMEOUT)
        self.assertLess(time.monotonic() - started, 1.8)

    def test_content_length_with_chunked_is_invalid(self):
        outcome = self.fallback_client("te-and-cl").generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.INVALID_RESPONSE)
        self.assertEqual(_Handler.hits, ["/api/chat"])

    def test_chunked_body_without_final_terminator_is_incomplete(self):
        outcome = self.fallback_client("chunked-no-terminator").generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.SERVER_UNAVAILABLE)
        self.assertEqual(_Handler.hits, ["/api/chat"])

    def test_oversized_chunked_trailer_is_invalid(self):
        outcome = self.client("chunked-big-trailer").generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.INVALID_RESPONSE)

    def test_chunked_size_is_capped(self):
        outcome = self.client("chunked-huge").generate("p", SCHEMA)
        self.assertEqual(outcome.kind, FailureKind.RESPONSE_TOO_LARGE)


class SmokeScriptTest(unittest.TestCase):
    """The real smoke run is manual; its deterministic answer check is tested here."""

    def setUp(self):
        from scripts import local_llm_smoke
        self.smoke = local_llm_smoke

    def good(self, **changes):
        answer = {"favored_team": "Team A", "evidence_ids": ["E1", "E2"],
                  "summary": "Both models favor Team A, at 62% and 58%."}
        answer.update(changes)
        return answer

    def test_supported_answer_passes(self):
        self.assertTrue(self.smoke.check_answer(self.good())["passed"])

    def test_wrong_team_fails(self):
        self.assertFalse(self.smoke.check_answer(self.good(favored_team="Team B"))["passed"])

    def test_missing_model_citation_fails(self):
        self.assertFalse(self.smoke.check_answer(self.good(evidence_ids=["E1"]))["passed"])

    def test_unknown_evidence_id_fails(self):
        self.assertFalse(self.smoke.check_answer(self.good(evidence_ids=["E1", "E2", "E9"]))["passed"])

    def test_number_absent_from_evidence_fails(self):
        checks = self.smoke.check_answer(self.good(summary="Team A wins by 12 points."))
        self.assertEqual(checks["unsupported_numbers"], ["12"])
        self.assertFalse(checks["passed"])

    def test_reversed_claim_with_allowed_numbers_fails(self):
        checks = self.smoke.check_answer(self.good(summary="Both models favor Team B, at 62% and 58%."))
        self.assertFalse(checks["passed"])

    def test_negated_claim_fails(self):
        for summary in ("Both models expect Team A to lose.", "Team A is not favored by 62% or 58%.",
                        "Neither model favors Team A.", "Team A isn't the pick."):
            with self.subTest(summary=summary):
                self.assertFalse(self.smoke.check_answer(self.good(summary=summary))["passed"])

    def test_reported_model_must_match_installed_tag(self):
        self.assertTrue(self.smoke.model_matches("qwen3.5:9b", "qwen3.5:9b"))
        self.assertTrue(self.smoke.model_matches("qwen3.5", "qwen3.5:latest"))
        self.assertTrue(self.smoke.model_matches("qwen3.5:latest", "qwen3.5"))
        self.assertFalse(self.smoke.model_matches("qwen3.5:4b", "qwen3.5:9b"))
        self.assertFalse(self.smoke.model_matches(None, "qwen3.5:9b"))

    def test_malformed_evidence_ids_do_not_crash(self):
        for ids in ([{"id": "E1"}, "E2"], "E1", [["E1"]], ["E1", "E1", "E2", "E2"], []):
            with self.subTest(ids=ids):
                self.assertFalse(self.smoke.check_answer(self.good(evidence_ids=ids))["passed"])

    def test_overlong_summary_fails(self):
        self.assertFalse(self.smoke.check_answer(self.good(summary="Team A " * 60))["passed"])

    def test_identity_must_be_verified(self):
        from marketmind_dashboard.local_llm import InstalledModel, ModelDetails
        installed = InstalledModel("qwen3.5:9b", "d" * 64, 1, None, None, "safetensors", None, None)
        details = ModelDetails("qwen3.5:9b", "qwen3_5", "9.7B", "nvfp4", "safetensors", "mlx",
                               262144, ("completion",), (False, True))
        failure = GenerationFailure(FailureKind.SERVER_UNAVAILABLE, "down")
        self.assertTrue(self.smoke.identity_verified("0.40.21", installed, details))
        self.assertFalse(self.smoke.identity_verified(failure, installed, details))
        self.assertFalse(self.smoke.identity_verified("0.40.21", failure, details))
        self.assertFalse(self.smoke.identity_verified("0.40.21", installed, failure))

    def test_extra_keys_fail(self):
        self.assertFalse(self.smoke.check_answer(self.good(confidence="high"))["passed"])

    def test_schema_is_accepted_by_the_client(self):
        transport = FakeTransport(ok(chat_body(json.dumps(self.good()))))
        outcome = OllamaClient(enabled(), transport=transport).generate(
            self.smoke.PROMPT, self.smoke.SCHEMA, system=self.smoke.SYSTEM)
        self.assertTrue(outcome.ok, outcome)


if __name__ == "__main__":
    unittest.main()
