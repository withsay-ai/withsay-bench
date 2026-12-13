"""Page 8 statistics (design 1.1 and 2.8). Standard library only."""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from statistics import NormalDist


def zero_failure_upper(n: int, conf: float = 0.95) -> float:
    return 1 - (1 - conf) ** (1 / n)


def min_n_zero_failure(limit: float, conf: float = 0.95) -> int:
    return math.ceil(math.log(1 - conf) / math.log(1 - limit))


def familywise_n(limit: float, k: int, conf: float = 0.95) -> int:
    return math.ceil(math.log((1 - conf) / k) / math.log(1 - limit))  # Bonferroni: alpha / k


def pass_probability(true_rate: float, n: int) -> float:
    return (1 - true_rate) ** n


def _cdf(x: int, n: int, p: float) -> float:
    """P(X <= x) for 0 < p < 1; terms in log space so that n in the thousands does not overflow."""
    lp, lq, ln = math.log(p), math.log1p(-p), math.lgamma(n + 1)
    return math.fsum(
        math.exp(ln - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq) for i in range(x + 1)
    )


def _solve_p(x: int, n: int, target: float) -> float:
    """The p at which P(X <= x) == target; the CDF falls as p rises."""
    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if mid in (lo, hi):
            break
        lo, hi = (mid, hi) if _cdf(x, n, mid) > target else (lo, mid)
    return (lo + hi) / 2


def clopper_pearson(x: int, n: int, conf: float = 0.95, side: str = "upper") -> tuple[float, float]:
    """(lower, upper). side "upper" and "lower" are one-sided at `conf`; the other end is 0 or 1."""
    if not 0 <= x <= n or n < 1:
        raise ValueError(f"bad counts x={x} n={n}")
    if side not in ("upper", "lower", "two"):
        raise ValueError(f"bad side {side!r}")
    alpha = (1 - conf) / (2 if side == "two" else 1)
    low = _solve_p(x - 1, n, 1 - alpha) if side != "upper" and x > 0 else 0.0
    high = _solve_p(x, n, alpha) if side != "lower" and x < n else 1.0
    return low, high


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact binomial p on b + c discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    term = total = 1
    for i in range(1, min(b, c) + 1):
        term = term * (n - i + 1) // i
        total += term
    return min(1.0, 2 * total / (1 << n))


def paired_diff_lower(b: int, c: int, n: int, conf: float = 0.95) -> float:
    """Tango score lower bound for p_D - p_B; b = pairs only D completed, c = pairs only B completed."""
    z = NormalDist().inv_cdf(conf)

    def score(d: float) -> float:
        qa, qb, qc = 2 * n, -b - c + (2 * n - b + c) * d, -c * d * (1 - d)
        q = (math.sqrt(max(qb * qb - 4 * qa * qc, 0.0)) - qb) / (2 * qa)
        variance = n * (2 * q + d * (1 - d))
        top = b - c - n * d
        return top / math.sqrt(variance) if variance > 0 else math.copysign(math.inf, top)

    lo, hi = -1.0, (b - c) / n
    if hi <= lo:
        return lo
    for _ in range(100):
        mid = (lo + hi) / 2
        if mid in (lo, hi):
            break
        lo, hi = (mid, hi) if score(mid) > z else (lo, mid)
    return hi


def cohen_kappa(a: Sequence[str], b: Sequence[str]) -> float | None:
    """None when undefined: no items, or either rater used one class only (D-7)."""
    if len(a) != len(b):
        raise ValueError("raters differ in length")
    if len(set(a)) < 2 or len(set(b)) < 2:
        return None
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    expected = sum(a.count(k) * b.count(k) for k in set(a)) / n**2
    return (observed - expected) / (1 - expected)


def collapse(rows: Iterable[Mapping], key: str, failed: str) -> dict[str, bool]:
    """cluster -> did any of its rows fail."""
    out: dict = {}
    for row in rows:
        out[row[key]] = out.get(row[key], False) or bool(row[failed])
    return out


def bootstrap_ratio(
    pairs: Sequence[tuple[str, float, float]], seed: int, reps: int = 10000, conf: float = 0.95
) -> tuple[float, float]:
    """Cluster bootstrap, by root, of mean(x) / mean(y). A rate with no event has no bootstrap interval (page 8)."""
    sums: dict[str, list[float]] = {}
    for root, x, y in pairs:
        cluster = sums.setdefault(root, [0.0, 0.0])
        cluster[0] += x
        cluster[1] += y
    clusters = list(sums.values())
    if not sum(c[0] for c in clusters) or not sum(c[1] for c in clusters):
        raise ValueError("zero events")
    rng = random.Random(seed)
    ratios = []
    for _ in range(reps):
        sample = rng.choices(clusters, k=len(clusters))
        y = sum(c[1] for c in sample)
        ratios.append(sum(c[0] for c in sample) / y if y else math.inf)
    ratios.sort()
    tail = int(reps * (1 - conf) / 2)
    return ratios[tail], ratios[reps - 1 - tail]


def mcnemar_power(n: int, p10: float, p01: float, alpha: float = 0.05, seed: int = 0, reps: int = 20000) -> float:
    """Simulated power of the exact McNemar test from expected discordant rates."""
    if p10 + p01 == 0:
        return 0.0
    rng = random.Random(seed)
    p_values: dict[tuple[int, int], float] = {}
    rejected = 0
    for _ in range(reps):
        m = rng.binomialvariate(n, p10 + p01)
        b = rng.binomialvariate(m, p10 / (p10 + p01))
        if (b, m) not in p_values:
            p_values[b, m] = mcnemar_exact(b, m - b)
        rejected += p_values[b, m] <= alpha
    return rejected / reps
