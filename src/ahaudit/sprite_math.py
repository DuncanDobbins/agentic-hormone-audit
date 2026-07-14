from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation, getcontext
from functools import lru_cache
from math import sqrt

getcontext().prec = 28


@dataclass(frozen=True)
class NumericInterval:
    lower: Decimal
    upper: Decimal

    def contains(self, value: Decimal) -> bool:
        return self.lower <= value <= self.upper


@dataclass(frozen=True)
class SpriteResult:
    supported: bool
    consistent: bool | None
    message: str


@dataclass(frozen=True)
class RangePlausibilityResult:
    supported: bool
    consistent: bool | None
    message: str
    max_sd: Decimal | None = None


@dataclass(frozen=True)
class MathResult:
    check_type: str
    status: str
    method: str
    message: str
    max_sd: str = ""


def run_statistical_check(
    *,
    mean: str,
    sd: str,
    n: str | int,
    lower_bound: str,
    upper_bound: str,
    granularity: str = "1",
) -> MathResult:
    sample_size, lower, upper, step, exact_sprite_supported = _parse_inputs(
        n, lower_bound, upper_bound, granularity
    )
    try:
        range_result = check_range_plausibility(
            mean,
            sd,
            n=sample_size,
            lower_bound=lower,
            upper_bound=upper,
        )
    except InvalidOperation as exc:
        raise ValueError("Deterministic math requires numeric mean and SD.") from exc
    if range_result.supported and range_result.consistent is False:
        return MathResult(
            check_type="range_plausibility_error",
            status="flag",
            method="strict_range_plausibility",
            message=range_result.message,
            max_sd=str(range_result.max_sd or ""),
        )
    if not exact_sprite_supported:
        return MathResult(
            check_type="clean_or_unresolved",
            status="clean",
            method="strict_range_plausibility",
            message=range_result.message,
            max_sd=str(range_result.max_sd or ""),
        )
    try:
        sprite_result = check_sprite(
            mean,
            sd,
            n=sample_size,
            lower_bound=lower,
            upper_bound=upper,
            granularity=step,
        )
    except InvalidOperation as exc:
        raise ValueError("Deterministic math requires numeric mean and SD.") from exc
    if sprite_result.supported and sprite_result.consistent is False:
        return MathResult(
            check_type="sprite_error",
            status="flag",
            method="exact_sprite",
            message=sprite_result.message,
            max_sd=str(range_result.max_sd or ""),
        )
    if sprite_result.supported and sprite_result.consistent is True:
        return MathResult(
            check_type="clean",
            status="clean",
            method="exact_sprite",
            message=sprite_result.message,
            max_sd=str(range_result.max_sd or ""),
        )
    return MathResult(
        check_type="clean_or_unresolved",
        status="clean",
        method="strict_range_plausibility",
        message=range_result.message if range_result.supported else sprite_result.message,
        max_sd=str(range_result.max_sd or ""),
    )


