"""Deterministic, small-feature logistic regression for offline forecasts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import exp, fsum, hypot, isfinite, log, log1p, sqrt, ulp

from .models import DataError


_MAX_ITERATIONS = 100
_GRADIENT_TOLERANCE = 1e-9
_MAX_BACKTRACKS = 30


def _finite(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DataError("expected a finite numeric model value")
    try:
        number = float(value)
    except OverflowError as exc:
        raise DataError("expected a finite numeric model value") from exc
    if not isfinite(number):
        raise DataError("expected a finite numeric model value")
    return number


def _sigmoid(value: float) -> float:
    tail = exp(-abs(value))
    return 1 / (1 + tail) if value >= 0 else tail / (1 + tail)


def _prepare(
    row: Sequence[float | None], means: tuple[float, ...], scales: tuple[float, ...]
) -> tuple[float, ...]:
    if len(row) != len(means):
        raise DataError("feature row width does not match the model")
    return tuple(
        0.0 if value is None else _finite((_finite(value) - mean) / scale)
        for value, mean, scale in zip(row, means, scales)
    )


@dataclass(frozen=True)
class LogisticModel:
    """Fitted coefficients and the training transformations they require."""

    means: tuple[float, ...]
    scales: tuple[float, ...]
    coefficients: tuple[float, ...]
    intercept: float
    penalty: float
    iterations: int

    def predict(self, row: Sequence[float | None]) -> float:
        values = _prepare(row, self.means, self.scales)
        logit = self.intercept + fsum(
            value * coefficient for value, coefficient in zip(values, self.coefficients)
        )
        return _sigmoid(logit)

    def to_dict(self) -> dict:
        return {
            "means": list(self.means),
            "scales": list(self.scales),
            "coefficients": list(self.coefficients),
            "intercept": self.intercept,
            "penalty": self.penalty,
            "iterations": self.iterations,
        }

    @classmethod
    def from_dict(cls, payload: Mapping) -> LogisticModel:
        def vector(name: str) -> tuple[float, ...]:
            values = payload.get(name)
            if not isinstance(values, (list, tuple)):
                raise DataError(f"invalid model artifact field: {name}")
            return tuple(_finite(value) for value in values)

        means, scales, coefficients = (vector(name) for name in ("means", "scales", "coefficients"))
        if not means or not len(means) == len(scales) == len(coefficients):
            raise DataError("model artifact vectors must have the same positive length")
        intercept = _finite(payload.get("intercept"))
        penalty = _finite(payload.get("penalty"))
        iterations = payload.get("iterations")
        if penalty <= 0 or any(scale <= 0 for scale in scales):
            raise DataError("model penalty and scales must be positive")
        if type(iterations) is not int or not 0 <= iterations <= _MAX_ITERATIONS:
            raise DataError("invalid model iteration count")
        return cls(means, scales, coefficients, intercept, penalty, iterations)


def _objective(
    rows: Sequence[tuple[float, ...]], labels: Sequence[int], weights: Sequence[float], penalty: float
) -> float:
    def losses():
        for row, label in zip(rows, labels):
            logit = fsum(value * weight for value, weight in zip(row, weights))
            yield max(0.0, logit if label == 0 else -logit) + log1p(exp(-abs(logit)))

    return fsum(losses()) / len(rows) + penalty * fsum(value * value for value in weights[1:]) / 2


def _derivatives(
    rows: Sequence[tuple[float, ...]], labels: Sequence[int], weights: Sequence[float], penalty: float
) -> tuple[list[float], list[list[float]]]:
    size = len(weights)
    gradient = [0.0] * size
    hessian = [[0.0] * size for _ in range(size)]
    for row, label in zip(rows, labels):
        logit = fsum(value * weight for value, weight in zip(row, weights))
        tail = _sigmoid(-abs(logit))
        residual = _sigmoid(logit) if label == 0 else -_sigmoid(-logit)
        curvature = tail * (1 - tail)
        for i, value in enumerate(row):
            gradient[i] += residual * value
            weighted = curvature * value
            for j in range(i + 1):
                hessian[i][j] += weighted * row[j]
    for i in range(size):
        gradient[i] /= len(rows)
        for j in range(i + 1):
            hessian[i][j] /= len(rows)
            hessian[j][i] = hessian[i][j]
        if i:
            gradient[i] += penalty * weights[i]
            hessian[i][i] += penalty
    return gradient, hessian


def _solve(hessian: list[list[float]], gradient: list[float]) -> list[float]:
    """Solve the positive definite Newton system by Cholesky factorization."""
    size = len(gradient)
    factor = [[0.0] * size for _ in range(size)]
    for i in range(size):
        for j in range(i + 1):
            residual = hessian[i][j] - fsum(factor[i][k] * factor[j][k] for k in range(j))
            if i == j:
                if not isfinite(residual) or residual <= 0:
                    raise DataError("logistic fit encountered a singular curvature matrix")
                factor[i][j] = sqrt(residual)
            else:
                factor[i][j] = residual / factor[j][j]

    forward = [0.0] * size
    for i in range(size):
        residual = gradient[i] - fsum(factor[i][j] * forward[j] for j in range(i))
        forward[i] = residual / factor[i][i]
    step = [0.0] * size
    for i in reversed(range(size)):
        residual = forward[i] - fsum(factor[j][i] * step[j] for j in range(i + 1, size))
        step[i] = residual / factor[i][i]
    return step


def fit(
    rows: Sequence[Sequence[float | None]], labels: Sequence[int], penalty: float
) -> LogisticModel:
    """Minimize mean binary log loss plus penalty/2 times squared slopes."""
    penalty = _finite(penalty)
    if penalty <= 0:
        raise DataError("model penalty must be positive")
    if not rows or len(rows) != len(labels) or not rows[0]:
        raise DataError("training requires matching, nonempty feature rows and labels")
    if any(type(label) is not int or label not in (0, 1) for label in labels) or len(set(labels)) != 2:
        raise DataError("training requires both binary label classes")
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise DataError("training rows must have equal width")

    means = []
    scales = []
    for column in zip(*rows):
        observed = [_finite(value) for value in column if value is not None]
        if not observed:
            raise DataError("a training feature column has no observed values")
        mean = fsum(value / len(observed) for value in observed)
        scale = hypot(*(value - mean for value in observed)) / sqrt(len(rows))
        means.append(_finite(mean))
        scales.append(_finite(scale) if scale else 1.0)
    centers, spreads = tuple(means), tuple(scales)
    design = [(1.0, *_prepare(row, centers, spreads)) for row in rows]
    positive = sum(labels)
    weights = [log(positive / (len(labels) - positive)), *([0.0] * width)]
    loss = _objective(design, labels, weights, penalty)

    for iteration in range(_MAX_ITERATIONS + 1):
        gradient, hessian = _derivatives(design, labels, weights, penalty)
        if max(abs(value) for value in gradient) <= _GRADIENT_TOLERANCE:
            return LogisticModel(centers, spreads, tuple(weights[1:]), weights[0], penalty, iteration)
        if iteration == _MAX_ITERATIONS:
            break
        step = _solve(hessian, gradient)
        rate = 1.0
        for _ in range(_MAX_BACKTRACKS):
            candidate = [weight - rate * delta for weight, delta in zip(weights, step)]
            candidate_loss = _objective(design, labels, candidate, penalty)
            # The final Newton step can be smaller than a representable loss change.
            if isfinite(candidate_loss) and candidate_loss <= loss + 4 * ulp(loss):
                weights, loss = candidate, candidate_loss
                break
            rate /= 2
        else:
            raise DataError("logistic fit could not find a decreasing Newton step")

    raise DataError("logistic fit did not converge")
