"""Tests for the forecast-aware temperature evaluation of heat protection."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.smart_cover_automation.heat_protection_forecast import (
    DailyForecastBundle,
    DailyForecastRecord,
    DailyTemperatureForecast,
    HeatProtectionTemperatureAssessment,
    evaluate_heat_protection_temperature,
)

BASE_DATE = date(2026, 7, 1)
MAX_THRESHOLD = 24.0
MIN_THRESHOLD = 13.0
WARM_NIGHT = 18.0


def _evaluate(
    highs: list[float],
    influence: float,
    lows: list[float | None] | None = None,
    max_threshold: float = MAX_THRESHOLD,
) -> HeatProtectionTemperatureAssessment:
    """Evaluate consecutive days, beginning with the base day."""

    if lows is None:
        lows = [WARM_NIGHT] * len(highs)
    future = tuple(
        DailyTemperatureForecast(BASE_DATE + timedelta(days=offset), high, low)
        for offset, (high, low) in enumerate(zip(highs, lows, strict=True))
        if offset > 0
    )
    return evaluate_heat_protection_temperature(BASE_DATE, highs[0], lows[0], future, influence, max_threshold, MIN_THRESHOLD)


class TestForecastShare:
    """Test how much weight the forecast gets."""

    @pytest.mark.parametrize("influence,expected", [(0, 0.0), (25, 1 / 6), (50, 1 / 3), (75, 1 / 2), (100, 2 / 3)])
    def test_full_horizon_is_linear(self, influence: int, expected: float) -> None:
        """With all future days available, the share should be proportional to the influence."""

        assert _evaluate([26.0, 20.0, 20.0, 20.0], influence).applied_forecast_weight_max == pytest.approx(expected)

    @pytest.mark.parametrize("influence,expected", [(0, 0.0), (50, 0.20), (100, 0.50)])
    def test_partial_horizon_is_renormalized(self, influence: int, expected: float) -> None:
        """With only tomorrow available, today must not be outweighed."""

        assert _evaluate([26.0, 20.0], influence).applied_forecast_weight_max == pytest.approx(expected)

    def test_day_weights_at_maximum_influence(self) -> None:
        """At 100%, days 0..3 should be weighted 3:3:2:1."""

        result = _evaluate([10.0, 20.0, 30.0, 40.0], 100)

        assert result.forecast_max == pytest.approx((3 * 20 + 2 * 30 + 40) / 6)
        assert result.effective_max == pytest.approx((3 * 10 + 3 * 20 + 2 * 30 + 40) / 9)

    def test_zero_influence_ignores_forecast_but_reports_it(self) -> None:
        """At 0%, the decision should depend on today only while the forecast stays visible."""

        result = _evaluate([26.1, 10.0, 10.0, 10.0], 0)

        assert result.effective_max == 26.1
        assert result.effective_min == WARM_NIGHT
        assert result.forecast_max == 10.0
        assert result.temp_hot is True


class TestThresholdDecision:
    """Test the comparison of effective temperatures with the thresholds."""

    @pytest.mark.parametrize(
        "highs,influence,threshold",
        [
            ([24.0, 24.0], 5, 24.0),
            ([24.1, 24.1, 24.1, 24.1], 80, 24.1),
            ([25.0, 22.0], 75, 24.0),
            ([26.0, 26.0, 18.0], 100, 24.0),
            ([18.4, 40.8], 60, 24.0),
        ],
    )
    def test_exact_boundary_is_hot_despite_rounding(self, highs: list[float], influence: int, threshold: float) -> None:
        """Rounding noise must not push an effective temperature below an inclusive threshold."""

        result = _evaluate(highs, influence, max_threshold=threshold)

        assert result.meets_daily_max_threshold is True
        assert result.temp_hot is True

    @pytest.mark.parametrize("influence", [0, 100])
    def test_just_below_threshold_is_not_hot(self, influence: int) -> None:
        """The rounding tolerance must not affect real temperature differences."""

        result = _evaluate([23.99] * 4, influence)

        assert result.meets_daily_max_threshold is False
        assert result.temp_hot is False

    @pytest.mark.parametrize(
        "highs,lows,influence,expected_hot",
        [
            pytest.param([27.0, 20.0, 19.0, 19.0], None, 0, True, id="isolated-hot-day-without-forecast"),
            pytest.param([27.0, 20.0, 19.0, 19.0], None, 100, False, id="isolated-hot-day"),
            pytest.param([38.0, 20.0, 19.0, 19.0], None, 100, True, id="extreme-spike"),
            pytest.param([28.0, 28.0, 19.0, 18.0], None, 100, True, id="strong-two-day-spell"),
            pytest.param([26.0, 26.0, 18.0, 18.0], None, 100, False, id="narrow-two-day-spell"),
            pytest.param([26.0, 27.0, 28.0, 27.0], None, 100, True, id="sustained-warm-spell"),
            pytest.param([30.0, 30.0, 30.0, 30.0], [14.0, 11.0, 10.0, 10.0], 0, True, id="cold-nights-without-forecast"),
            pytest.param([30.0, 30.0, 30.0, 30.0], [14.0, 11.0, 10.0, 10.0], 100, False, id="cold-nights"),
            pytest.param([22.0, 32.0, 34.0, 33.0], None, 0, False, id="mild-day-before-heatwave-without-forecast"),
            pytest.param([22.0, 32.0, 34.0, 33.0], None, 50, True, id="mild-day-before-heatwave"),
            pytest.param([10.0, 32.0, 34.0, 33.0], None, 50, False, id="cold-day-before-heatwave"),
        ],
    )
    def test_weather_scenarios(self, highs: list[float], lows: list[float | None] | None, influence: int, expected_hot: bool) -> None:
        """The decision should reflect sustained rather than isolated heat."""

        assert _evaluate(highs, influence, lows).temp_hot is expected_hot


class TestMissingData:
    """Test incomplete forecasts."""

    @pytest.mark.parametrize("influence", [5, 50, 100])
    @pytest.mark.parametrize("available_offsets", [(1,), (2,), (3,), (1, 3), (2, 3), (1, 2, 3)])
    def test_effective_temperatures_follow_from_diagnostic_values(self, influence: int, available_offsets: tuple[int, ...]) -> None:
        """Users should be able to derive the effective temperatures from the other sensors."""

        future = tuple(
            DailyTemperatureForecast(BASE_DATE + timedelta(days=offset), 20.0 + 3 * offset, 10.0 + 2 * offset)
            for offset in available_offsets
        )

        result = evaluate_heat_protection_temperature(BASE_DATE, 27.0, 17.0, future, influence, MAX_THRESHOLD, MIN_THRESHOLD)

        weight = result.applied_forecast_weight_max
        assert 0.0 < weight <= 2 / 3
        assert result.applied_forecast_weight_min == weight
        assert result.forecast_max is not None and result.forecast_min is not None
        assert result.effective_max == pytest.approx((1 - weight) * 27.0 + weight * result.forecast_max)
        assert result.effective_min == pytest.approx((1 - weight) * 17.0 + weight * result.forecast_min)

    def test_no_future_days(self) -> None:
        """Without future days, today's temperatures should be used unchanged."""

        result = _evaluate([26.3], 100)

        assert (result.forecast_max, result.applied_forecast_weight_max, result.effective_max) == (None, 0.0, 26.3)
        assert (result.forecast_min, result.applied_forecast_weight_min, result.effective_min) == (None, 0.0, WARM_NIGHT)

    @pytest.mark.parametrize("today_max,expected_hot", [(26.0, True), (20.0, False)])
    def test_missing_low_today_is_not_replaced_by_future_lows(self, today_max: float, expected_hot: bool) -> None:
        """Without today's low, only the high should count, even if future nights are cold."""

        result = _evaluate([today_max] * 4, 5, [None, 5.0, 5.0, 5.0])

        assert result.forecast_min == 5.0
        assert result.effective_min is None
        assert result.applied_forecast_weight_min is None
        assert result.meets_daily_min_threshold is None
        assert result.temp_hot is expected_hot

    def test_highs_and_lows_are_weighted_separately(self) -> None:
        """Days without a low should still count for the high."""

        result = _evaluate([26.0] * 4, 100, [18.0, 14.0, None, None])

        assert result.applied_forecast_weight_max == pytest.approx(2 / 3)
        assert result.applied_forecast_weight_min == pytest.approx(1 / 2)
        assert result.effective_min == pytest.approx(16.0)

    def test_ignores_duplicate_and_out_of_horizon_days(self) -> None:
        """Only the first entry for each of the next three days should count, in any order."""

        future = tuple(
            DailyTemperatureForecast(BASE_DATE + timedelta(days=offset), high, None)
            for offset, high in [(4, 99.0), (2, 22.0), (0, 99.0), (1, 20.0), (-1, 99.0), (1, 99.0)]
        )

        result = evaluate_heat_protection_temperature(BASE_DATE, 26.0, None, future, 100, MAX_THRESHOLD, MIN_THRESHOLD)

        assert result.forecast_max == pytest.approx((3 * 20.0 + 2 * 22.0) / 5)


def test_forecast_bundle_selects_entries_by_date() -> None:
    """The bundle should honor date order, response order, and the horizon."""

    def _record(offset: int, temp_max: float | None) -> DailyForecastRecord:
        return DailyForecastRecord(BASE_DATE + timedelta(days=offset), temp_max, None, None)

    records = {
        4: (_record(4, 24.0),),
        3: (_record(3, 23.0),),
        0: (_record(0, None), _record(0, 20.0)),
        1: (_record(1, None), _record(1, 21.0)),
    }
    bundle = DailyForecastBundle({BASE_DATE + timedelta(days=offset): entries for offset, entries in records.items()})

    assert bundle.get_base_day(BASE_DATE) == _record(0, None)
    assert bundle.get_base_day(BASE_DATE + timedelta(days=2)) is None
    assert [forecast.temp_max for forecast in bundle.get_future_temperatures(BASE_DATE)] == [21.0, 23.0]
    assert [forecast.temp_max for forecast in bundle.get_future_temperatures(BASE_DATE + timedelta(days=1))] == [23.0, 24.0]
