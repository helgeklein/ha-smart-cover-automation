"""Forecast-aware temperature evaluation for heat protection.

This module is free of Home Assistant dependencies. It holds the parsed daily
forecast and blends the next days' temperatures into the current day's extrema.
The result is an effective temperature in °C that can be compared directly with
the configured thresholds.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, TypeGuard

from .const import (
    HEAT_PROTECTION_FORECAST_DAY_WEIGHTS,
    HEAT_PROTECTION_FORECAST_HORIZON_DAYS,
    HEAT_PROTECTION_FORECAST_INFLUENCE_MAX,
    HEAT_PROTECTION_FORECAST_MAX_SHARE,
    HEAT_PROTECTION_TEMPERATURE_TOLERANCE,
)


def is_finite_number(value: Any) -> TypeGuard[float]:
    """Return whether a value is a finite int or float (booleans are rejected)."""

    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True, slots=True)
class DailyTemperatureForecast:
    """Forecast temperatures (°C) of one future day with a known daily high."""

    forecast_date: date
    temp_max: float
    temp_min: float | None


@dataclass(frozen=True, slots=True)
class DailyForecastRecord:
    """One parsed daily forecast entry; any field except the date may be missing."""

    forecast_date: date
    temp_max: float | None
    temp_min: float | None
    condition: str | None


@dataclass(frozen=True, slots=True)
class DailyForecastBundle:
    """All dated entries of one daily forecast response.

    Providers may return several entries for the same date, so the entries are
    kept per date in response order.
    """

    entries_by_date: Mapping[date, tuple[DailyForecastRecord, ...]]

    def get_base_day(self, base_date: date) -> DailyForecastRecord | None:
        """Return the first entry for a date, even if some of its fields are missing."""

        entries = self.entries_by_date.get(base_date)
        return entries[0] if entries else None

    def get_future_temperatures(
        self,
        base_date: date,
        horizon_days: int = HEAT_PROTECTION_FORECAST_HORIZON_DAYS,
    ) -> tuple[DailyTemperatureForecast, ...]:
        """Return the temperatures of the days following the base date.

        For each day, the first entry with a daily high is used. Days without such
        an entry are omitted.
        """

        forecasts: list[DailyTemperatureForecast] = []
        for offset in range(1, horizon_days + 1):
            forecast_date = base_date + timedelta(days=offset)
            for entry in self.entries_by_date.get(forecast_date, ()):
                if entry.temp_max is not None:
                    forecasts.append(DailyTemperatureForecast(forecast_date, entry.temp_max, entry.temp_min))
                    break

        return tuple(forecasts)


@dataclass(frozen=True, slots=True)
class HeatProtectionTemperatureAssessment:
    """Result of the heat-protection temperature evaluation.

    Temperatures are in °C. Future temperatures are ordered by day, starting at
    tomorrow, with None for missing values. Applied weights are fractions (0.0..1.0).
    """

    forecast_influence: float
    today_max: float
    today_min: float | None
    future_highs: tuple[float | None, ...]
    future_lows: tuple[float | None, ...]
    forecast_max: float | None
    forecast_min: float | None
    effective_max: float
    effective_min: float | None
    applied_forecast_weight_max: float
    applied_forecast_weight_min: float | None
    meets_daily_max_threshold: bool
    meets_daily_min_threshold: bool | None
    temp_hot: bool


def _average_future_temperatures(future_by_offset: Mapping[int, float]) -> tuple[float | None, float]:
    """Return the recency-weighted average and the total weight of the available days."""

    available_weight = sum(HEAT_PROTECTION_FORECAST_DAY_WEIGHTS[offset - 1] for offset in future_by_offset)
    if not future_by_offset:
        return (None, available_weight)

    weighted_sum = sum(HEAT_PROTECTION_FORECAST_DAY_WEIGHTS[offset - 1] * temp for offset, temp in future_by_offset.items())
    return (weighted_sum / available_weight, available_weight)


def _blend_temperature_series(
    today_temp: float,
    future_by_offset: Mapping[int, float],
    forecast_influence: float,
) -> tuple[float | None, float, float]:
    """Blend one series of daily highs or lows.

    The weights are normalized over today and the available future days, so the
    forecast's share shrinks when future days are missing.

    Args:
        today_temp: Temperature of the base day
        future_by_offset: Future temperatures keyed by day offset (1 = tomorrow)
        forecast_influence: Configured forecast influence in percent

    Returns:
        Tuple of (forecast average, applied forecast share, effective temperature)
    """

    forecast_avg, available_weight = _average_future_temperatures(future_by_offset)
    if forecast_avg is None or forecast_influence <= 0:
        return (forecast_avg, 0.0, today_temp)

    max_forecast_weight = HEAT_PROTECTION_FORECAST_MAX_SHARE * forecast_influence / HEAT_PROTECTION_FORECAST_INFLUENCE_MAX
    today_weight = 1.0 - max_forecast_weight
    future_weight = max_forecast_weight * available_weight / sum(HEAT_PROTECTION_FORECAST_DAY_WEIGHTS)
    applied_share = future_weight / (today_weight + future_weight)

    return (forecast_avg, applied_share, today_temp + applied_share * (forecast_avg - today_temp))


def _meets_temperature_threshold(effective: float, threshold: float) -> bool:
    """Return whether a temperature reaches a threshold, tolerating rounding noise."""

    return effective >= threshold or math.isclose(
        effective,
        threshold,
        rel_tol=0.0,
        abs_tol=HEAT_PROTECTION_TEMPERATURE_TOLERANCE,
    )


def evaluate_heat_protection_temperature(
    base_date: date,
    today_max: float,
    today_min: float | None,
    future_forecasts: tuple[DailyTemperatureForecast, ...],
    forecast_influence: float,
    daily_max_threshold: float,
    daily_min_threshold: float,
) -> HeatProtectionTemperatureAssessment:
    """Evaluate whether a day counts as hot, considering the following days.

    Args:
        base_date: The day being evaluated
        today_max: Daily high of the base day in °C
        today_min: Daily low of the base day in °C, or None if unavailable
        future_forecasts: Forecasts of the following days
        forecast_influence: Configured forecast influence in percent (0..100)
        daily_max_threshold: Threshold for the effective daily high in °C
        daily_min_threshold: Threshold for the effective daily low in °C

    Returns:
        The assessment, including intermediate values for diagnostics
    """

    future_highs: dict[int, float] = {}
    future_lows: dict[int, float] = {}
    seen_offsets: set[int] = set()
    for forecast in future_forecasts:
        offset = (forecast.forecast_date - base_date).days
        if not 1 <= offset <= HEAT_PROTECTION_FORECAST_HORIZON_DAYS or offset in seen_offsets:
            continue
        seen_offsets.add(offset)
        future_highs[offset] = forecast.temp_max
        if forecast.temp_min is not None:
            future_lows[offset] = forecast.temp_min

    forecast_max, applied_weight_max, effective_max = _blend_temperature_series(today_max, future_highs, forecast_influence)
    meets_daily_max_threshold = _meets_temperature_threshold(effective_max, daily_max_threshold)

    forecast_min: float | None
    applied_weight_min: float | None = None
    effective_min: float | None = None
    meets_daily_min_threshold: bool | None = None
    if today_min is None:
        # Don't derive an effective low from future days alone: even a small forecast
        # influence would then give the forecast full weight.
        forecast_min, _ = _average_future_temperatures(future_lows)
    else:
        forecast_min, applied_weight_min, effective_min = _blend_temperature_series(today_min, future_lows, forecast_influence)
        meets_daily_min_threshold = _meets_temperature_threshold(effective_min, daily_min_threshold)

    future_offsets = range(1, HEAT_PROTECTION_FORECAST_HORIZON_DAYS + 1)
    return HeatProtectionTemperatureAssessment(
        forecast_influence=forecast_influence,
        today_max=today_max,
        today_min=today_min,
        future_highs=tuple(future_highs.get(offset) for offset in future_offsets),
        future_lows=tuple(future_lows.get(offset) for offset in future_offsets),
        forecast_max=forecast_max,
        forecast_min=forecast_min,
        effective_max=effective_max,
        effective_min=effective_min,
        applied_forecast_weight_max=applied_weight_max,
        applied_forecast_weight_min=applied_weight_min,
        meets_daily_max_threshold=meets_daily_max_threshold,
        meets_daily_min_threshold=meets_daily_min_threshold,
        # A missing daily low must not disable heat protection
        temp_hot=meets_daily_max_threshold and meets_daily_min_threshold is not False,
    )
