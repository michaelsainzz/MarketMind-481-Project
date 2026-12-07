"""Bounded client for a local Ollama server (MM-AI-001).

This module is the only place MarketMind talks to a language model. It is
deliberately small and strict:

* Disabled by default. Nothing here runs at import, at client construction or
  on dashboard refresh; a caller must enable it and ask for a request.
* Loopback only. The endpoint must be ``http://`` on ``127.0.0.1``, ``[::1]`` or
  ``localhost`` (pinned to ``127.0.0.1`` so a hosts-file entry cannot redirect
  it). Redirects are never followed and environment proxies are never used:
  the transport speaks HTTP directly with :mod:`http.client`.
* One bounded request. Non-streaming ``POST /api/chat`` with a JSON schema in
  ``format``, thinking off, temperature 0, a fixed seed, a token budget, an
  overall deadline and a response size cap.
* Typed outcomes. Every call returns a :class:`GenerationResult` or a
  :class:`GenerationFailure` with a :class:`FailureKind`; it never raises for
  server, network or model problems.
* No downloads. The client never pulls a model. A configured fallback tag is
  tried only when the server says the primary tag is not installed, which costs
  no inference.

The client returns the model's JSON object as parsed data. It does not check
the object against the schema or against any evidence; MM-AI-003 owns that
validation and the deterministic fallback text.

Ollama API reference (checked December 7, 2026 against Ollama 0.40.21):
https://docs.ollama.com/api/chat and https://docs.ollama.com/api/tags. The
``/api/show`` and missing-model (HTTP 404 ``{"error": "model 'x' not found"}``)
shapes were observed from the installed server because those doc pages were
unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit


DEFAULT_ENDPOINT = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3.5:9b"
DEFAULT_PORT = 11434
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_OUTPUT_TOKENS = 512
DEFAULT_CONTEXT_TOKENS = 4096

MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS = 0.1, 300.0
MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS = 1, 4096
MIN_CONTEXT_TOKENS, MAX_CONTEXT_TOKENS = 512, 32768

MAX_PROMPT_CHARS = 32_000  # system + user text together
MAX_SCHEMA_BYTES = 16_384
MAX_RESPONSE_BYTES = 1_048_576
MAX_ERROR_CHARS = 200
MAX_TRAILER_BYTES = 8192
_CONTENT_LENGTH = re.compile(r"[0-9]{1,15}", re.ASCII)

TEMPERATURE = 0
SEED = 481

ENV_ENABLED = "MARKETMIND_LLM_ENABLED"
ENV_ENDPOINT = "MARKETMIND_OLLAMA_ENDPOINT"
ENV_MODEL = "MARKETMIND_OLLAMA_MODEL"
ENV_FALLBACK_MODEL = "MARKETMIND_OLLAMA_FALLBACK_MODEL"
ENV_TIMEOUT = "MARKETMIND_OLLAMA_TIMEOUT_SECONDS"
ENV_MAX_OUTPUT_TOKENS = "MARKETMIND_OLLAMA_MAX_OUTPUT_TOKENS"
ENV_CONTEXT_TOKENS = "MARKETMIND_OLLAMA_CONTEXT_TOKENS"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}
_MODEL_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-/:]{0,199}")
_LOOPBACK_AUTHORITY = re.compile(
    r"(?P<host>localhost|127\.0\.0\.1|\[::1\])(?::(?P<port>[0-9]{1,5}))?",
    re.IGNORECASE | re.ASCII)
_PINNED_HOST = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "[::1]": "::1"}
MAX_DURATION_NS = 10**15  # about 11.6 days; anything larger is not a real timing
MAX_TOKEN_COUNT = 10**9
MAX_MODEL_BYTES = 10**14


class LocalLLMConfigError(ValueError):
    """A local LLM setting is unusable (bad endpoint, limit or model tag)."""


class FailureKind(str, Enum):
    DISABLED = "disabled"
    INVALID_CONFIG = "invalid_config"
    INVALID_REQUEST = "invalid_request"
    SERVER_UNAVAILABLE = "server_unavailable"
    TIMEOUT = "timeout"
    REDIRECT = "redirect"
    MODEL_MISSING = "model_missing"
    HTTP_ERROR = "http_error"
    RESPONSE_TOO_LARGE = "response_too_large"
    INVALID_RESPONSE = "invalid_response"
    INVALID_JSON = "invalid_json"
    TRUNCATED = "truncated"


# --------------------------------------------------------------------------- configuration


def _check_model_tag(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _MODEL_TAG.fullmatch(value):
        raise LocalLLMConfigError(f"{label} must be an Ollama model tag such as {DEFAULT_MODEL!r}")
    return value


def same_model_tag(left: Any, right: Any) -> bool:
    """True when two Ollama names are one tag; an untagged name means ``:latest``."""
    if not isinstance(left, str) or not isinstance(right, str) or not left or not right:
        return False

    def tagged(name: str) -> str:
        return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"

    return tagged(left) == tagged(right)


def parse_loopback_endpoint(endpoint: str) -> tuple[str, int]:
    """Return the ``(host, port)`` to connect to, or raise for anything not loopback HTTP.

    The whole authority must be exactly ``localhost``, ``127.0.0.1`` or ``[::1]``
    with an optional decimal port, so encodings, brackets and look-alike forms
    are rejected rather than normalized.
    """
    if not isinstance(endpoint, str) or not endpoint:
        raise LocalLLMConfigError("Ollama endpoint must be a loopback http:// URL")
    # urlsplit silently drops tabs and newlines, so reject them (and any non-ASCII) first.
    if not endpoint.isascii() or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F
                                     for ch in endpoint):
        raise LocalLLMConfigError("Ollama endpoint must be plain ASCII with no spaces or control characters")
    try:
        parts = urlsplit(endpoint)
    except ValueError as exc:
        raise LocalLLMConfigError("Ollama endpoint is not a valid URL") from exc
    if parts.scheme != "http":
        raise LocalLLMConfigError("Ollama endpoint must use http:// on a loopback address")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise LocalLLMConfigError("Ollama endpoint must be just a scheme, loopback host and port")
    match = _LOOPBACK_AUTHORITY.fullmatch(parts.netloc)
    if not match:
        raise LocalLLMConfigError(
            "Ollama endpoint must be a loopback host (127.0.0.1, [::1] or localhost) "
            "with an optional port and no credentials")
    port = int(match["port"]) if match["port"] else DEFAULT_PORT
    if not 1 <= port <= 65535:
        raise LocalLLMConfigError("Ollama endpoint port must be 1-65535")
    pinned = _PINNED_HOST[match["host"].lower()]
    if not ipaddress.ip_address(pinned).is_loopback:  # pragma: no cover - table is fixed
        raise LocalLLMConfigError("Ollama endpoint must be loopback")
    return pinned, port


@dataclass(frozen=True)
class LocalLLMConfig:
    """Validated settings. Construction raises :class:`LocalLLMConfigError` if unusable."""

    enabled: bool = False
    endpoint: str = DEFAULT_ENDPOINT
    model: str = DEFAULT_MODEL
    fallback_model: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    context_tokens: int = DEFAULT_CONTEXT_TOKENS
    address: tuple[str, int] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise LocalLLMConfigError("enabled must be a boolean")
        object.__setattr__(self, "address", parse_loopback_endpoint(self.endpoint))
        _check_model_tag(self.model, "Ollama model")
        if self.fallback_model is not None:
            _check_model_tag(self.fallback_model, "Ollama fallback model")
        timeout = self.timeout_seconds
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout)
                or not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS):
            raise LocalLLMConfigError(
                f"Ollama timeout must be {MIN_TIMEOUT_SECONDS:g}-{MAX_TIMEOUT_SECONDS:g} seconds")
        for name, low, high in (("max_output_tokens", MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS),
                                ("context_tokens", MIN_CONTEXT_TOKENS, MAX_CONTEXT_TOKENS)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise LocalLLMConfigError(f"Ollama {name} must be an integer {low}-{high}")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "LocalLLMConfig":
        """Read ``MARKETMIND_LLM_ENABLED`` and ``MARKETMIND_OLLAMA_*``; blank means default."""
        env = os.environ if environ is None else environ

        def text(name: str) -> str:
            return (env.get(name) or "").strip()

        flag = text(ENV_ENABLED).lower()
        if flag in _TRUE:
            enabled = True
        elif flag in _FALSE:
            enabled = False
        else:
            raise LocalLLMConfigError(f"{ENV_ENABLED} must be true or false")

        def number(name: str, default, kind):
            raw = text(name)
            if not raw:
                return default
            try:
                return kind(raw)
            except ValueError as exc:
                raise LocalLLMConfigError(f"{name} must be a number") from exc

        return cls(
            enabled=enabled,
            endpoint=text(ENV_ENDPOINT) or DEFAULT_ENDPOINT,
            model=text(ENV_MODEL) or DEFAULT_MODEL,
            fallback_model=text(ENV_FALLBACK_MODEL) or None,
            timeout_seconds=number(ENV_TIMEOUT, DEFAULT_TIMEOUT_SECONDS, float),
            max_output_tokens=number(ENV_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS, int),
            context_tokens=number(ENV_CONTEXT_TOKENS, DEFAULT_CONTEXT_TOKENS, int),
        )


# --------------------------------------------------------------------------- outcomes


@dataclass(frozen=True)
class GenerationResult:
    """A JSON object the model returned. Not yet checked against the schema or evidence."""

    data: dict[str, Any]
    requested_model: str
    model: str
    used_fallback: bool
    latency_seconds: float
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    load_seconds: float | None = None
    server_total_seconds: float | None = None
    eval_seconds: float | None = None

    ok = True

    @property
    def output_tokens_per_second(self) -> float | None:
        """Generation speed from Ollama's own timing (excludes model load and prompt reading)."""
        if self.output_tokens and self.eval_seconds:
            return self.output_tokens / self.eval_seconds
        return None


