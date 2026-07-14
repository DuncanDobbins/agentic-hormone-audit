from __future__ import annotations

from decimal import Decimal
from itertools import product
from math import sqrt

import pytest

from ahaudit.sprite_math import run_statistical_check


def test_strict_range_plausibility_flags_impossible_sd() -> None:
    result = run_statistical_check(
        mean="1.00",
        sd="2.00",
        n="10",
        lower_bound="0",
        upper_bound="2",
        granularity="1",
    )

    assert result.status == "flag"
    assert result.check_type == "range_plausibility_error"
    assert result.method == "strict_range_plausibility"


def test_exact_sprite_passes_when_dataset_is_possible() -> None:
    result = run_statistical_check(
        mean="1.00",
        sd="1.15",
        n="4",
        lower_bound="0",
        upper_bound="2",
        granularity="1",
    )

    assert result.status == "clean"
    assert result.method == "exact_sprite"


def test_exact_sprite_flags_when_discrete_values_cannot_match() -> None:
    result = run_statistical_check(
        mean="0.33",
        sd="0.50",
        n="3",
        lower_bound="0",
        upper_bound="1",
        granularity="1",
    )

    assert result.status == "flag"
    assert result.check_type == "sprite_error"


def test_deterministic_math_rejects_missing_or_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="numeric mean"):
        run_statistical_check(
            mean="not-a-number",
            sd="1",
            n="10",
            lower_bound="0",
            upper_bound="5",
            granularity="1",
        )

    with pytest.raises(ValueError, match="Upper bound"):
        run_statistical_check(
            mean="1",
            sd="1",
            n="10",
            lower_bound="5",
            upper_bound="0",
            granularity="1",
        )


def test_nonunit_granularity_exact_sprite_uses_original_scale_units() -> None:
    result = run_statistical_check(
        mean="0.50",
        sd="0.58",
        n="4",
        lower_bound="0",
        upper_bound="1",
        granularity="0.5",
    )

    assert result.status == "clean"
    assert result.method == "exact_sprite"


def test_continuous_observed_range_uses_range_plausibility_only() -> None:
    result = run_statistical_check(
        mean="5.00",
        sd="1.00",
        n="20",
        lower_bound="0",
        upper_bound="10",
        granularity="continuous_observed_range",
    )

    assert result.status == "clean"
    assert result.method == "strict_range_plausibility"


def test_continuous_observed_range_can_flag_impossible_sd() -> None:
    result = run_statistical_check(
        mean="0.7",
        sd="3.0",
        n="22",
        lower_bound="0",
        upper_bound="2",
        granularity="continuous_observed_range",
    )

    assert result.status == "flag"
    assert result.check_type == "range_plausibility_error"
    assert result.method == "strict_range_plausibility"


def test_constant_observed_range_with_zero_sd_is_clean() -> None:
    result = run_statistical_check(
        mean="40",
        sd="0.0",
        n="12",
        lower_bound="40",
        upper_bound="40",
        granularity="continuous_observed_range",
    )

    assert result.status == "clean"
    assert result.method == "strict_range_plausibility"


def test_constant_observed_range_with_nonzero_sd_flags() -> None:
    result = run_statistical_check(
        mean="40",
        sd="0.4",
        n="12",
        lower_bound="40",
        upper_bound="40",
        granularity="continuous_observed_range",
    )

    assert result.status == "flag"
    assert result.check_type == "range_plausibility_error"


def test_fine_grained_exact_sprite_avoids_state_set_explosion() -> None:
    result = run_statistical_check(
        mean="2.00",
        sd="1.00",
        n="32",
        lower_bound="0",
        upper_bound="4",
        granularity="0.05",
    )

    assert result.status == "clean"
    assert result.method == "exact_sprite"


@pytest.mark.parametrize(
    ("values", "n", "reported_mean", "reported_sd"),
    [
        ([0, 1, 2], 4, "1.00", "1.15"),
        ([1, 2, 3], 3, "2.00", "1.00"),
        ([0, 0.5, 1], 4, "0.50", "0.58"),
    ],
)
def test_exact_sprite_agrees_with_bruteforce_possible_cases(
    values: list[float],
    n: int,
    reported_mean: str,
    reported_sd: str,
) -> None:
    lower = str(values[0])
    upper = str(values[-1])
    granularity = str(values[1] - values[0]) if len(values) > 1 else "1"

    assert _bruteforce_possible(values, n, reported_mean, reported_sd)
    result = run_statistical_check(
        mean=reported_mean,
        sd=reported_sd,
        n=n,
        lower_bound=lower,
        upper_bound=upper,
        granularity=granularity,
    )

    assert result.status == "clean"


def _bruteforce_possible(values: list[float], n: int, mean_text: str, sd_text: str) -> bool:
    mean_interval = _interval(mean_text)
    sd_interval = _interval(sd_text)
    for dataset in product(values, repeat=n):
        mean = sum(dataset) / n
        variance = sum((value - mean) ** 2 for value in dataset) / (n - 1)
        sd = sqrt(variance)
        if mean_interval[0] <= Decimal(str(mean)) <= mean_interval[1] and sd_interval[0] <= Decimal(
            str(sd)
        ) <= sd_interval[1]:
            return True
    return False


def _interval(text: str) -> tuple[Decimal, Decimal]:
    value = Decimal(text)
    decimals = len(text.split(".")[-1]) if "." in text else 0
    half = Decimal(5) * (Decimal(10) ** Decimal(-(decimals + 1)))
    return value - half, value + half
