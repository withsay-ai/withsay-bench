import itertools
import math

import pytest
from scipy.optimize import minimize_scalar
from scipy.stats import beta, binom, binomtest, norm

from wsbench import stats


def test_page8_table_and_resizing():
    for n, want in ((70, 0.04189), (300, 0.00994), (600, 0.00498), (2995, 0.0009997), (3000, 0.0009981)):
        assert stats.zero_failure_upper(n) == pytest.approx(want, abs=5e-6)
    assert stats.min_n_zero_failure(0.001) == 2995
    assert stats.zero_failure_upper(2994) > 0.001
    assert stats.familywise_n(0.001, 1) == 2995
    assert stats.familywise_n(0.001, 2) == 3688
    assert stats.familywise_n(0.001, 3) == 4093
    assert stats.pass_probability(0.0005, 3000) == pytest.approx(0.223, abs=5e-4)


def test_clopper_pearson_reference_and_scipy_grid():
    assert stats.clopper_pearson(1, 3000)[1] == pytest.approx(0.001580, abs=5e-7)
    assert stats.clopper_pearson(0, 600)[1] == pytest.approx(stats.zero_failure_upper(600), abs=1e-12)
    for n, conf in itertools.product((1, 7, 70, 600, 3000), (0.9, 0.95, 0.99)):
        for x in sorted({0, 1, 2, n // 2, n - 1, n} & set(range(n + 1))):
            a = 1 - conf
            up = 1.0 if x == n else beta.ppf(conf, x + 1, n - x)
            low = 0.0 if x == 0 else beta.ppf(a, x, n - x + 1)
            two = (0.0 if x == 0 else beta.ppf(a / 2, x, n - x + 1), 1.0 if x == n else beta.ppf(1 - a / 2, x + 1, n - x))
            assert stats.clopper_pearson(x, n, conf) == pytest.approx((0.0, up), abs=1e-9)
            assert stats.clopper_pearson(x, n, conf, "lower") == pytest.approx((low, 1.0), abs=1e-9)
            assert stats.clopper_pearson(x, n, conf, "two") == pytest.approx(two, abs=1e-9)
    with pytest.raises(ValueError):
        stats.clopper_pearson(4, 3)
    with pytest.raises(ValueError):
        stats.clopper_pearson(0, 3, side="both")


def test_mcnemar_exact():
    assert stats.mcnemar_exact(0, 5) == 0.0625
    assert stats.mcnemar_exact(0, 0) == 1.0
    for b, c in itertools.product(range(0, 13), range(0, 13)):
        if b + c:
            assert stats.mcnemar_exact(b, c) == pytest.approx(binomtest(b, b + c, 0.5).pvalue, rel=1e-9)
    assert 0 <= stats.mcnemar_exact(1000, 2000) < 1e-60


def test_paired_diff_lower_reference_values():
    for args, want in (((0, 0, 600), -0.00449), ((0, 1, 600), -0.00744), ((0, 2, 600), -0.01002), ((0, 0, 120), -0.02205)):
        assert stats.paired_diff_lower(*args) == pytest.approx(want, abs=5e-5)
    assert stats.paired_diff_lower(0, 0, 267) < -0.01 < stats.paired_diff_lower(0, 0, 268)
    assert stats.paired_diff_lower(0, 10, 10) == -1.0


def test_paired_diff_lower_is_the_constrained_likelihood_score_bound():
    for b, c, n in ((3, 5, 100), (0, 2, 600), (7, 1, 50), (0, 0, 120), (20, 30, 200)):
        d = stats.paired_diff_lower(b, c, n)

        def nll(q):  # q = P(only the comparator), q + d = P(only the candidate)
            return -sum(k * math.log(p) for k, p in ((b, q + d), (c, q), (n - b - c, 1 - 2 * q - d)) if k)

        q = minimize_scalar(nll, bounds=(max(0.0, -d), (1 - d) / 2), method="bounded", options={"xatol": 1e-13}).x
        t = (b - c - n * d) / math.sqrt(n * (2 * q + d * (1 - d)))
        assert t == pytest.approx(norm.ppf(0.95), abs=2e-3)


def test_cohen_kappa():
    a = ["p"] * 25 + ["n"] * 975
    b = ["n"] * 25 + ["p"] * 25 + ["n"] * 950
    assert stats.cohen_kappa(a, b) == pytest.approx(-0.0256, abs=5e-5)
    assert stats.cohen_kappa(["x", "y"], ["x", "y"]) == 1.0
    assert stats.cohen_kappa(["x", "x"], ["x", "y"]) is None
    assert stats.cohen_kappa([], []) is None
    with pytest.raises(ValueError):
        stats.cohen_kappa(["x"], [])


def test_collapse():
    rows = [{"root": "a", "bad": 0}, {"root": "a", "bad": 1}, {"root": "b", "bad": 0}, {"root": "b", "bad": None}]
    assert stats.collapse(rows, "root", "bad") == {"a": True, "b": False}


def test_bootstrap_ratio():
    pairs = [(f"r{i}", 1.0 + i % 3, 2.0 + i % 3) for i in range(60)]
    low, high = stats.bootstrap_ratio(pairs, seed=1, reps=2000)
    point = sum(p[1] for p in pairs) / sum(p[2] for p in pairs)
    assert low < point < high
    assert (low, high) == stats.bootstrap_ratio(pairs, seed=1, reps=2000)
    with pytest.raises(ValueError, match="zero events"):
        stats.bootstrap_ratio([("a", 0, 1), ("b", 0, 1)], seed=1)
    with pytest.raises(ValueError, match="zero events"):
        stats.bootstrap_ratio([("a", 1, 0)], seed=1)


def test_mcnemar_power_against_the_exact_sum():
    n, p10, p01 = 100, 0.08, 0.02
    exact = sum(
        binom.pmf(m, n, p10 + p01) * binom.pmf(b, m, p10 / (p10 + p01))
        for m in range(1, n + 1)
        for b in range(m + 1)
        if binomtest(b, m, 0.5).pvalue <= 0.05
    )
    assert stats.mcnemar_power(n, p10, p01, seed=3) == pytest.approx(exact, abs=0.012)
    assert stats.mcnemar_power(n, 0, 0) == 0.0
