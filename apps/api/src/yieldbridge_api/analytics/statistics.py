"""Dependency-free deterministic statistical helpers."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, isfinite, lgamma, log, log1p, sqrt
from statistics import fmean
from typing import Iterable, Literal, Sequence

from .models import DataStatus


@dataclass(frozen=True, slots=True)
class CorrelationStatistic:
    method: Literal["pearson", "spearman"]
    coefficient: float | None
    sample_size: int
    data_status: DataStatus


def _finite(values: Iterable[float]) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if not all(isfinite(value) for value in result):
        raise ValueError("statistical inputs must be finite")
    return result


def sample_standard_deviation(values: Iterable[float]) -> float | None:
    sample = _finite(values)
    if len(sample) < 2:
        return None
    mean = fmean(sample)
    return sqrt(sum((value - mean) ** 2 for value in sample) / (len(sample) - 1))


def wilson_interval(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float] | None:
    if successes < 0 or total < 0 or successes > total:
        raise ValueError("Wilson counts must satisfy 0 <= successes <= total")
    if not isfinite(z) or z <= 0:
        raise ValueError("z must be finite and positive")
    if total == 0:
        return None
    proportion = successes / total
    z2 = z * z
    denominator = 1 + z2 / total
    centre = (proportion + z2 / (2 * total)) / denominator
    margin = z * sqrt((proportion * (1 - proportion) + z2 / (4 * total)) / total) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _bounded_coefficient(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) != len(y):
        raise ValueError("paired series must have equal lengths")
    if len(x) < 3:
        return None
    mean_x = fmean(x)
    mean_y = fmean(y)
    dx = tuple(value - mean_x for value in x)
    dy = tuple(value - mean_y for value in y)
    denominator = sqrt(sum(value * value for value in dx) * sum(value * value for value in dy))
    if denominator == 0:
        return None
    raw = sum(left * right for left, right in zip(dx, dy, strict=True)) / denominator
    return min(1.0, max(-1.0, raw))


def pearson(x: Iterable[float], y: Iterable[float]) -> CorrelationStatistic:
    left = _finite(x)
    right = _finite(y)
    coefficient = _bounded_coefficient(left, right)
    return CorrelationStatistic(
        method="pearson",
        coefficient=coefficient,
        sample_size=len(left),
        data_status="available" if coefficient is not None else "insufficient_data",
    )


def _average_ranks(values: Sequence[float]) -> tuple[float, ...]:
    order = sorted(range(len(values)), key=lambda index: (values[index], index))
    ranks = [0.0] * len(values)
    offset = 0
    while offset < len(order):
        end = offset + 1
        while end < len(order) and values[order[end]] == values[order[offset]]:
            end += 1
        average_rank = ((offset + 1) + end) / 2
        for sorted_index in range(offset, end):
            ranks[order[sorted_index]] = average_rank
        offset = end
    return tuple(ranks)


def spearman(x: Iterable[float], y: Iterable[float]) -> CorrelationStatistic:
    left = _finite(x)
    right = _finite(y)
    if len(left) != len(right):
        raise ValueError("paired series must have equal lengths")
    coefficient = _bounded_coefficient(_average_ranks(left), _average_ranks(right))
    return CorrelationStatistic(
        method="spearman",
        coefficient=coefficient,
        sample_size=len(left),
        data_status="available" if coefficient is not None else "insufficient_data",
    )


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Stable continued fraction for the regularized incomplete beta."""

    maximum_iterations = 200
    epsilon = 3e-14
    minimum = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < minimum:
        d = minimum
    d = 1.0 / d
    value = d
    for iteration in range(1, maximum_iterations + 1):
        even = 2 * iteration
        numerator = iteration * (b - iteration) * x / ((qam + even) * (a + even))
        d = 1.0 + numerator * d
        if abs(d) < minimum:
            d = minimum
        c = 1.0 + numerator / c
        if abs(c) < minimum:
            c = minimum
        d = 1.0 / d
        value *= d * c
        numerator = -(a + iteration) * (qab + iteration) * x / (
            (a + even) * (qap + even)
        )
        d = 1.0 + numerator * d
        if abs(d) < minimum:
            d = minimum
        c = 1.0 + numerator / c
        if abs(c) < minimum:
            c = minimum
        d = 1.0 / d
        delta = d * c
        value *= delta
        if abs(delta - 1.0) <= epsilon:
            return value
    raise ArithmeticError("incomplete beta fraction did not converge")


def _regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    if not all(isfinite(value) for value in (x, a, b)) or not 0 <= x <= 1 or a <= 0 or b <= 0:
        raise ValueError("incomplete beta inputs are invalid")
    if x == 0:
        return 0.0
    if x == 1:
        return 1.0
    scale = exp(lgamma(a + b) - lgamma(a) - lgamma(b) + a * log(x) + b * log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        result = scale * _beta_continued_fraction(a, b, x) / a
    else:
        result = 1.0 - scale * _beta_continued_fraction(b, a, 1.0 - x) / b
    return min(1.0, max(0.0, result))


def two_sided_correlation_p_value(coefficient: float | None, sample_size: int) -> float | None:
    """Two-sided t-test p-value for a Pearson/Spearman coefficient.

    Spearman uses the conventional t approximation. A missing coefficient or
    fewer than three pairs remains explicitly insufficient.
    """

    if coefficient is None or sample_size < 3:
        return None
    if not isfinite(coefficient) or not -1 <= coefficient <= 1:
        raise ValueError("correlation coefficient must be finite in [-1,1]")
    absolute = abs(coefficient)
    if absolute == 1:
        return 0.0
    degrees_of_freedom = float(sample_size - 2)
    # The two-sided Student-t probability simplifies to this regularized
    # incomplete-beta form with x = 1-r^2.
    return _regularized_incomplete_beta(
        1.0 - absolute * absolute,
        degrees_of_freedom / 2.0,
        0.5,
    )