def check_sprite(
    mean_text: str,
    sd_text: str,
    *,
    n: int,
    lower_bound: Decimal,
    upper_bound: Decimal,
    granularity: Decimal = Decimal("1"),
) -> SpriteResult:
    if n < 2:
        return SpriteResult(False, None, "SPRITE requires n >= 2.")
    if upper_bound <= lower_bound:
        return SpriteResult(False, None, "Scale upper bound must exceed lower bound.")
    if granularity <= 0:
        return SpriteResult(False, None, "Granularity must be positive.")
    if lower_bound == Decimal("0") and upper_bound == Decimal("1") and granularity == Decimal("1"):
        return _check_binary_sprite(mean_text, sd_text, n=n)

    width_steps = _to_step(upper_bound - lower_bound, granularity)
    lower_step = _to_step(lower_bound, granularity)
    upper_step = _to_step(upper_bound, granularity)
    mean_interval = rounding_interval(mean_text)
    sd_interval = rounding_interval(sd_text)
    mean_attainable = False

    if width_steps <= 8 and n <= 32:
        reachable = _reachable_states(n, lower_step, upper_step)[n]
        for sum_steps, sumsq_values in reachable.items():
            mean_value = Decimal(sum_steps) * granularity / Decimal(n)
            if not mean_interval.contains(mean_value):
                continue
            mean_attainable = True
            for sumsq in sumsq_values:
                sd_value = _sample_sd_from_steps(
                    sum_steps=sum_steps,
                    sumsq=sumsq,
                    n=n,
                    granularity=granularity,
                )
                if sd_value is not None and sd_interval.contains(sd_value):
                    return SpriteResult(
                        True,
                        True,
                        "At least one bounded discrete dataset matches the reported mean and SD.",
                    )
    elif n <= 80 and width_steps <= 80:
        target_lower, target_upper = _mean_interval_step_bounds(mean_text, n=n, granularity=granularity)
        if target_upper < target_lower:
            return SpriteResult(
                False,
                None,
                "Reported mean is not attainable at the stated n/granularity; mean-only issue is outside SPRITE/impossible-SD scope.",
            )
        if (target_upper - target_lower) > max(25, width_steps):
            return SpriteResult(
                False,
                None,
                "Exact SPRITE search is disabled for this n/range; use range plausibility.",
            )
        reachable_bits = _reachable_target_bitsets(n, lower_step, upper_step, target_lower, target_upper)
        for sum_steps, sumsq_bits in reachable_bits.items():
            mean_value = Decimal(sum_steps) * granularity / Decimal(n)
            if not mean_interval.contains(mean_value):
                continue
            mean_attainable = True
            sumsq_lower, sumsq_upper = _sumsq_interval_for_sd(
                mean_value=mean_value,
                sd_text=sd_text,
                n=n,
                granularity=granularity,
            )
            if _has_bit_in_range(sumsq_bits, sumsq_lower, sumsq_upper):
                return SpriteResult(
                    True,
                    True,
                    "At least one bounded discrete dataset matches the reported mean and SD.",
                )
    elif width_steps <= 100:
        target_lower, target_upper = _mean_interval_step_bounds(mean_text, n=n, granularity=granularity)
        target_lower = max(target_lower, n * lower_step)
        target_upper = min(target_upper, n * upper_step)
        if target_upper < target_lower:
            return SpriteResult(
                False,
                None,
                "Reported mean is not attainable at the stated n/granularity; mean-only issue is outside SPRITE/impossible-SD scope.",
            )
        sd_upper = max(Decimal("0"), sd_interval.upper)
        for sum_steps in range(target_lower, target_upper + 1):
            min_sd = _minimum_sample_sd_for_integer_sum(
                n=n,
                sum_steps=sum_steps,
                lower_step=lower_step,
                upper_step=upper_step,
                granularity=granularity,
            )
            if min_sd is None:
                continue
            mean_attainable = True
            if sd_upper >= min_sd:
                return SpriteResult(
                    False,
                    None,
                    "Large-n exact SPRITE search is inconclusive; use range plausibility.",
                )
        if mean_attainable:
            return SpriteResult(
                True,
                False,
                "Reported SD is below the minimum possible SD for any bounded discrete dataset with the reported rounded mean.",
            )
    else:
        return SpriteResult(
            False,
            None,
            "Exact SPRITE search is disabled for this n/range; use range plausibility.",
        )

    if not mean_attainable:
        return SpriteResult(
            False,
            None,
            "Reported mean is not attainable at the stated n/granularity; mean-only issue is outside SPRITE/impossible-SD scope.",
        )
    return SpriteResult(True, False, "No bounded discrete dataset matches the reported mean and SD.")


def check_range_plausibility(
    mean_text: str,
    sd_text: str,
    *,
    n: int,
    lower_bound: Decimal,
    upper_bound: Decimal,
) -> RangePlausibilityResult:
    if n < 2:
        return RangePlausibilityResult(False, None, "Range plausibility requires n >= 2.")
    if upper_bound < lower_bound:
        return RangePlausibilityResult(False, None, "Scale upper bound must exceed lower bound.")

    mean_interval = rounding_interval(mean_text)
    sd_interval = rounding_interval(sd_text)
    if upper_bound == lower_bound:
        mean_consistent = mean_interval.contains(lower_bound)
        sd_consistent = sd_interval.lower <= Decimal("0")
        return RangePlausibilityResult(
            True,
            mean_consistent and sd_consistent,
            "Reported mean and SD are compatible with a constant observed range."
            if mean_consistent and sd_consistent
            else "Reported mean or SD is impossible for a constant observed range.",
            max_sd=Decimal("0"),
        )
    if mean_interval.upper < lower_bound or mean_interval.lower > upper_bound:
        return RangePlausibilityResult(
            True,
            False,
            "Reported mean lies outside the stated scale range.",
            max_sd=Decimal("0"),
        )

    candidate_means = {mean_interval.lower, midpoint(mean_interval), mean_interval.upper}
    max_sd = Decimal("0")
    for mean_value in candidate_means:
        if mean_value < lower_bound or mean_value > upper_bound:
            continue
        variance_bound = (
            (Decimal(n) / Decimal(n - 1)) * (mean_value - lower_bound) * (upper_bound - mean_value)
        )
        variance_bound = max(Decimal("0"), variance_bound)
        max_sd = max(max_sd, Decimal(str(sqrt(float(variance_bound)))))

    consistent = sd_interval.lower <= max_sd
    message = (
        "Reported mean and SD are compatible with the stated scale bounds."
        if consistent
        else "Reported SD exceeds the maximum possible SD for the stated scale bounds."
    )
    return RangePlausibilityResult(True, consistent, message, max_sd=max_sd)


