"""Spread statistics for the results table: Wilson interval and a bootstrap over templates."""

import math
import random
import statistics


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Return the Wilson score interval for `k` successes in `n` trials, bounds clamped to [0, 1].

    Raises ValueError unless `n` is an int >= 1 and 0 <= `k` <= `n`.
    """
    if not (isinstance(n, int) and isinstance(k, int)) or n < 1 or not 0 <= k <= n:
        raise ValueError(f"wilson needs an int n >= 1 and 0 <= k <= n, got k={k!r} n={n!r}")
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def bootstrap(by_template: dict[str, list[float]], draws: int = 10_000, seed: int = 0) -> tuple[float, float]:
    """Return the 2.5th and 97.5th percentiles of the pooled mean over `draws` resamples of the templates.

    Each draw picks as many templates as there are, with replacement, and averages all their episode values.
    Raises ValueError for an empty dict or a template with no values.
    """
    if not by_template or any(not v for v in by_template.values()):
        raise ValueError("bootstrap needs at least one template, each with at least one value")
    keys = sorted(by_template)
    sums = [sum(by_template[k]) for k in keys]
    counts = [len(by_template[k]) for k in keys]
    rng = random.Random(seed)
    idx = range(len(keys))
    means = []
    for _ in range(draws):
        pick = rng.choices(idx, k=len(keys))
        means.append(sum(sums[i] for i in pick) / sum(counts[i] for i in pick))
    cuts = statistics.quantiles(means, n=40, method="inclusive")
    return cuts[0], cuts[-1]