@dataclass(frozen=True)
class GenerationFailure:
    kind: FailureKind
    message: str
    requested_model: str | None = None
    latency_seconds: float | None = None
    status: int | None = None

    ok = False


@dataclass(frozen=True)
class InstalledModel:
    name: str
    digest: str
    size_bytes: int | None
    parameter_size: str | None
    quantization: str | None
    format: str | None
    family: str | None
    modified_at: str | None


@dataclass(frozen=True)
class ModelDetails:
    """What ``POST /api/show`` reports. MLX builds leave these blank in ``/api/tags``."""

    name: str
    family: str | None
    parameter_size: str | None
    quantization: str | None
    format: str | None
    runner: str | None
    context_length: int | None
    capabilities: tuple[str, ...]
    thinking_values: tuple[Any, ...]

    @property
    def can_disable_thinking(self) -> bool | None:
        """True if the model accepts ``think: false``; None when the server does not say."""
        if not self.thinking_values:
            return None
        return False in self.thinking_values


# --------------------------------------------------------------------------- transport


class TransportTimeout(Exception):
    """The overall deadline passed before the full response arrived."""


class TransportUnavailable(Exception):
    """No server answered (refused, reset, closed early)."""


class ResponseTooLarge(Exception):
    """The response body exceeded the size cap."""