def parse_decimal(text: str) -> Decimal:
    cleaned = str(text).strip().lower().replace(",", "")
    if not cleaned:
        raise InvalidOperation("empty decimal")
    return Decimal(cleaned)


def infer_decimal_places(text: str) -> int:
    stripped = str(text).strip().lower()
    if "." not in stripped:
        return 0
    return len(stripped.split(".")[-1].rstrip(")"))


def rounding_interval(text: str) -> NumericInterval:
    value = parse_decimal(text)
    decimals = infer_decimal_places(text)
    half_unit = Decimal(5) * (Decimal(10) ** Decimal(-(decimals + 1)))
    return NumericInterval(value - half_unit, value + half_unit)


def midpoint(interval: NumericInterval) -> Decimal:
    return (interval.lower + interval.upper) / Decimal(2)


def _parse_inputs(
    n: str | int,
    lower_bound: str,
    upper_bound: str,
    granularity: str,
) -> tuple[int, Decimal, Decimal, Decimal, bool]:
    try:
        sample_size = int(str(n))
        lower = Decimal(str(lower_bound))
        upper = Decimal(str(upper_bound))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Deterministic math requires numeric n and bounds.") from exc
    exact_sprite_supported = True
    try:
        step = Decimal(str(granularity or "1"))
    except (InvalidOperation, ValueError):
        if _continuous_granularity_label(str(granularity)):
            step = Decimal("1")
            exact_sprite_supported = False
        else:
            raise ValueError("Deterministic math requires numeric granularity or a continuous-range label.") from None
    if sample_size < 2:
        raise ValueError("Deterministic math requires n >= 2.")
    if upper < lower:
        raise ValueError("Upper bound must be greater than lower bound.")
    if upper == lower:
        exact_sprite_supported = False
    if step <= 0:
        raise ValueError("Granularity must be positive.")
    return sample_size, lower, upper, step, exact_sprite_supported


def _continuous_granularity_label(value: str) -> bool:
    normalized = value.strip().lower().replace("-", "_").replace(" ", "_")
    return normalized in {
        "continuous",
        "continuous_range",
        "continuous_observed_range",
        "observed_range",
        "range_only",
    }


def _to_step(value: Decimal, granularity: Decimal) -> int:
    return int((value / granularity).to_integral_value())


@lru_cache(maxsize=64)
def _reachable_states(n: int, lower: int, upper: int) -> list[dict[int, set[int]]]:
    states: list[dict[int, set[int]]] = [{0: {0}}]
    values = list(range(lower, upper + 1))
    for _ in range(n):
        previous = states[-1]
        current: dict[int, set[int]] = {}
        for running_sum, sumsq_values in previous.items():
            for value in values:
                bucket = current.setdefault(running_sum + value, set())
                squared = value * value
                for sumsq in sumsq_values:
                    bucket.add(sumsq + squared)
        states.append(current)
    return states


@lru_cache(maxsize=128)
def _reachable_target_states(
    n: int,
    lower: int,
    upper: int,
    target_lower: int,
    target_upper: int,
) -> dict[int, set[int]]:
    states: dict[int, set[int]] = {0: {0}}
    values = list(range(lower, upper + 1))
    for count in range(n):
        remaining = n - count - 1
        current: dict[int, set[int]] = {}
        for running_sum, sumsq_values in states.items():
            for value in values:
                next_sum = running_sum + value
                if next_sum + remaining * lower > target_upper:
                    continue
                if next_sum + remaining * upper < target_lower:
                    continue
                bucket = current.setdefault(next_sum, set())
                squared = value * value
                for sumsq in sumsq_values:
                    bucket.add(sumsq + squared)
        states = current
        if not states:
            break
    return {
        running_sum: sumsq_values
        for running_sum, sumsq_values in states.items()
        if target_lower <= running_sum <= target_upper
    }


