"""Automation engine classes for cover control logic."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from typing import TYPE_CHECKING, Any

from homeassistant.const import SUN_EVENT_SUNRISE, SUN_EVENT_SUNSET
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from . import const
from .config import ResolvedConfig, resolve_effective_blocked_time_range_bounds
from .cover_automation import CoverAutomation, CoverExecutionPlan, PendingTiltAction, SensorData
from .cover_position_history import CoverPositionHistoryManager, _movement_cause_for_legacy_reason_key
from .data import CoordinatorData
from .heat_protection_forecast import (
    DailyForecastBundle,
    DailyForecastRecord,
    DailyTemperatureForecast,
    HeatProtectionTemperatureAssessment,
    evaluate_heat_protection_temperature,
    is_finite_number,
)
from .log import Log
from .movement import AutomationManagedState, MovementDecision

if TYPE_CHECKING:
    from homeassistant.core import State


@dataclass(slots=True)
class WeatherSnapshot:
    """Last successfully resolved weather inputs."""

    temp_max: float | None = None
    temp_min: float | None = None
    weather_condition: str | None = None
    future_forecasts: tuple[DailyTemperatureForecast, ...] = ()
    future_forecasts_date: date | None = None  # The day that future_forecasts was selected for


@dataclass(slots=True)
class CurrentDayTemperatureExtrema:
    """Stored effective forecast extrema for the current local day."""

    forecast_date: date
    temp_max: float
    temp_min: float | None


@dataclass(slots=True)
class DisabledTimeRangeState:
    """Tracks whether the current run is inside the blocked time range."""

    was_active_last_run: bool = False


@dataclass(slots=True)
class ScheduledCoverExecution:
    """Tracks one pending delayed cover execution."""

    schedule_id: int
    execute_at: datetime
    generation: int
    plan_signature: tuple[MovementDecision, bool, int | None]
    task: asyncio.Task[None]


@dataclass(slots=True)
class ScheduledTiltExecution:
    """Tracks one pending tilt command after a cover movement."""

    schedule_id: int
    action_signature: tuple[int, int, str | None, bool, str]
    task: asyncio.Task[None]


class AutomationEngine:
    """Abstracts the complete automation across all covers."""

    #
    # __init__
    #
    def __init__(
        self,
        resolved: ResolvedConfig,
        config: dict[str, Any],
        ha_interface: Any,
        logger: Log,
        on_automation_managed_states_changed: Callable[[dict[str, dict[str, Any]]], None] | None = None,
        on_current_day_temperature_extrema_changed: Callable[[dict[str, Any] | None], None] | None = None,
    ) -> None:
        """Initialize the automation engine.

        Args:
            resolved: Resolved configuration settings
            config: Raw configuration dictionary
            ha_interface: Home Assistant interface for API interactions
            logger: Instance-specific logger with entry_id prefix
        """

        self.resolved = resolved
        self.config = config
        self._cover_pos_history_mgr = CoverPositionHistoryManager(on_automation_managed_states_changed=on_automation_managed_states_changed)
        self._ha_interface = ha_interface
        self._logger = logger
        self._on_current_day_temperature_extrema_changed = on_current_day_temperature_extrema_changed

        # First run tracking
        self._first_run: bool = True  # Track first iteration to suppress startup warnings

        # Evening closure state tracking
        self._evening_covers_closed: bool = False  # Prevent multiple closings within the evening closure window

        # Preserve the last successful weather inputs for temporary offline periods.
        self._weather_snapshot = WeatherSnapshot()
        self._current_day_temperature_extrema: CurrentDayTemperatureExtrema | None = None
        self._disabled_time_range_state = DisabledTimeRangeState()
        self._pending_cover_executions: dict[str, ScheduledCoverExecution] = {}
        self._pending_tilt_executions: dict[str, ScheduledTiltExecution] = {}
        self._last_resolved_config = resolved
        self._last_raw_config = deepcopy(config)
        self._schedule_sequence = 0
        self._run_generation = 0

    def _get_effective_blocked_time_range_bounds(self) -> tuple[dt_time | None, dt_time | None]:
        """Return the effective blocked-time boundaries for the active mode."""

        return resolve_effective_blocked_time_range_bounds(self.resolved, self.config)

    def _get_required_blocked_time_range_bounds(self) -> tuple[dt_time, dt_time] | None:
        """Return effective blocked-time boundaries, or None when unavailable."""

        start_time, end_time = self._get_effective_blocked_time_range_bounds()
        if start_time is None or end_time is None:
            self._logger.debug(
                "Blocked time range external mode active but start/end time is missing or invalid; treating the range as inactive"
            )
            return None

        return (start_time, end_time)

    def export_closed_by_automation_markers(self) -> dict[str, str]:
        """Return automation-closed markers for persistence."""

        return self._cover_pos_history_mgr.export_closed_by_automation_markers()

    def export_automation_managed_states(self) -> dict[str, dict[str, Any]]:
        """Return automation-managed states for persistence."""

        return self._cover_pos_history_mgr.export_automation_managed_states()

    def restore_closed_by_automation_markers(self, markers: Mapping[str, str]) -> None:
        """Restore automation-closed markers from persistent storage."""

        self._cover_pos_history_mgr.restore_closed_by_automation_markers(markers)

    def restore_automation_managed_states(
        self,
        states: Mapping[str, Mapping[str, Any]],
        legacy_markers: Mapping[str, str] | None = None,
    ) -> None:
        """Restore automation-managed states, with best-effort legacy bootstrap."""

        restored_entity_ids = self._cover_pos_history_mgr.restore_automation_managed_states(states)

        if not legacy_markers:
            return

        for entity_id, reason_key in legacy_markers.items():
            if entity_id in restored_entity_ids:
                continue

            automation_mode = _movement_cause_for_legacy_reason_key(reason_key)
            if automation_mode is None:
                continue

            state = self._ha_interface.hass.states.get(entity_id)
            if state is None:
                continue

            raw_position = state.attributes.get("current_position")
            if isinstance(raw_position, int):
                current_position = raw_position
            else:
                if state.state == "open":
                    current_position = const.COVER_POS_FULLY_OPEN
                elif state.state == "closed":
                    current_position = const.COVER_POS_FULLY_CLOSED
                else:
                    continue

            if current_position == const.COVER_POS_FULLY_OPEN:
                continue

            self._cover_pos_history_mgr.set_automation_managed_state(
                entity_id,
                AutomationManagedState(position=current_position, automation_mode=automation_mode),
            )

    def export_current_day_temperature_extrema(self) -> dict[str, Any] | None:
        """Return persisted current-day extrema state, if available."""

        if self._current_day_temperature_extrema is None:
            return None

        return {
            "date": self._current_day_temperature_extrema.forecast_date.isoformat(),
            "temp_max": self._current_day_temperature_extrema.temp_max,
            "temp_min": self._current_day_temperature_extrema.temp_min,
        }

    def restore_current_day_temperature_extrema(self, payload: Mapping[str, Any] | None) -> None:
        """Restore persisted current-day extrema state."""

        if payload is None:
            self._current_day_temperature_extrema = None
            return

        raw_date = payload.get("date")
        raw_temp_max = payload.get("temp_max")
        raw_temp_min = payload.get("temp_min")
        if not isinstance(raw_date, str) or not is_finite_number(raw_temp_max):
            self._current_day_temperature_extrema = None
            return

        try:
            forecast_date = date.fromisoformat(raw_date)
        except ValueError:
            self._current_day_temperature_extrema = None
            return

        self._current_day_temperature_extrema = CurrentDayTemperatureExtrema(
            forecast_date=forecast_date,
            temp_max=float(raw_temp_max),
            # An unusable minimum must not discard a valid maximum
            temp_min=float(raw_temp_min) if is_finite_number(raw_temp_min) else None,
        )

    def cancel_pending_cover_executions(self) -> None:
        """Cancel all queued cover and tilt executions."""

        self._cancel_pending_cover_executions()
        for entity_id in tuple(self._pending_tilt_executions):
            self._cancel_pending_tilt_execution(entity_id, "automation context ended")

    def _cancel_pending_cover_executions(self) -> None:
        """Cancel all queued staggered cover executions."""

        for entity_id in tuple(self._pending_cover_executions):
            self._cancel_pending_cover_execution(entity_id, "automation context ended")

    def _cancel_pending_tilts_for_config_change(self) -> None:
        """Cancel tilt commands queued under a previous automation policy."""

        if self.resolved == self._last_resolved_config and self.config == self._last_raw_config:
            return

        for entity_id in tuple(self._pending_tilt_executions):
            self._cancel_pending_tilt_execution(entity_id, "automation configuration changed")
        self._last_resolved_config = self.resolved
        self._last_raw_config = deepcopy(self.config)

    #
    # run
    #
    async def run(self, cover_states: dict[str, State | None]) -> CoordinatorData:
        """Execute the automation logic for all covers.

        Args:
            cover_states: Dictionary mapping entity IDs to their states

        Returns:
            CoordinatorData with automation results
        """

        # Prepare empty result
        result = CoordinatorData(covers={})

        # Track if this is first run (capture before clearing flag)
        is_first_run = self._first_run
        if self._first_run:
            self._first_run = False

        self._cancel_pending_tilts_for_config_change()

        # Check if covers are configured
        covers = tuple(self.resolved.covers)
        if not covers:
            self.cancel_pending_cover_executions()
            message = "No covers configured; skipping actions"
            self._log_automation_result(message, const.LogSeverity.INFO)
            return result

        # Check if automation is enabled
        if not self.resolved.enabled:
            self.cancel_pending_cover_executions()
            message = "Automation disabled via configuration; skipping actions"
            self._log_automation_result(message, const.LogSeverity.INFO)
            return result

        # Check if any covers are available
        cover_count_available = sum(1 for s in cover_states.values() if s is not None)
        if cover_count_available == 0:
            self.cancel_pending_cover_executions()
            message = "All covers unavailable; skipping actions"
            self._log_automation_result(message, const.LogSeverity.INFO)
            return result

        # Gather sensor data
        sensor_data, message, forecast_bundle = await self._gather_sensor_data(is_first_run)
        if sensor_data is None:
            self.cancel_pending_cover_executions()
            # Critical data unavailable, automation canceled
            # Use DEBUG severity on first run to avoid startup warnings
            severity = const.LogSeverity.DEBUG if is_first_run else const.LogSeverity.WARNING
            self._log_automation_result(message, severity)
            return result
        if message:
            severity = const.LogSeverity.DEBUG if is_first_run else const.LogSeverity.WARNING
            self._log_automation_result(message, severity)

        # Get lock state
        lock_mode = self.resolved.lock_mode
        is_locked = lock_mode != const.LockMode.UNLOCKED

        # Store sensor data and lock state in result
        result.sun_azimuth = sensor_data.sun_azimuth
        result.sun_elevation = sensor_data.sun_elevation
        result.temp_current_max = sensor_data.temp_max
        result.temp_current_min = sensor_data.temp_min
        result.temp_hot = sensor_data.temp_hot
        result.weather_sunny = sensor_data.weather_sunny
        assessment = sensor_data.temperature_assessment
        if assessment is not None:
            result.temp_effective_max = assessment.effective_max
            result.temp_effective_min = assessment.effective_min
            result.temp_forecast_max = assessment.forecast_max
            result.temp_forecast_min = assessment.forecast_min
            result.heat_protection_forecast_weight_max = assessment.applied_forecast_weight_max * const.FRACTION_TO_PERCENT
            if assessment.applied_forecast_weight_min is not None:
                result.heat_protection_forecast_weight_min = assessment.applied_forecast_weight_min * const.FRACTION_TO_PERCENT

        # Log sensor states
        sensor_states = {
            "sun_azimuth": result.sun_azimuth,
            "sun_elevation": result.sun_elevation,
            "temp_current_max": result.temp_current_max,
            "temp_current_min": result.temp_current_min,
            "temp_effective_max": result.temp_effective_max,
            "temp_effective_min": result.temp_effective_min,
            "temp_forecast_max": result.temp_forecast_max,
            "temp_forecast_min": result.temp_forecast_min,
            "heat_protection_forecast_weight_max": result.heat_protection_forecast_weight_max,
            "heat_protection_forecast_weight_min": result.heat_protection_forecast_weight_min,
            "temp_hot": result.temp_hot,
            "weather_sunny": result.weather_sunny,
        }
        self._logger.info(f"Sensor states: {str(sensor_states)}")

        # Log global settings
        blocked_time_range_start, blocked_time_range_end = self._get_effective_blocked_time_range_bounds()
        global_settings = {
            "lock_mode": lock_mode,
            "heat_protection_mode": self.resolved.heat_protection_mode,
            "tilt_control": self.resolved.tilt_control,
            "automatic_reopening_mode": self.resolved.automatic_reopening_mode,
            "daytime_strategy": self.resolved.daytime_strategy,
            "daytime_movement_directions": self.resolved.daytime_movement_directions,
            "covers_min_closure": self.resolved.covers_min_closure,
            "covers_max_closure": self.resolved.covers_max_closure,
            "evening_closure_max_closure": self.resolved.evening_closure_max_closure,
            "covers_min_position_delta": self.resolved.covers_min_position_delta,
            "sun_azimuth_tolerance": self.resolved.sun_azimuth_tolerance,
            "sun_elevation_threshold": self.resolved.sun_elevation_threshold,
            "daily_max_temperature_threshold": self.resolved.daily_max_temperature_threshold,
            "daily_min_temperature_threshold": self.resolved.daily_min_temperature_threshold,
            "heat_protection_forecast_influence": self.resolved.heat_protection_forecast_influence,
            "manual_override_duration": self.resolved.manual_override_duration,
            "automation_disabled_time_range": self.resolved.automation_disabled_time_range,
            "automation_disabled_time_range_mode": self.resolved.automation_disabled_time_range_mode,
            "automation_disabled_time_range_start": (
                blocked_time_range_start.strftime("%H:%M:%S") if blocked_time_range_start is not None else None
            ),
            "automation_disabled_time_range_end": (
                blocked_time_range_end.strftime("%H:%M:%S") if blocked_time_range_end is not None else None
            ),
            "automation_disabled_time_range_pre_close_enabled": self.resolved.automation_disabled_time_range_pre_close_enabled,
            "evening_closure": self.resolved.evening_closure,
            "evening_closure_mode": self.resolved.evening_closure_mode,
            "evening_closure_time": self.resolved.evening_closure_time.strftime("%H:%M:%S"),
            "evening_closure_ignore_manual_override_duration": self.resolved.evening_closure_ignore_manual_override_duration,
            "morning_opening_enabled": self.resolved.morning_opening_enabled,
            "morning_opening_mode": self.resolved.morning_opening_mode,
            "morning_opening_time": self.resolved.morning_opening_time.strftime("%H:%M:%S"),
            "evening_closure_earliest_enabled": self.resolved.evening_closure_earliest_enabled,
            "evening_closure_earliest_time": self.resolved.evening_closure_earliest_time.strftime("%H:%M:%S"),
            "evening_closure_latest_enabled": self.resolved.evening_closure_latest_enabled,
            "evening_closure_latest_time": self.resolved.evening_closure_latest_time.strftime("%H:%M:%S"),
            "morning_opening_earliest_enabled": self.resolved.morning_opening_earliest_enabled,
            "morning_opening_earliest_time": self.resolved.morning_opening_earliest_time.strftime("%H:%M:%S"),
            "morning_opening_latest_enabled": self.resolved.morning_opening_latest_enabled,
            "morning_opening_latest_time": self.resolved.morning_opening_latest_time.strftime("%H:%M:%S"),
            "tilt_mode_day": self.resolved.tilt_mode_day,
            "tilt_mode_night": self.resolved.tilt_mode_night,
            "tilt_set_value_day": self.resolved.tilt_set_value_day,
            "tilt_set_value_night": self.resolved.tilt_set_value_night,
            "tilt_min_change_delta": self.resolved.tilt_min_change_delta,
            "tilt_open_to_cover_open_delay": self.resolved.tilt_open_to_cover_open_delay,
            "cover_movement_to_tilt_delay": self.resolved.cover_movement_to_tilt_delay,
            "tilt_slat_overlap_ratio": self.resolved.tilt_slat_overlap_ratio,
            "cover_movement_stagger_delay": self.resolved.cover_movement_stagger_delay,
        }
        self._logger.info(f"Global settings: {str(global_settings)}")

        # Log lock state if active
        if is_locked:
            self._logger.warning(f"Cover lock active: {lock_mode}")

        in_disabled_period, period_string = self._in_time_period_automation_disabled()
        blocked_time_range_started = in_disabled_period and not is_first_run and not self._disabled_time_range_state.was_active_last_run
        startup_pre_close_window_active = is_first_run and self._is_in_blocked_time_range_pre_close_window()
        self._disabled_time_range_state.was_active_last_run = in_disabled_period

        if in_disabled_period:
            self.cancel_pending_cover_executions()

            if (
                blocked_time_range_started or startup_pre_close_window_active
            ) and self.resolved.automation_disabled_time_range_pre_close_enabled:
                message = await self._run_blocked_time_range_pre_close(cover_states, result, forecast_bundle)
                self._log_automation_result(message, const.LogSeverity.INFO)
                return result

            message = f"Automation is disabled for the current time period ({period_string}). Skipping actions"
            self._log_automation_result(message, const.LogSeverity.DEBUG)
            return result

        success, message, severity = self._check_global_conditions()
        if not success:
            self.cancel_pending_cover_executions()
            self._log_automation_result(message, severity)
            return result

        await self._process_covers(covers, cover_states, sensor_data, result)

        return result

    async def _process_covers(
        self,
        covers: tuple[str, ...],
        cover_states: dict[str, State | None],
        sensor_data: SensorData,
        result: CoordinatorData,
    ) -> None:
        """Process one sensor snapshot across all configured covers."""

        stagger_delay = max(0, self.resolved.cover_movement_stagger_delay)
        if stagger_delay <= 0:
            self._cancel_pending_cover_executions()

        self._run_generation += 1
        run_generation = self._run_generation
        actionable_index = 0

        for entity_id in covers:
            state = cover_states.get(entity_id)
            cover_automation = CoverAutomation(
                entity_id=entity_id,
                resolved=self.resolved,
                config=self.config,
                cover_pos_history_mgr=self._cover_pos_history_mgr,
                ha_interface=self._ha_interface,
                logger=self._logger,
                defer_tilt_handler=self._schedule_pending_tilt_execution,
                cancel_pending_tilt_handler=self._cancel_pending_tilt_execution,
                pending_tilt_matches_handler=self._has_matching_pending_tilt_execution,
            )

            if stagger_delay <= 0:
                result.covers[entity_id] = await cover_automation.process(state, sensor_data)
                continue

            cover_attrs, plan, _ownership_debug_snapshot = await cover_automation.evaluate(state, sensor_data)
            result.covers[entity_id] = cover_attrs

            if plan is None:
                self._cancel_pending_cover_execution(entity_id, "no queued action remains valid")
                continue

            if actionable_index == 0:
                self._cancel_pending_cover_execution(entity_id, "replaced by immediate execution")
                result.covers[entity_id] = await cover_automation.execute_plan(plan)
            else:
                execute_at = dt_util.utcnow() + timedelta(seconds=actionable_index * stagger_delay)
                self._schedule_pending_cover_execution(entity_id, cover_automation, plan, execute_at, run_generation)

            actionable_index += 1

        self._cancel_pending_cover_executions_for_removed_covers(covers)

    async def _run_blocked_time_range_pre_close(
        self,
        cover_states: dict[str, State | None],
        result: CoordinatorData,
        forecast_bundle: DailyForecastBundle | None,
    ) -> str:
        """Run the forecast-driven pre-close at blocked-time start."""

        pre_close_sensor_data, message = await self._build_blocked_time_range_pre_close_sensor_data(forecast_bundle)
        if pre_close_sensor_data is None:
            return message

        if not self._is_pre_close_heat_protection_active(pre_close_sensor_data):
            if self.resolved.heat_protection_mode == const.HeatProtectionMode.OFF:
                self._logger.debug("Pre-closure skipped because heat protection mode is off...")
                return "Blocked time range started; skipping pre-close because heat protection mode is off"

            self._logger.debug("Pre-closure weather conditions not met, skipping...")
            return "Blocked time range started; skipping pre-close because the next morning is not forecast to be both hot and sunny"

        self._logger.debug("Pre-closure weather conditions met, activating...")
        await self._process_covers(tuple(self.resolved.covers), cover_states, pre_close_sensor_data, result)
        return "Blocked time range started; ran forecast-based pre-close evaluation for next-morning heat protection"

    def _is_pre_close_heat_protection_active(self, sensor_data: SensorData) -> bool:
        """Return whether pre-close should evaluate covers for the selected heat mode."""

        if self.resolved.heat_protection_mode == const.HeatProtectionMode.OFF:
            return False

        if self.resolved.heat_protection_mode in (
            const.HeatProtectionMode.FORCED_SUNNY_WINDOWS,
            const.HeatProtectionMode.FORCED_ALL_WINDOWS,
        ):
            return True

        return sensor_data.temp_hot is True and sensor_data.weather_sunny is True

    async def _build_blocked_time_range_pre_close_sensor_data(
        self, forecast_bundle: DailyForecastBundle | None
    ) -> tuple[SensorData | None, str]:
        """Build the forecast-only sensor snapshot used for blocked-time pre-close.

        Args:
            forecast_bundle: The forecast fetched earlier in this run, or None if that failed.
                             It isn't fetched again here.

        Returns:
            Tuple of (SensorData object or None if sun data is unavailable, message)
        """

        target_datetime = self._get_blocked_time_range_end_datetime(dt_util.now())
        target_date = dt_util.as_local(target_datetime).date()

        try:
            sun_samples = self._ha_interface.get_sun_samples_from_sunrise_until(target_datetime)
        except Exception as err:
            self._logger.error("Unexpected error getting future sun data: %s", err)
            return (None, f"Blocked time range started; pre-close skipped because future sun data is unavailable: {err}")

        sun_azimuth, sun_elevation = sun_samples[-1]

        weather_messages: list[str] = []

        temp_max: float | None = None
        temp_min: float | None = None
        weather_condition: str | None = None

        target_record = forecast_bundle.get_base_day(target_date) if forecast_bundle is not None else None
        if target_record is not None:
            temp_max = target_record.temp_max
            temp_min = target_record.temp_min
            weather_condition = target_record.condition

        if temp_max is None:
            weather_messages.append("Forecast temperature unavailable for the next blocked-time exit")
        if weather_condition is None:
            weather_messages.append("Forecast sunshine state unavailable for the next blocked-time exit")

        if forecast_bundle is not None:
            self._log_missing_pre_close_forecast_fields(target_date, target_record)

        assessment: HeatProtectionTemperatureAssessment | None = None
        if forecast_bundle is not None and temp_max is not None:
            assessment = self._evaluate_temperature(target_date, temp_max, temp_min, forecast_bundle.get_future_temperatures(target_date))
        temp_hot = assessment.temp_hot if assessment is not None else None

        weather_sunny = weather_condition.lower() in const.WEATHER_SUNNY_CONDITIONS if isinstance(weather_condition, str) else None
        temp_state = "hot" if temp_hot is True else "not hot" if temp_hot is False else "unknown"
        sunny_state = "sunny" if weather_sunny is True else "not sunny" if weather_sunny is False else "unknown"
        self._logger.debug(
            "Next day weather temperature state for pre-closure: %s (daily_max=%s, daily_min=%s, max_threshold_met=%s, min_threshold_met=%s)",
            temp_state,
            temp_max,
            temp_min,
            assessment.meets_daily_max_threshold if assessment is not None else None,
            assessment.meets_daily_min_threshold if assessment is not None else None,
        )
        self._log_temperature_assessment("pre-closure", assessment)
        self._logger.debug("Next day weather condition used for pre-closure: %s", sunny_state)
        message = "; ".join(dict.fromkeys(weather_messages))

        return (
            SensorData(
                sun_azimuth=sun_azimuth,
                sun_elevation=sun_elevation,
                temp_max=temp_max,
                temp_min=temp_min,
                temp_hot=temp_hot,
                weather_condition=weather_condition,
                weather_sunny=weather_sunny,
                evening_closure=False,
                post_evening_closure=False,
                ignore_weather_external_controls=True,
                sun_samples=sun_samples,
                pre_closing=True,
                temperature_assessment=assessment,
            ),
            message,
        )

    def _get_blocked_time_range_end_datetime(self, reference_datetime: datetime) -> datetime:
        """Return the datetime when the current blocked interval ends."""

        bounds = self._get_required_blocked_time_range_bounds()
        if bounds is None:
            raise ValueError("Blocked time range boundaries are unavailable")

        period_start, period_end = bounds
        end_date = reference_datetime.date()
        if period_start >= period_end:
            end_date += timedelta(days=1)

        return self._get_local_datetime_for_date(end_date, period_end)

    def _get_blocked_time_range_start_datetime(self, reference_datetime: datetime) -> datetime:
        """Return the datetime when the current blocked interval started."""

        bounds = self._get_required_blocked_time_range_bounds()
        if bounds is None:
            raise ValueError("Blocked time range boundaries are unavailable")

        period_start, period_end = bounds
        start_date = reference_datetime.date()
        if period_start >= period_end:
            if reference_datetime.time() < period_end:
                start_date -= timedelta(days=1)

        return self._get_local_datetime_for_date(start_date, period_start)

    def _is_in_blocked_time_range_pre_close_window(self) -> bool:
        """Return whether startup is still close enough to blocked-range start to run pre-close."""

        in_disabled_period, _ = self._in_time_period_automation_disabled()
        if not in_disabled_period:
            return False

        now = dt_util.now()
        window_start = self._get_blocked_time_range_start_datetime(now)
        window_end = window_start + timedelta(minutes=const.SUNSET_CLOSING_WINDOW_MINUTES)
        return window_start <= now < window_end

    def _schedule_pending_cover_execution(
        self,
        entity_id: str,
        cover_automation: CoverAutomation,
        plan: CoverExecutionPlan,
        execute_at: datetime,
        generation: int,
    ) -> None:
        """Schedule or update one delayed cover execution."""

        existing = self._pending_cover_executions.get(entity_id)
        if existing is not None and existing.plan_signature == plan.signature and existing.execute_at <= execute_at:
            return

        if existing is not None:
            self._cancel_pending_cover_execution(entity_id, "superseded by a newer cover plan")

        delay_seconds = max(0.0, (execute_at - dt_util.utcnow()).total_seconds())
        self._schedule_sequence += 1
        schedule_id = self._schedule_sequence
        task = asyncio.create_task(self._run_pending_cover_execution(entity_id, schedule_id, cover_automation, plan, delay_seconds))
        self._pending_cover_executions[entity_id] = ScheduledCoverExecution(
            schedule_id=schedule_id,
            execute_at=execute_at,
            generation=generation,
            plan_signature=plan.signature,
            task=task,
        )
        self._logger.info("[%s] Queued cover execution in %.0f s", entity_id, delay_seconds)

    async def _run_pending_cover_execution(
        self,
        entity_id: str,
        schedule_id: int,
        cover_automation: CoverAutomation,
        plan: CoverExecutionPlan,
        delay_seconds: float,
    ) -> None:
        """Run one delayed cover execution if it is still the active queued job."""

        try:
            await asyncio.sleep(delay_seconds)
        except asyncio.CancelledError:
            return

        scheduled = self._pending_cover_executions.get(entity_id)
        if scheduled is None or scheduled.schedule_id != schedule_id:
            return

        self._pending_cover_executions.pop(entity_id, None)
        try:
            await cover_automation.execute_plan(plan)
        except Exception as err:
            self._logger.error("[%s] Failed queued cover execution: %s", entity_id, err)

    def _cancel_pending_cover_execution(self, entity_id: str, reason: str) -> None:
        """Cancel one queued cover execution if it exists."""

        scheduled = self._pending_cover_executions.pop(entity_id, None)
        if scheduled is None:
            return

        scheduled.task.cancel()
        self._logger.debug("[%s] Cancelled queued cover execution: %s", entity_id, reason)

    def _schedule_pending_tilt_execution(self, cover_automation: CoverAutomation, action: PendingTiltAction) -> None:
        """Schedule a tilt command after a configured cover-movement delay."""

        existing = self._pending_tilt_executions.get(cover_automation.entity_id)
        if existing is not None and existing.action_signature == action.signature:
            return
        if existing is not None:
            self._cancel_pending_tilt_execution(cover_automation.entity_id, "superseded by a newer tilt action")

        delay_seconds = max(0, self.resolved.cover_movement_to_tilt_delay)
        self._schedule_sequence += 1
        schedule_id = self._schedule_sequence
        task = asyncio.create_task(
            self._run_pending_tilt_execution(cover_automation.entity_id, schedule_id, cover_automation, action, delay_seconds)
        )
        self._pending_tilt_executions[cover_automation.entity_id] = ScheduledTiltExecution(
            schedule_id=schedule_id,
            action_signature=action.signature,
            task=task,
        )
        self._logger.info("[%s] Queued tilt command in %s s", cover_automation.entity_id, delay_seconds)

    def _has_matching_pending_tilt_execution(self, entity_id: str, action: PendingTiltAction) -> bool:
        """Return whether an equivalent tilt command is already queued."""

        scheduled = self._pending_tilt_executions.get(entity_id)
        return scheduled is not None and scheduled.action_signature == action.signature

    async def _run_pending_tilt_execution(
        self,
        entity_id: str,
        schedule_id: int,
        cover_automation: CoverAutomation,
        action: PendingTiltAction,
        delay_seconds: int,
    ) -> None:
        """Execute a queued tilt command if it is still current."""

        try:
            await asyncio.sleep(delay_seconds)
        except asyncio.CancelledError:
            return

        scheduled = self._pending_tilt_executions.get(entity_id)
        if scheduled is None or scheduled.schedule_id != schedule_id:
            return

        self._pending_tilt_executions.pop(entity_id, None)
        await cover_automation.execute_pending_tilt(action)

    def _cancel_pending_tilt_execution(self, entity_id: str, reason: str) -> None:
        """Cancel one pending tilt command if it exists."""

        scheduled = self._pending_tilt_executions.pop(entity_id, None)
        if scheduled is None:
            return

        scheduled.task.cancel()
        self._logger.debug("[%s] Cancelled queued tilt command: %s", entity_id, reason)

    def _cancel_pending_cover_executions_for_removed_covers(self, configured_covers: tuple[str, ...]) -> None:
        """Cancel queued executions that belong to covers no longer configured."""

        configured_cover_ids = set(configured_covers)
        for entity_id in tuple(self._pending_cover_executions):
            if entity_id not in configured_cover_ids:
                self._cancel_pending_cover_execution(entity_id, "cover no longer configured")
        for entity_id in tuple(self._pending_tilt_executions):
            if entity_id not in configured_cover_ids:
                self._cancel_pending_tilt_execution(entity_id, "cover no longer configured")

    #
    # _gather_sensor_data
    #
    async def _gather_sensor_data(self, is_first_run: bool = False) -> tuple[SensorData | None, str, DailyForecastBundle | None]:
        """Gather all sensor data needed for automation.

        Args:
            is_first_run: True if this is the first iteration after startup

        Returns:
            Tuple of (SensorData object or None if unavailable, error message if failed,
            forecast fetched in this run or None if unavailable)
        """
        from .coordinator import SunSensorNotFoundError
        from .ha_interface import InvalidSensorReadingError, WeatherEntityNotFoundError

        # Get sun data
        try:
            sun_azimuth, sun_elevation = self._ha_interface.get_sun_data()
        except SunSensorNotFoundError:
            # SunSensorNotFoundError should propagate as it's critical
            raise
        except InvalidSensorReadingError as err:
            # InvalidSensorReadingError means sun data temporarily unavailable
            return (None, str(err), None)
        except Exception as err:
            # Unexpected error - log and treat as temporary unavailability
            self._logger.error(f"Unexpected error getting sun data: {err}")
            return (None, f"Unexpected error getting sun data: {err}", None)

        weather_messages: list[str] = []

        current_day = dt_util.as_local(dt_util.now()).date()
        self._clear_expired_current_day_temperature_extrema(current_day)

        temp_max = self._current_day_temperature_extrema.temp_max if self._current_day_temperature_extrema is not None else None
        temp_min = self._current_day_temperature_extrema.temp_min if self._current_day_temperature_extrema is not None else None
        if temp_max is None:
            temp_max = self._weather_snapshot.temp_max
        if temp_min is None:
            temp_min = self._weather_snapshot.temp_min

        forecast_bundle: DailyForecastBundle | None = None
        unexpected_forecast_error = False
        try:
            forecast_bundle = await self._ha_interface.get_daily_forecast_bundle(self.resolved.weather_entity_id)
        except (InvalidSensorReadingError, WeatherEntityNotFoundError) as err:
            self._logger.debug("Weather forecast unavailable: %s", err)
        except Exception as err:
            self._logger.error(f"Unexpected error getting weather forecast data: {err}")
            unexpected_forecast_error = True

        current_day_forecast_available = False
        if forecast_bundle is not None:
            today_record = forecast_bundle.get_base_day(current_day)
            if today_record is not None and today_record.temp_max is not None:
                current_day_forecast_available = True
                if today_record.temp_min is None:
                    self._log_missing_forecast_minimum(current_day)
                temp_max, temp_min = self._set_current_day_temperature_extrema(current_day, today_record.temp_max, today_record.temp_min)
                self._weather_snapshot.temp_max = temp_max
                self._weather_snapshot.temp_min = temp_min
            else:
                self._log_missing_forecast_maximum(current_day)

            # Unlike the current day's extrema, future days follow the latest forecast. However, a response
            # without any relevant temperatures (e.g., only past days) must not discard the earlier forecast.
            future_forecasts = forecast_bundle.get_future_temperatures(current_day)
            if future_forecasts or current_day_forecast_available:
                self._weather_snapshot.future_forecasts = future_forecasts
                self._weather_snapshot.future_forecasts_date = current_day

        if not current_day_forecast_available:
            if unexpected_forecast_error:
                if temp_max is not None:
                    weather_messages.append(
                        "Weather forecast unavailable due to an unexpected error, continuing with last known forecast temperatures"
                    )
                else:
                    weather_messages.append("Weather forecast unavailable due to an unexpected error")
            elif temp_max is not None:
                weather_messages.append("Weather forecast unavailable, continuing with last known forecast temperatures")
            else:
                weather_messages.append("Weather forecast unavailable, skipping weather-dependent actions that require forecast data")

        weather_condition = self._weather_snapshot.weather_condition
        condition_available = weather_condition is not None

        try:
            weather_condition = self._ha_interface.get_weather_condition(self.resolved.weather_entity_id)
            self._weather_snapshot.weather_condition = weather_condition
            condition_available = True
        except InvalidSensorReadingError, WeatherEntityNotFoundError:
            if condition_available:
                weather_messages.append("Weather condition unavailable, continuing with last known weather condition")
            else:
                weather_messages.append("Weather condition unavailable, skipping weather-dependent actions that require sunshine state")
        except Exception as err:
            self._logger.error(f"Unexpected error getting weather condition: {err}")
            if condition_available:
                weather_messages.append(
                    "Weather condition unavailable due to an unexpected error, continuing with last known weather condition"
                )
            else:
                weather_messages.append("Weather condition unavailable due to an unexpected error")

        # Calculate derived values
        temp_hot: bool | None = None
        hot_source = "unavailable"
        assessment: HeatProtectionTemperatureAssessment | None = None
        if temp_max is not None:
            # If the forecast is unavailable or unusable, the snapshot still holds the future days fetched earlier today, if any
            assessment = self._evaluate_temperature(current_day, temp_max, temp_min, self._weather_snapshot.future_forecasts)
            temp_hot = assessment.temp_hot
            hot_source = "forecast thresholds" if temp_min is not None else "forecast daily max threshold"

        weather_hot_external_control = self.config.get(const.SWITCH_KEY_WEATHER_HOT_EXTERNAL_CONTROL)
        if weather_hot_external_control is not None:
            temp_hot = bool(weather_hot_external_control)
            hot_source = "external control"

        # Check for weather sunny external control override
        weather_sunny_external_control = self.config.get(const.SWITCH_KEY_WEATHER_SUNNY_EXTERNAL_CONTROL)
        weather_sunny: bool | None = None
        sunny_source = "unavailable"
        if weather_sunny_external_control is not None:
            # External control is enabled - use its boolean value to determine sunny state
            weather_sunny = bool(weather_sunny_external_control)
            sunny_source = "external control"
        elif condition_available and weather_condition is not None:
            # External control disabled - determine sunny state based on weather condition
            weather_sunny = weather_condition.lower() in const.WEATHER_SUNNY_CONDITIONS
            sunny_source = "weather entity"
        message = "; ".join(dict.fromkeys(weather_messages))
        self._logger.debug(
            "Current weather temperature state: %s (source: %s, daily_max=%s, daily_min=%s, max_threshold_met=%s, min_threshold_met=%s)",
            "hot" if temp_hot is True else "not hot" if temp_hot is False else "unknown",
            hot_source,
            temp_max,
            temp_min,
            assessment.meets_daily_max_threshold if assessment is not None else None,
            assessment.meets_daily_min_threshold if assessment is not None else None,
        )
        self._log_temperature_assessment("current day", assessment)
        self._logger.debug(
            "Current weather condition: %s (source: %s)",
            "sunny" if weather_sunny is True else "not sunny" if weather_sunny is False else "unknown",
            sunny_source,
        )

        # Check for evening closure and handle delayed cover closing
        evening_closure = self._check_evening_closure()

        # Compute post-evening-closure flag for the opening block.
        # The cover logic applies it only to evening-closure covers.
        post_evening_closure = self._compute_post_evening_closure()
        pre_sunrise_morning_opening = not post_evening_closure and self._is_pre_sunrise_morning_opening_active()
        has_valid_external_evening_closure_time = self.resolved.evening_closure_mode != const.EveningClosureMode.EXTERNAL or (
            self._get_valid_external_time(const.TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME) is not None
        )
        has_valid_external_morning_opening_time = self.resolved.morning_opening_mode != const.MorningOpeningMode.EXTERNAL or (
            self._get_valid_external_time(const.TIME_KEY_MORNING_OPENING_EXTERNAL_TIME) is not None
        )

        return (
            SensorData(
                sun_azimuth=sun_azimuth,
                sun_elevation=sun_elevation,
                temp_max=temp_max,
                temp_min=temp_min,
                temp_hot=temp_hot,
                weather_condition=weather_condition,
                weather_sunny=weather_sunny,
                evening_closure=evening_closure,
                post_evening_closure=post_evening_closure,
                pre_sunrise_morning_opening=pre_sunrise_morning_opening,
                has_valid_external_evening_closure_time=has_valid_external_evening_closure_time,
                has_valid_external_morning_opening_time=has_valid_external_morning_opening_time,
                temperature_assessment=assessment,
            ),
            message,
            forecast_bundle,
        )

    def _evaluate_temperature(
        self,
        base_date: date,
        temp_max: float,
        temp_min: float | None,
        future_forecasts: tuple[DailyTemperatureForecast, ...],
    ) -> HeatProtectionTemperatureAssessment:
        """Evaluate one day's temperatures against the configured heat protection settings."""

        return evaluate_heat_protection_temperature(
            base_date=base_date,
            today_max=temp_max,
            today_min=temp_min,
            future_forecasts=future_forecasts,
            forecast_influence=self.resolved.heat_protection_forecast_influence,
            daily_max_threshold=self.resolved.daily_max_temperature_threshold,
            daily_min_threshold=self.resolved.daily_min_temperature_threshold,
        )

    def _log_temperature_assessment(self, context: str, assessment: HeatProtectionTemperatureAssessment | None) -> None:
        """Log the intermediate values of a temperature evaluation."""

        if assessment is None:
            return

        self._logger.debug(
            "Forecast-aware temperatures for %s: influence=%s%%, effective_max=%s, effective_min=%s, forecast_max=%s, forecast_min=%s, "
            "applied_forecast_weight_max=%s, applied_forecast_weight_min=%s",
            context,
            self.resolved.heat_protection_forecast_influence,
            assessment.effective_max,
            assessment.effective_min,
            assessment.forecast_max,
            assessment.forecast_min,
            assessment.applied_forecast_weight_max,
            assessment.applied_forecast_weight_min,
        )

    def _log_missing_forecast_maximum(self, forecast_date: date) -> None:
        """Warn that the forecast has no daily high for a required day."""

        self._logger.warning(
            "Could not extract forecast maximum temperature from %s for %s",
            self.resolved.weather_entity_id,
            forecast_date.isoformat(),
        )

    def _log_missing_forecast_minimum(self, forecast_date: date) -> None:
        """Warn that the forecast has no daily low for a required day."""

        self._logger.warning(
            "Could not extract forecast minimum temperature from %s for %s. Continuing with daily max only.",
            self.resolved.weather_entity_id,
            forecast_date.isoformat(),
        )

    def _log_missing_pre_close_forecast_fields(self, target_date: date, target_record: DailyForecastRecord | None) -> None:
        """Warn about forecast data that pre-close needs but the provider didn't return."""

        if target_record is None:
            self._logger.warning("Could not find weather forecast from %s for %s", self.resolved.weather_entity_id, target_date.isoformat())
            return

        if target_record.temp_max is None:
            self._log_missing_forecast_maximum(target_date)
        if target_record.temp_min is None:
            self._log_missing_forecast_minimum(target_date)
        if target_record.condition is None:
            self._logger.warning(
                "Could not extract forecast condition from %s for %s", self.resolved.weather_entity_id, target_date.isoformat()
            )

    def _clear_expired_current_day_temperature_extrema(self, current_day: date) -> None:
        """Drop day-specific extrema and future forecasts when the local date rolls over."""

        # The future forecasts carry their own date because they may be available without current-day extrema
        if self._weather_snapshot.future_forecasts_date not in (None, current_day):
            self._weather_snapshot.future_forecasts = ()
            self._weather_snapshot.future_forecasts_date = None

        if self._current_day_temperature_extrema is None:
            return

        if self._current_day_temperature_extrema.forecast_date == current_day:
            return

        self._current_day_temperature_extrema = None
        self._weather_snapshot.temp_max = None
        self._weather_snapshot.temp_min = None
        if self._on_current_day_temperature_extrema_changed is not None:
            self._on_current_day_temperature_extrema_changed(None)

    def _set_current_day_temperature_extrema(
        self, current_day: date, temp_max: float, temp_min: float | None
    ) -> tuple[float, float | None]:
        """Store the effective daily extrema for the current day and return them."""

        effective_temp_max = temp_max
        effective_temp_min = temp_min
        if self._current_day_temperature_extrema is not None and self._current_day_temperature_extrema.forecast_date == current_day:
            effective_temp_max = max(self._current_day_temperature_extrema.temp_max, temp_max)
            if self._current_day_temperature_extrema.temp_min is not None:
                if effective_temp_min is None:
                    effective_temp_min = self._current_day_temperature_extrema.temp_min
                else:
                    effective_temp_min = min(self._current_day_temperature_extrema.temp_min, effective_temp_min)

        new_state = CurrentDayTemperatureExtrema(
            forecast_date=current_day,
            temp_max=effective_temp_max,
            temp_min=effective_temp_min,
        )
        if self._current_day_temperature_extrema == new_state:
            return (effective_temp_max, effective_temp_min)

        self._current_day_temperature_extrema = new_state
        if self._on_current_day_temperature_extrema_changed is not None:
            self._on_current_day_temperature_extrema_changed(self.export_current_day_temperature_extrema())
        return (effective_temp_max, effective_temp_min)

    #
    # _get_local_datetime_for_date
    #
    def _get_local_datetime_for_date(self, target_date: date, target_time: dt_time) -> datetime:
        """Return the UTC instant of a local date/time pair.

        The local time is resolved with a stable policy so the result doesn't depend on the
        current time: ambiguous times (DST rollback) resolve to their first occurrence
        (fold=0). The result is returned in UTC so that comparisons with other aware
        datetimes compare instants; comparing two datetimes of the same zone would compare
        wall-clock times instead and ignore the DST fold.
        """

        local = datetime.combine(
            target_date, target_time.replace(microsecond=0, tzinfo=None, fold=0), tzinfo=dt_util.get_default_time_zone()
        )
        return dt_util.as_utc(local)

    def _get_valid_external_time(self, config_key: str) -> dt_time | None:
        """Return a validated external time value from configuration, if present."""

        external_time_raw = self.config.get(config_key)
        if external_time_raw in (None, ""):
            return None

        try:
            from .config import _Converters

            return _Converters.to_time(external_time_raw)
        except AttributeError, TypeError, ValueError:
            return None

    #
    # _get_evening_closure_time_for_date
    #
    def _get_evening_closure_time_for_date(self, target_date: date) -> datetime | None:
        """Calculate the evening closure time for one local date.

        Returns:
            The evening closure datetime for the requested date, or None if it cannot be
            determined (e.g. sunset data unavailable).
        """

        mode = self.resolved.evening_closure_mode

        if mode == const.EveningClosureMode.FIXED_TIME:
            closing_time = self.resolved.evening_closure_time
            return self._get_local_datetime_for_date(target_date, closing_time)

        if mode == const.EveningClosureMode.EXTERNAL:
            resolved_time = self._get_valid_external_time(const.TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME)
            if resolved_time is None:
                return None

            return self._get_local_datetime_for_date(target_date, resolved_time)

        # Relative sunset modes: sunset +/- configured delay
        sunset_time = get_astral_event_date(self._ha_interface.hass, SUN_EVENT_SUNSET, target_date)
        if sunset_time is None:
            self._logger.debug("Could not determine sunset time for %s", target_date.isoformat())
            return None

        delay_time = self.resolved.evening_closure_time
        delay_seconds = delay_time.hour * 3600 + delay_time.minute * 60 + delay_time.second
        delay = timedelta(seconds=delay_seconds)
        if mode == const.EveningClosureMode.BEFORE_SUNSET:
            closing_datetime = sunset_time - delay
        else:
            closing_datetime = sunset_time + delay

        earliest = None
        if self.resolved.evening_closure_earliest_enabled:
            earliest = self._get_local_datetime_for_date(target_date, self.resolved.evening_closure_earliest_time)
        latest = None
        if self.resolved.evening_closure_latest_enabled:
            latest_time = self.resolved.evening_closure_latest_time
            # Midnight (00:00) means the end of the evening, not the start of the sunset's date
            latest_date = target_date + timedelta(days=1) if latest_time == dt_time.min else target_date
            latest = self._get_local_datetime_for_date(latest_date, latest_time)

        return self._limit_to_time_window(closing_datetime, earliest=earliest, latest=latest)

    #
    # _limit_to_time_window
    #
    @staticmethod
    def _limit_to_time_window(
        value: datetime,
        *,
        earliest: datetime | None,
        latest: datetime | None,
    ) -> datetime:
        """Limit a sun-relative datetime to an optional earliest and latest datetime.

        The latest time is applied last, so it takes precedence if the earliest
        time is configured later than the latest time.

        Args:
            value: Calculated sun-relative datetime.
            earliest: Earliest datetime, or None for no lower limit.
            latest: Latest datetime, or None for no upper limit.

        Returns:
            The limited datetime.
        """

        if earliest is not None:
            value = max(value, earliest)
        if latest is not None:
            value = min(value, latest)
        return value

    #
    # _get_morning_opening_time_for_date
    #
    def _get_morning_opening_time_for_date(self, target_date: date) -> datetime | None:
        """Calculate the morning opening time for one local date."""

        mode = self.resolved.morning_opening_mode

        if mode == const.MorningOpeningMode.FIXED_TIME:
            return self._get_local_datetime_for_date(target_date, self.resolved.morning_opening_time)

        if mode == const.MorningOpeningMode.EXTERNAL:
            resolved_time = self._get_valid_external_time(const.TIME_KEY_MORNING_OPENING_EXTERNAL_TIME)
            if resolved_time is None:
                return None

            return self._get_local_datetime_for_date(target_date, resolved_time)

        sunrise_time = get_astral_event_date(self._ha_interface.hass, SUN_EVENT_SUNRISE, target_date)
        if sunrise_time is None:
            self._logger.debug("Could not determine sunrise time for %s", target_date.isoformat())
            return None

        delay_time = self.resolved.morning_opening_time
        delay_seconds = delay_time.hour * 3600 + delay_time.minute * 60 + delay_time.second
        delay = timedelta(seconds=delay_seconds)
        if mode == const.MorningOpeningMode.BEFORE_SUNRISE:
            opening_datetime = max(sunrise_time - delay, self._get_local_datetime_for_date(target_date, dt_time.min))
        else:
            opening_datetime = sunrise_time + delay

        earliest = None
        if self.resolved.morning_opening_earliest_enabled:
            earliest = self._get_local_datetime_for_date(target_date, self.resolved.morning_opening_earliest_time)
        latest = None
        if self.resolved.morning_opening_latest_enabled:
            latest = self._get_local_datetime_for_date(target_date, self.resolved.morning_opening_latest_time)

        return self._limit_to_time_window(opening_datetime, earliest=earliest, latest=latest)

    def _get_overnight_block_end_for_date(self, target_date: date) -> datetime | None:
        """Return when the overnight reopening block after evening closure ends on one local date.

        Normally, this is the morning opening time. If morning opening is switched off and its
        (hidden) settings yield no time, e.g., an external time that was never set, the block
        ends at sunrise instead. Otherwise, covers released by a manual move would be blocked
        until the next evening closure. Covers still at their evening closure position are not
        affected: the switched-off morning opening keeps them closed.
        """

        morning_opening_time = self._get_morning_opening_time_for_date(target_date)
        if morning_opening_time is None and not self.resolved.morning_opening_enabled:
            return get_astral_event_date(self._ha_interface.hass, SUN_EVENT_SUNRISE, target_date)

        return morning_opening_time

    def _is_pre_sunrise_morning_opening_active(self) -> bool:
        """Return whether the configured morning opening time has passed before sunrise."""

        if not self.resolved.evening_closure_enabled:
            return False

        now = dt_util.now()
        target_date = dt_util.as_local(now).date()
        morning_opening_time = self._get_morning_opening_time_for_date(target_date)
        sunrise_time = get_astral_event_date(self._ha_interface.hass, SUN_EVENT_SUNRISE, target_date)
        if morning_opening_time is None or sunrise_time is None:
            return False

        return morning_opening_time <= now < sunrise_time

    #
    # _check_evening_closure
    #
    def _check_evening_closure(self) -> bool:
        """Check if covers should close based on evening closure settings.

        Supports three modes:
        - after_sunset: closes covers after sunset + configured delay
        - fixed_time: closes covers at a fixed time of day
        - external: closes covers at a time supplied via entity

        Uses a 10-minute window approach for reliability: covers should close if
        current time is within the window starting at the calculated closing time
        and ending 10 minutes later. This ensures we don't miss the closing even
        if an update cycle is skipped.

        Returns:
            True if covers should close now (first time in window), False otherwise
        """

        # Check if feature is enabled. Evening closure can be switched off at runtime (select
        # entity) without a reload: reset the state so that a closure from before switching off
        # cannot suppress a later closure after switching on again.
        if not self.resolved.evening_closure_enabled:
            self._evening_covers_closed = False
            return False

        # Get current time and the closing windows to check. Yesterday's window is included
        # because a window starting shortly before midnight (or at midnight, see the latest
        # evening time) ends after midnight: past midnight, "today" is already the next day.
        now = dt_util.now()
        today = now.date()
        window_duration = timedelta(minutes=const.SUNSET_CLOSING_WINDOW_MINUTES)
        window_start: datetime | None = None
        for target_date in (today, today - timedelta(days=1)):
            candidate_start = self._get_evening_closure_time_for_date(target_date)
            if candidate_start is not None and candidate_start <= now < candidate_start + window_duration:
                window_start = candidate_start
                break

        if window_start is not None:
            window_end = window_start + window_duration
            window_start_local = dt_util.as_local(window_start).strftime("%H:%M:%S")
            window_end_local = dt_util.as_local(window_end).strftime("%H:%M:%S")
            self._logger.info(f"Evening closure: In active time window ({window_start_local} - {window_end_local})")
            if not self._evening_covers_closed:
                # First time we've detected being in the window - close covers!
                self._evening_covers_closed = True
                self._logger.info("Evening closure: Signaling configured covers to be closed now")
                return True
        else:
            # Ensure the state is reset outside the window
            if self._evening_covers_closed:
                self._logger.debug("Evening closure: Outside active time window. Resetting state")
                self._evening_covers_closed = False

        return False

    #
    # _compute_post_evening_closure
    #
    def _compute_post_evening_closure(self) -> bool:
        """Determine whether we are past tonight's evening closure time.

        This flag is used by the "block opening after evening closure" feature
        to prevent covers from re-opening once the evening closure time has
        passed. It stays True until the configured morning opening time.

        The check is stateless — computed fresh every cycle:
        1. If evening closure is disabled → False
        2. If current time is still in the carryover block from yesterday evening → True
        3. If current time >= today's evening closure time → True
        4. Otherwise → False

        Returns:
            True if we are in the post-evening-closure period, False otherwise
        """

        # Evening closure must be enabled for this flag to apply
        if not self.resolved.evening_closure_enabled:
            return False

        now = dt_util.now()
        today = now.date()

        # Carryover from last night's evening closure until today's morning opening.
        evening_closure_yesterday = self._get_evening_closure_time_for_date(today - timedelta(days=1))
        morning_opening_today = self._get_overnight_block_end_for_date(today)
        evening_closure_time = self._get_evening_closure_time_for_date(today)
        if evening_closure_time is not None and morning_opening_today is not None and morning_opening_today == evening_closure_time:
            self._logger.error(
                "Evening closure time and morning opening time are identical (%s); keeping the morning reopening block active",
                dt_util.as_local(evening_closure_time).strftime("%H:%M:%S"),
            )
            return True

        if evening_closure_yesterday is not None:
            if morning_opening_today is None:
                if evening_closure_time is None or now < evening_closure_time:
                    return True
            elif evening_closure_yesterday <= now < morning_opening_today:
                return True

        if evening_closure_time is not None and now >= evening_closure_time:
            if morning_opening_today is not None and evening_closure_time < morning_opening_today:
                return now < morning_opening_today

            return True

        return False

    #
    # _check_global_conditions
    #
    def _check_global_conditions(self) -> tuple[bool, str, const.LogSeverity]:
        """Check global blocking conditions (nighttime, time ranges).

        Returns:
            Tuple of (should_proceed, block_message, severity) where:
            - should_proceed: True if automation should proceed, False if blocked
            - block_message: Error message if blocked, empty string otherwise
            - severity: Log severity level for the message
        """

        # Check time period disable
        in_disabled_period, period_string = self._in_time_period_automation_disabled()
        if in_disabled_period:
            message = f"Automation is disabled for the current time period ({period_string}). Skipping actions"
            return (False, message, const.LogSeverity.DEBUG)

        return (True, "", const.LogSeverity.DEBUG)

    #
    # _in_time_period_automation_disabled
    #
    def _in_time_period_automation_disabled(self) -> tuple[bool, str]:
        """Check if current time is within a period where the automation should be disabled.

        Args:
            resolved: Resolved configuration settings

        Returns:
            Tuple of (is_disabled, formatted_period_string) where:
            - is_disabled: True if we're in a disabled period, False otherwise
            - formatted_period_string: String like "22:00:00 - 06:00:00" or empty string if not in disabled period
        """

        # Get current local time
        now_local = dt_util.now().time()

        # Check if disabled the automation during custom time range is configured
        if not self.resolved.automation_disabled_time_range:
            return (False, "")

        # Get the start and end times
        period_start = self.resolved.automation_disabled_time_range_start
        bounds = self._get_required_blocked_time_range_bounds()
        if bounds is None:
            return (False, "")

        period_start, period_end = bounds

        # Are we in a disabled period?
        in_disabled_period = False
        if period_start < period_end:
            # Same day period (e.g., 09:00 to 17:00)
            if period_start <= now_local < period_end:
                in_disabled_period = True
        else:
            # Overnight period (e.g., 22:00 to 06:00)
            if now_local >= period_start or now_local < period_end:
                in_disabled_period = True

        if in_disabled_period:
            period_string = f"{period_start.strftime('%H:%M:%S')} - {period_end.strftime('%H:%M:%S')}"
            return (True, period_string)

        return (False, "")

    #
    # _log_automation_result
    #
    def _log_automation_result(self, message: str, severity: const.LogSeverity) -> None:
        """Log the result of an automation run.

        Args:
            message: Message to log
            severity: Log severity level
        """

        # Log the message
        if severity == const.LogSeverity.DEBUG:
            self._logger.debug(message)
        elif severity == const.LogSeverity.INFO:
            self._logger.info(message)
        elif severity == const.LogSeverity.WARNING:
            self._logger.warning(message)
        else:
            self._logger.error(message)