class MalformedResponse(Exception):
    """The HTTP framing was ambiguous or invalid (conflicting lengths, oversized trailers)."""


@dataclass(frozen=True)
class HttpRequest:
    method: str
    host: str
    port: int
    path: str
    body: bytes | None
    timeout: float


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


Transport = Callable[[HttpRequest], HttpResponse]


class _Deadline:
    """One absolute deadline shared by the request and a watchdog.

    Completion and expiry are mutually exclusive: whichever claims the lock first
    wins. After :meth:`complete`, a late watchdog does nothing; after :meth:`expire`,
    or at or past the cutoff even if the watchdog has not run yet, completion
    raises :class:`TransportTimeout`.
    """

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic):
        self._seconds = seconds
        self._clock = clock
        self._end = clock() + seconds
        self._lock = threading.Lock()
        self._state: str | None = None  # "done" or "expired"
        self._timer: threading.Timer | None = None
        self.on_expire: Callable[[], None] | None = None

    @property
    def expired(self) -> bool:
        return self._state == "expired"

    def _timeout(self) -> TransportTimeout:
        return TransportTimeout(f"no complete response within {self._seconds:g} s")

    def remaining(self) -> float:
        left = self._end - self._clock()
        if self._state == "expired" or left <= 0:
            raise self._timeout()
        return left

    def arm(self, on_expire: Callable[[], None]) -> None:
        self.on_expire = on_expire
        self._timer = threading.Timer(self.remaining(), self.expire)
        self._timer.daemon = True
        self._timer.start()

    def expire(self) -> None:
        with self._lock:
            if self._state is not None:
                return
            self._state = "expired"
        if self.on_expire is not None:
            self.on_expire()

    def complete(self) -> None:
        """Mark the response complete; called right after its last required read."""
        with self._lock:
            if self._state == "expired" or self._clock() >= self._end:
                self._state = "expired"
                raise self._timeout()
            self._state = "done"

    def cancel(self) -> None:
        if self._timer is not None:
            self._timer.cancel()