@lru_cache(maxsize=128)
def _reachable_target_bitsets(
    n: int,
    lower: int,
    upper: int,
    target_lower: int,
    target_upper: int,
) -> dict[int, int]:
    states: dict[int, int] = {0: 1}
    values = [(value, value * value) for value in range(lower, upper + 1)]
    for count in range(n):
        remaining = n - count - 1
        current: dict[int, int] = {}
        for running_sum, sumsq_bits in states.items():
            for value, squared in values:
                next_sum = running_sum + value
                if next_sum + remaining * lower > target_upper:
                    continue
                if next_sum + remaining * upper < target_lower:
                    continue
                current[next_sum] = current.get(next_sum, 0) | (sumsq_bits << squared)
        states = current
        if not states:
            break
    return {
        running_sum: sumsq_bits
        for running_sum, sumsq_bits in states.items()
        if target_lower <= running_sum <= target_upper
    }


def _mean_interval_step_bounds(
    mean_text: str,
    *,
    n: int,
    granularity: Decimal,
) -> tuple[int, int]:
    interval = rounding_interval(mean_text)
    lower = (interval.lower * Decimal(n) / granularity).to_integral_value(rounding=ROUND_CEILING)
    upper = (interval.upper * Decimal(n) / granularity).to_integral_value(rounding=ROUND_FLOOR)
    return int(lower), int(upper)


def _sumsq_interval_for_sd(
    *,
    mean_value: Decimal,
    sd_text: str,
    n: int,
    granularity: Decimal,
) -> tuple[int, int]:
    sd_interval = rounding_interval(sd_text)
    sd_lower = max(Decimal("0"), sd_interval.lower)
    sd_upper = max(Decimal("0"), sd_interval.upper)
    lower = ((Decimal(n - 1) * (sd_lower**2)) + (Decimal(n) * (mean_value**2))) / (
        granularity**2
    )
    upper = ((Decimal(n - 1) * (sd_upper**2)) + (Decimal(n) * (mean_value**2))) / (
        granularity**2
    )
    return (
        int(lower.to_integral_value(rounding=ROUND_CEILING)),
        int(upper.to_integral_value(rounding=ROUND_FLOOR)),
    )


def _sample_sd_from_steps(
    *,
    sum_steps: int,
    sumsq: int,
    n: int,
    granularity: Decimal,
) -> Decimal | None:
    mean_value = Decimal(sum_steps) * granularity / Decimal(n)
    numerator = Decimal(sumsq) * (granularity**2) - Decimal(n) * (mean_value**2)
    if numerator < 0:
        return None
    sample_variance = numerator / Decimal(n - 1)
    return Decimal(str(sqrt(float(sample_variance))))


def _has_bit_in_range(bits: int, lower: int, upper: int) -> bool:
    if upper < lower or bits == 0:
        return False
    lower = max(0, lower)
    upper = max(0, upper)
    width = upper - lower + 1
    return bool((bits >> lower) & ((1 << width) - 1))


def _minimum_sample_sd_for_integer_sum(
    *,
    n: int,
    sum_steps: int,
    lower_step: int,
    upper_step: int,
    granularity: Decimal,
) -> Decimal | None:
    base = sum_steps // n
    remainder = sum_steps - (base * n)
    if base < lower_step or base > upper_step:
        return None
    if remainder and base + 1 > upper_step:
        return None
    min_sumsq_steps = ((n - remainder) * (base**2)) + (remainder * ((base + 1) ** 2))
    mean_value = Decimal(sum_steps) * granularity / Decimal(n)
    numerator = Decimal(min_sumsq_steps) * (granularity**2) - Decimal(n) * (mean_value**2)
    if numerator < 0:
        numerator = Decimal("0")
    sample_variance = numerator / Decimal(n - 1)
    return Decimal(str(sqrt(float(sample_variance))))


def _check_binary_sprite(mean_text: str, sd_text: str, *, n: int) -> SpriteResult:
    mean_interval = rounding_interval(mean_text)
    sd_interval = rounding_interval(sd_text)
    mean_attainable = False
    for successes in range(n + 1):
        mean_value = Decimal(successes) / Decimal(n)
        if not mean_interval.contains(mean_value):
            continue
        mean_attainable = True
        variance = Decimal(successes) * ((Decimal("1") - mean_value) ** 2)
        variance += Decimal(n - successes) * (mean_value**2)
        variance /= Decimal(n - 1)
        sd_value = Decimal(str(sqrt(float(variance))))
        if sd_interval.contains(sd_value):
            return SpriteResult(
                True,
                True,
                "At least one bounded binary dataset matches the reported mean and SD.",
            )
    if not mean_attainable:
        return SpriteResult(
            False,
            None,
            "Reported mean is not attainable at the stated n/granularity; mean-only issue is outside SPRITE/impossible-SD scope.",
        )
    return SpriteResult(True, False, "No bounded binary dataset matches the reported mean and SD.")