class _StrictResponse(http.client.HTTPResponse):
    """Chunked bodies must end with the blank line after the trailers, which are capped."""

    def _read_and_discard_trailer(self) -> None:  # overrides a CPython internal
        total = 0
        while True:
            line = self.fp.readline(MAX_TRAILER_BYTES + 1)
            total += len(line)
            if total > MAX_TRAILER_BYTES:
                raise MalformedResponse(f"chunked trailer exceeds {MAX_TRAILER_BYTES} bytes")
            if not line:
                raise http.client.IncompleteRead(b"", 0)
            if line in (b"\r\n", b"\n"):
                return


def _declared_length(response: http.client.HTTPResponse) -> int | None:
    """The single valid Content-Length, None for chunked or close-delimited bodies."""
    lengths = response.msg.get_all("Content-Length") or []
    chunked = "chunked" in (response.getheader("Transfer-Encoding") or "").lower()
    if not lengths:
        return None
    if chunked:
        raise MalformedResponse("response has both Content-Length and chunked encoding")
    if len(lengths) != 1 or not _CONTENT_LENGTH.fullmatch(lengths[0].strip()):
        raise MalformedResponse("response has a missing, repeated or malformed Content-Length")
    return int(lengths[0].strip())


def http_transport(request: HttpRequest, *, max_bytes: int = MAX_RESPONSE_BYTES) -> HttpResponse:
    """Send one request with :mod:`http.client`: no redirects, no proxies, one absolute deadline.

    The connect uses the time left. Once connected, a watchdog shuts the socket
    down at the deadline, so slow headers, chunk framing or body bytes cannot
    extend the call. The response is complete at its last required read, and
    completion and expiry exclude each other. A redirect is classified from its
    status line and headers without reading its body. Framing is strict: one
    plain decimal Content-Length or chunked encoding (never both); a body
    shorter than declared, or a chunked body without its final blank line, is
    incomplete. http.client caps header lines at 64 KiB and headers at 100;
    trailers are capped at 8 KiB here.
    """
    deadline = _Deadline(request.timeout)
    connection = http.client.HTTPConnection(request.host, request.port, timeout=request.timeout)
    connection.response_class = _StrictResponse
    headers = {"Accept": "application/json", "User-Agent": "MarketMind/0.1 local-llm"}
    if request.body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.timeout = deadline.remaining()
        connection.connect()
        # getresponse() may hand the socket to the response and clear connection.sock,
        # so keep our own reference for the watchdog and per-read timeouts.
        sock = connection.sock

        def shut() -> None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        deadline.arm(shut)
        connection.request(request.method, request.path, body=request.body, headers=headers)
        sock.settimeout(deadline.remaining())
        response = connection.getresponse()
        response_headers = {k: v for k, v in response.getheaders()}
        if 300 <= response.status < 400:
            deadline.complete()
            return HttpResponse(status=response.status, body=b"", headers=response_headers)
        expected = _declared_length(response)
        if expected is not None and expected > max_bytes:
            raise ResponseTooLarge(f"response declares {expected} bytes")
        chunks: list[bytes] = []
        size = 0
        while expected is None or size < expected:
            sock.settimeout(deadline.remaining())
            chunk = response.read1(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise ResponseTooLarge(f"response exceeds {max_bytes} bytes")
            chunks.append(chunk)
        if expected is not None and size != expected:
            raise TransportUnavailable(f"incomplete response: {size} of {expected} bytes")
        deadline.complete()
        return HttpResponse(status=response.status, body=b"".join(chunks), headers=response_headers)
    except (TransportTimeout, ResponseTooLarge, MalformedResponse):
        raise
    except TransportUnavailable:
        if deadline.expired:
            raise deadline._timeout() from None
        raise
    except (socket.timeout, TimeoutError) as exc:
        raise deadline._timeout() from exc
    except (OSError, http.client.HTTPException) as exc:
        if deadline.expired:
            raise deadline._timeout() from exc
        raise TransportUnavailable(str(exc) or type(exc).__name__) from exc
    finally:
        deadline.cancel()
        connection.close()


# --------------------------------------------------------------------------- client


def _short(text: Any) -> str:
    value = " ".join(str(text).split())
    return value if len(value) <= MAX_ERROR_CHARS else value[: MAX_ERROR_CHARS - 1] + "…"


def _seconds(nanoseconds: Any) -> float | None:
    if (isinstance(nanoseconds, int) and not isinstance(nanoseconds, bool)
            and 0 <= nanoseconds <= MAX_DURATION_NS):
        return nanoseconds / 1e9
    return None


def _count(value: Any, limit: int = MAX_TOKEN_COUNT) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= limit:
        return value
    return None


def _reject_constant(token: str):
    raise ValueError(f"non-standard JSON constant {token}")


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {token[:20]}")
    return value


def _strict_loads(data: bytes | str) -> Any:
    """Standard JSON only: no NaN/Infinity, no overflowing floats, bounded nesting."""
    try:
        return json.loads(data, parse_constant=_reject_constant, parse_float=_finite_float)
    except RecursionError as exc:
        raise ValueError("JSON nesting too deep") from exc


def _is_missing_model_error(error: str, tag: str | None) -> bool:
    """Ollama's exact "not installed" wording for ``tag`` (0.40.21 form, and the older form)."""
    if not tag:
        return False
    return error in (f"model '{tag}' not found",
                     f'model "{tag}" not found, try pulling it first')


class _Failed(Exception):
    def __init__(self, failure: GenerationFailure):
        self.failure = failure


class OllamaClient:
    """Explicit, bounded calls to a local Ollama server. Construction makes no request."""

    def __init__(self, config: LocalLLMConfig, *, transport: Transport | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self._config: LocalLLMConfig | None = config
        self._config_error: str | None = None
        self._transport = transport or http_transport
        self._clock = clock

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, *,
                 transport: Transport | None = None) -> "OllamaClient":
        """Build from the environment. Invalid settings become INVALID_CONFIG failures, not errors."""
        try:
            return cls(LocalLLMConfig.from_env(environ), transport=transport)
        except LocalLLMConfigError as exc:
            client = cls(LocalLLMConfig(), transport=transport)
            client._config = None
            client._config_error = str(exc)
            return client

    @property
    def config(self) -> LocalLLMConfig | None:
        return self._config

    # -- public calls -------------------------------------------------------------------

    def generate(self, prompt: str, response_schema: Mapping[str, Any], *,
                 system: str | None = None, model: str | None = None,
                 allow_fallback: bool = True) -> GenerationResult | GenerationFailure:
        """Ask the local model for one JSON object shaped by ``response_schema``.

        ``model`` selects a tag explicitly and disables the fallback. Otherwise the
        configured model is used, and the configured fallback is tried once only if
        the server reports the primary tag as not installed.
        """
        blocked = self._gate()
        if blocked:
            return blocked
        config = self._config
        assert config is not None
        started = self._clock()
        try:
            body_fields = self._validate_request(prompt, response_schema, system, model)
        except _Failed as failed:
            return failed.failure

        primary = model or config.model
        candidates = [primary]
        if (model is None and allow_fallback and config.fallback_model
                and config.fallback_model != primary):
            candidates.append(config.fallback_model)

        missing: list[str] = []
        for tag in candidates:
            outcome = self._chat(tag, body_fields, started, used_fallback=tag != primary)
            if isinstance(outcome, GenerationFailure) and outcome.kind is FailureKind.MODEL_MISSING:
                missing.append(tag)
                continue
            return outcome
        names = " or ".join(repr(name) for name in missing)
        return GenerationFailure(
            FailureKind.MODEL_MISSING,
            f"Ollama does not have {names} installed. Install it explicitly with "
            f"`ollama pull {missing[0]}`; MarketMind never downloads models.",
            requested_model=missing[-1], latency_seconds=self._clock() - started, status=404)

    def version(self) -> str | GenerationFailure:
        """``GET /api/version`` — the Ollama server version string."""
        blocked = self._gate()
        if blocked:
            return blocked
        try:
            payload = self._request_json("GET", "/api/version", None)
        except _Failed as failed:
            return failed.failure
        value = payload.get("version")
        if not isinstance(value, str) or not value:
            return GenerationFailure(FailureKind.INVALID_RESPONSE, "Ollama /api/version had no version")
        return value

    def installed_models(self) -> tuple[InstalledModel, ...] | GenerationFailure:
        """``GET /api/tags`` — locally installed models with their digests."""
        blocked = self._gate()
        if blocked:
            return blocked
        try:
            payload = self._request_json("GET", "/api/tags", None)
        except _Failed as failed:
            return failed.failure
        entries = payload.get("models")
        if not isinstance(entries, list):
            return GenerationFailure(FailureKind.INVALID_RESPONSE, "Ollama /api/tags had no model list")
        models = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name, digest = entry.get("name"), entry.get("digest")
            if not isinstance(name, str) or not isinstance(digest, str) or not digest:
                continue
            details = entry.get("details") if isinstance(entry.get("details"), dict) else {}

            def detail(key: str) -> str | None:
                value = details.get(key)
                return value if isinstance(value, str) and value else None

            modified = entry.get("modified_at")
            models.append(InstalledModel(
                name=name, digest=digest, size_bytes=_count(entry.get("size"), MAX_MODEL_BYTES),
                parameter_size=detail("parameter_size"), quantization=detail("quantization_level"),
                format=detail("format"), family=detail("family"),
                modified_at=modified if isinstance(modified, str) else None))
        return tuple(models)

    def model_details(self, name: str) -> ModelDetails | GenerationFailure:
        """``POST /api/show`` — family, size, quantization, runner, context and thinking support."""
        blocked = self._gate()
        if blocked:
            return blocked
        try:
            _check_model_tag(name, "model")
        except LocalLLMConfigError as exc:
            return GenerationFailure(FailureKind.INVALID_REQUEST, str(exc))
        try:
            payload = self._request_json("POST", "/api/show", json.dumps({"model": name}).encode(), name)
        except _Failed as failed:
            f = failed.failure
            return GenerationFailure(f.kind, f.message, requested_model=name, status=f.status)
        details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
        info = payload.get("model_info") if isinstance(payload.get("model_info"), dict) else {}
        thinking = payload.get("thinking") if isinstance(payload.get("thinking"), dict) else {}

        def detail(key: str) -> str | None:
            value = details.get(key)
            return value if isinstance(value, str) and value else None

        context = None
        for key, value in info.items():
            if isinstance(key, str) and key.endswith(".context_length"):
                context = _count(value, MAX_TOKEN_COUNT)
                break
        capabilities = payload.get("capabilities")
        values = thinking.get("values")
        return ModelDetails(
            name=name, family=detail("family"), parameter_size=detail("parameter_size"),
            quantization=detail("quantization_level"), format=detail("format"),
            runner=detail("runner"), context_length=context,
            capabilities=tuple(c for c in capabilities if isinstance(c, str))
            if isinstance(capabilities, list) else (),
            thinking_values=tuple(values) if isinstance(values, list) else ())

    def find_installed_model(self, name: str) -> InstalledModel | GenerationFailure:
        models = self.installed_models()
        if isinstance(models, GenerationFailure):
            return models
        for item in models:
            if same_model_tag(item.name, name):
                return item
        return GenerationFailure(FailureKind.MODEL_MISSING,
                                 f"Ollama does not have {name!r} installed", requested_model=name)

    # -- internals ----------------------------------------------------------------------

    def _gate(self) -> GenerationFailure | None:
        if self._config is None:
            return GenerationFailure(FailureKind.INVALID_CONFIG,
                                     f"Local LLM settings are invalid: {self._config_error}")
        if not self._config.enabled:
            return GenerationFailure(FailureKind.DISABLED,
                                     f"Local LLM is disabled; set {ENV_ENABLED}=true to allow requests")
        return None

    def _validate_request(self, prompt: Any, schema: Any, system: Any, model: Any) -> dict[str, Any]:
        def invalid(message: str) -> _Failed:
            return _Failed(GenerationFailure(FailureKind.INVALID_REQUEST, message))

        if not isinstance(prompt, str) or not prompt.strip():
            raise invalid("prompt must be non-empty text")
        if system is not None and (not isinstance(system, str) or not system.strip()):
            raise invalid("system must be non-empty text when given")
        if len(prompt) + len(system or "") > MAX_PROMPT_CHARS:
            raise invalid(f"prompt and system text exceed {MAX_PROMPT_CHARS} characters")
        if model is not None:
            try:
                _check_model_tag(model, "model")
            except LocalLLMConfigError as exc:
                raise invalid(str(exc)) from exc
        if not isinstance(schema, Mapping):
            raise invalid("response_schema must be a JSON schema object")
        try:
            schema_bytes = json.dumps(schema, allow_nan=False, sort_keys=True).encode()
        except (TypeError, ValueError) as exc:
            raise invalid("response_schema must be JSON-serializable") from exc
        if len(schema_bytes) > MAX_SCHEMA_BYTES:
            raise invalid(f"response_schema exceeds {MAX_SCHEMA_BYTES} bytes")
        if schema.get("type") != "object":
            raise invalid('response_schema must describe a JSON object ("type": "object")')

        messages = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return {"messages": messages, "format": json.loads(schema_bytes)}

    def _send(self, method: str, path: str, body: bytes | None) -> HttpResponse:
        config = self._config
        assert config is not None
        host, port = config.address
        request = HttpRequest(method=method, host=host, port=port, path=path, body=body,
                              timeout=config.timeout_seconds)
        try:
            return self._transport(request)
        except TransportTimeout as exc:
            raise _Failed(GenerationFailure(
                FailureKind.TIMEOUT,
                f"Ollama did not answer within {config.timeout_seconds:g} s ({_short(exc)})")) from exc
        except ResponseTooLarge as exc:
            raise _Failed(GenerationFailure(FailureKind.RESPONSE_TOO_LARGE, _short(exc))) from exc
        except MalformedResponse as exc:
            raise _Failed(GenerationFailure(FailureKind.INVALID_RESPONSE,
                                            f"Ollama sent malformed HTTP framing ({_short(exc)})")) from exc
        except TransportUnavailable as exc:
            raise _Failed(GenerationFailure(
                FailureKind.SERVER_UNAVAILABLE,
                f"No Ollama server at {config.endpoint} ({_short(exc)}). "
                "Start it explicitly with `ollama serve`.")) from exc

    @staticmethod
    def _status_failure(response: HttpResponse, tag: str | None = None) -> GenerationFailure | None:
        status = response.status
        if 300 <= status < 400:
            return GenerationFailure(FailureKind.REDIRECT,
                                     f"Ollama answered HTTP {status} redirect; redirects are refused",
                                     status=status)
        if status == 200:
            return None
        error = None
        try:
            payload = _strict_loads(response.body)
            if isinstance(payload, dict) and isinstance(payload.get("error"), str):
                error = payload["error"]
        except (UnicodeError, ValueError):
            pass
        if status == 404 and error and _is_missing_model_error(error, tag):
            return GenerationFailure(FailureKind.MODEL_MISSING, _short(error), status=status)
        detail = f": {_short(error)}" if error else ""
        return GenerationFailure(FailureKind.HTTP_ERROR, f"Ollama answered HTTP {status}{detail}",
                                 status=status)

    def _request_json(self, method: str, path: str, body: bytes | None,
                      tag: str | None = None) -> dict[str, Any]:
        response = self._send(method, path, body)
        failure = self._status_failure(response, tag)
        if failure:
            raise _Failed(failure)
        try:
            payload = _strict_loads(response.body)
        except (UnicodeError, ValueError) as exc:
            raise _Failed(GenerationFailure(FailureKind.INVALID_RESPONSE,
                                            f"Ollama {path} did not return JSON")) from exc
        if not isinstance(payload, dict):
            raise _Failed(GenerationFailure(FailureKind.INVALID_RESPONSE,
                                            f"Ollama {path} did not return a JSON object"))
        return payload

    def _chat(self, tag: str, fields: dict[str, Any], started: float, *,
              used_fallback: bool) -> GenerationResult | GenerationFailure:
        config = self._config
        assert config is not None
        body = json.dumps({
            "model": tag,
            **fields,
            "stream": False,
            "think": False,
            "options": {
                "temperature": TEMPERATURE,
                "seed": SEED,
                "num_predict": config.max_output_tokens,
                "num_ctx": config.context_tokens,
            },
        }).encode()

        def fail(kind: FailureKind, message: str, status: int | None = None) -> GenerationFailure:
            return GenerationFailure(kind, message, requested_model=tag,
                                     latency_seconds=self._clock() - started, status=status)

        try:
            response = self._send("POST", "/api/chat", body)
        except _Failed as failed:
            f = failed.failure
            return fail(f.kind, f.message, f.status)
        failure = self._status_failure(response, tag)
        if failure:
            return fail(failure.kind, failure.message, failure.status)

        try:
            payload = _strict_loads(response.body)
        except (UnicodeError, ValueError):
            return fail(FailureKind.INVALID_RESPONSE, "Ollama /api/chat did not return JSON")
        if not isinstance(payload, dict):
            return fail(FailureKind.INVALID_RESPONSE, "Ollama /api/chat did not return a JSON object")
        message = payload.get("message")
        if payload.get("done") is not True or not isinstance(message, dict) \
                or not isinstance(message.get("content"), str):
            return fail(FailureKind.INVALID_RESPONSE, "Ollama /api/chat response was incomplete")
        reason = payload.get("done_reason")
        if reason == "length":
            return fail(FailureKind.TRUNCATED,
                        f"Model output hit the {config.max_output_tokens}-token limit")
        if reason != "stop":
            return fail(FailureKind.INVALID_RESPONSE,
                        f"Ollama /api/chat finished with done_reason {_short(reason)!r}")
        try:
            data = _strict_loads(message["content"])
        except (UnicodeError, ValueError):
            return fail(FailureKind.INVALID_JSON, "Model output was not valid JSON")
        if not isinstance(data, dict):
            return fail(FailureKind.INVALID_JSON, "Model output was not a JSON object")

        reported = payload.get("model")
        if not isinstance(reported, str) or not reported:
            return fail(FailureKind.INVALID_RESPONSE, "Ollama /api/chat did not report its model")
        return GenerationResult(
            data=data,
            requested_model=tag,
            model=reported,
            used_fallback=used_fallback,
            latency_seconds=self._clock() - started,
            prompt_tokens=_count(payload.get("prompt_eval_count")),
            output_tokens=_count(payload.get("eval_count")),
            load_seconds=_seconds(payload.get("load_duration")),
            server_total_seconds=_seconds(payload.get("total_duration")),
            eval_seconds=_seconds(payload.get("eval_duration")),
        )
