"""Integration tests for entity data flow with a real Home Assistant instance.

These tests verify that after a coordinator refresh, HA entities expose the
correct state values.  Unlike the ``components/`` tests (which mock the
coordinator), these use a real HA instance so that data type mismatches
between ``CoordinatorData`` / ``CoverState`` and entity ``native_value`` /
``is_on`` are caught.

See developer_docs/test-relevance-improvement-plan.md, Phase 2.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import REQUEST_REFRESH_DEFAULT_COOLDOWN
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.smart_cover_automation import DOMAIN
from custom_components.smart_cover_automation.config import ConfKeys
from custom_components.smart_cover_automation.const import (
    BINARY_SENSOR_KEY_LOCK_ACTIVE,
    BINARY_SENSOR_KEY_STATUS,
    BINARY_SENSOR_KEY_TEMP_HOT,
    BINARY_SENSOR_KEY_WEATHER_SUNNY,
    COVER_POS_FULLY_OPEN,
    COVER_SFX_AZIMUTH,
    DATA_COORDINATORS,
    NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD,
    NUMBER_KEY_DAILY_MIN_TEMPERATURE_THRESHOLD,
    NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE,
    NUMBER_KEY_SUN_AZIMUTH_TOLERANCE,
    NUMBER_KEY_SUN_ELEVATION_THRESHOLD,
    SELECT_KEY_AUTOMATIC_REOPENING_MODE,
    SELECT_KEY_HEAT_PROTECTION_MODE,
    SELECT_KEY_LOCK_MODE,
    SENSOR_KEY_EVENING_CLOSURE_MODE,
    SENSOR_KEY_EVENING_CLOSURE_TIME,
    SENSOR_KEY_HEAT_PROTECTION_TEMP_MAX,
    SENSOR_KEY_HEAT_PROTECTION_TEMP_MIN,
    SENSOR_KEY_MORNING_OPENING_MODE,
    SENSOR_KEY_MORNING_OPENING_TIME,
    SENSOR_KEY_SUN_AZIMUTH,
    SENSOR_KEY_SUN_ELEVATION,
    TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME,
    TIME_KEY_MORNING_OPENING_EXTERNAL_TIME,
    EveningClosureControl,
    HeatProtectionMode,
    LockMode,
    ReopeningMode,
)
from tests.conftest import ForecastDay, create_forecast_mock

# ============================================================================
# Constants
# ============================================================================

# --- Test entity IDs ---
TEST_COVER = "cover.dataflow_test_cover"
TEST_WEATHER = "weather.dataflow_test"
ENTRY_ID = "dataflow_test_entry"

# --- Temperature ---
HOT_TEMP = 30.0

# --- Sun geometry ---
SUN_ELEVATION = 45.0
SUN_AZIMUTH = 180.0

# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture(autouse=True)
async def setup_dependencies(hass: HomeAssistant):
    """Set up required dependencies (sun component, logbook mock)."""

    await async_setup_component(hass, "sun", {})
    hass.config.components.add("logbook")
    await hass.async_block_till_done()
    yield


@pytest.fixture(autouse=True)
def expected_lingering_tasks() -> bool:
    """Coordinator timers may linger after test teardown — that's expected."""

    return True


@pytest.fixture(autouse=True)
def expected_lingering_timers() -> bool:
    """Coordinator timers may linger after test teardown — that's expected."""

    return True


# ============================================================================
# Helpers
# ============================================================================


#
# _create_config_entry
#
def _create_config_entry(
    hass: HomeAssistant,
    extra_options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    """Create and register a config entry with sensible defaults.

    Args:
        hass: Home Assistant instance.
        extra_options: Additional or overridden option keys.

    Returns:
        The ``MockConfigEntry`` added to *hass*.
    """

    options: dict[str, Any] = {
        ConfKeys.WEATHER_ENTITY_ID.value: TEST_WEATHER,
        ConfKeys.COVERS.value: [TEST_COVER],
        ConfKeys.SUN_ELEVATION_THRESHOLD.value: 0.0,
        ConfKeys.SUN_AZIMUTH_TOLERANCE.value: 90.0,
        ConfKeys.COVERS_MAX_CLOSURE.value: 0,
        ConfKeys.COVERS_MIN_CLOSURE.value: 100,
        ConfKeys.MANUAL_OVERRIDE_DURATION.value: {"hours": 0, "minutes": 30, "seconds": 0},
        ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value: 24.0,
        f"{TEST_COVER}_{COVER_SFX_AZIMUTH}": SUN_AZIMUTH,
    }

    if extra_options:
        options.update(extra_options)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Data Flow Test",
        data={},
        options=options,
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)
    return entry


#
# _setup_integration
#
async def _setup_integration(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    temp_max: float = HOT_TEMP,
    *,
    forecast_days: tuple[ForecastDay, ...] | None = None,
) -> None:
    """Load the integration with entity states and patched weather forecast.

    Args:
        hass: Home Assistant instance.
        entry: Config entry (already added to *hass*).
        temp_max: Forecast max temperature in °C.
        forecast_days: Optional replacement forecast starting today.
    """

    covers = entry.options.get(ConfKeys.COVERS.value, [])

    # --- Entity states ---
    hass.states.async_set(
        TEST_WEATHER,
        "sunny",
        {"temperature": 20, "temperature_unit": "°C"},
    )
    hass.states.async_set(
        "sun.sun",
        "above_horizon",
        {"elevation": SUN_ELEVATION, "azimuth": SUN_AZIMUTH},
    )
    for cover_id in covers:
        state = "open"
        hass.states.async_set(
            cover_id,
            state,
            {
                "current_position": COVER_POS_FULLY_OPEN,
                "supported_features": 15,  # OPEN | CLOSE | SET_POSITION | STOP
            },
        )

    # Register mock cover service
    if not hass.services.has_service("cover", "set_cover_position"):

        async def _noop(call) -> None:  # noqa: ARG001
            """No-op handler."""

        hass.services.async_register("cover", "set_cover_position", _noop)

    # Patch the forecast retrieval
    with patch(
        "custom_components.smart_cover_automation.ha_interface.HomeAssistantInterface.get_daily_forecast_bundle",
        create_forecast_mock(*(forecast_days if forecast_days is not None else ((temp_max, 18.0),))),
    ):
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()

    assert entry.state == ConfigEntryState.LOADED


#
# _get_coordinator
#
def _get_coordinator(hass: HomeAssistant, entry: MockConfigEntry):  # noqa: ANN202
    """Retrieve the coordinator for a config entry.

    Args:
        hass: Home Assistant instance.
        entry: Config entry to look up.

    Returns:
        The ``DataUpdateCoordinator`` instance.
    """

    return hass.data[DOMAIN][DATA_COORDINATORS][entry.entry_id]


#
# _entity_id_for_key
#
def _entity_id_for_key(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    key: str,
) -> str | None:
    """Look up the entity_id registered for a given entity key.

    Uses the entity registry to find the entity by its unique_id
    (``{entry_id}_{key}``), which avoids hard-coding translated names.

    Args:
        hass: Home Assistant instance.
        entry: Config entry whose entities to search.
        key: Entity description key (e.g. ``"status"``, ``"sun_azimuth"``).

    Returns:
        The entity_id string, or ``None`` if not found.
    """

    registry = er.async_get(hass)
    unique_id = f"{entry.entry_id}_{key}"

    # Iterate all entities for this config entry to find the one matching
    # our unique_id.  We don't know the entity domain up front, so we
    # cannot use registry.async_get_entity_id() (which requires a domain).
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id == unique_id:
            return entity.entity_id

    return None


# ============================================================================
# Tests — Phase 2: Entity Data Flow
# ============================================================================


class TestBinarySensorDataFlow:
    """Verify binary sensor entities reflect coordinator data correctly."""

    # ------------------------------------------------------------------
    # 2.1  Status binary sensor reflects coordinator health
    # ------------------------------------------------------------------

    #
    # test_status_sensor_reflects_coordinator_health
    #
    async def test_status_sensor_reflects_coordinator_health(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Status binary sensor is OFF when coordinator succeeds (no problem).

        ``StatusBinarySensor.is_on`` returns
        ``not coordinator.last_update_success``, so a healthy coordinator
        should have the status sensor *off* (no problem detected).
        """

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, BINARY_SENSOR_KEY_STATUS)
        assert entity_id is not None, "Status binary sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None, f"No state for {entity_id}"
        # Coordinator succeeded → no problem → OFF
        assert state.state == "off", f"Status sensor should be 'off' (no problem) but is '{state.state}'"

    # ------------------------------------------------------------------
    # 2.2  temp_hot binary sensor matches coordinator data
    # ------------------------------------------------------------------

    #
    # test_temp_hot_sensor_reflects_coordinator_data
    #
    async def test_temp_hot_sensor_reflects_coordinator_data(
        self,
        hass: HomeAssistant,
    ) -> None:
        """temp_hot binary sensor is ON when forecast meets or exceeds thresholds.

        Default threshold is 24 °C.  With ``HOT_TEMP = 30``, the sensor
        should report ON.
        """

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry, temp_max=HOT_TEMP)

        entity_id = _entity_id_for_key(hass, entry, BINARY_SENSOR_KEY_TEMP_HOT)
        assert entity_id is not None, "temp_hot binary sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "on", f"temp_hot should be 'on' with {HOT_TEMP}°C >= threshold, got '{state.state}'"

    async def test_temp_hot_sensor_turns_on_when_forecast_equals_thresholds(
        self,
        hass: HomeAssistant,
    ) -> None:
        """temp_hot binary sensor is ON when both forecast extrema equal the thresholds."""

        entry = _create_config_entry(
            hass,
            {
                ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value: HOT_TEMP,
                ConfKeys.DAILY_MIN_TEMPERATURE_THRESHOLD.value: 18.0,
            },
        )
        await _setup_integration(hass, entry, temp_max=HOT_TEMP)

        entity_id = _entity_id_for_key(hass, entry, BINARY_SENSOR_KEY_TEMP_HOT)
        assert entity_id is not None, "temp_hot binary sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "on", "temp_hot should be 'on' when forecast extrema equal both thresholds"

    # ------------------------------------------------------------------
    # 2.3  weather_sunny binary sensor
    # ------------------------------------------------------------------

    #
    # test_weather_sunny_sensor_reflects_coordinator_data
    #
    async def test_weather_sunny_sensor_reflects_coordinator_data(
        self,
        hass: HomeAssistant,
    ) -> None:
        """weather_sunny binary sensor is ON when weather condition is sunny."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, BINARY_SENSOR_KEY_WEATHER_SUNNY)
        assert entity_id is not None, "weather_sunny binary sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "on", f"weather_sunny should be 'on' with sunny weather, got '{state.state}'"

    # ------------------------------------------------------------------
    # 2.4  lock_active binary sensor (unlocked → ON)
    # ------------------------------------------------------------------

    #
    # test_lock_active_sensor_unlocked
    #
    async def test_lock_active_sensor_unlocked(
        self,
        hass: HomeAssistant,
    ) -> None:
        """lock_active binary sensor is ON when lock mode is UNLOCKED.

        The sensor uses device_class LOCK, so ON = unlocked.
        ``is_on = not coordinator.is_locked``.
        """

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, BINARY_SENSOR_KEY_LOCK_ACTIVE)
        assert entity_id is not None, "lock_active binary sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        # Default lock mode is UNLOCKED → is_locked=False → is_on=True → "on"
        assert state.state == "on", f"lock_active should be 'on' (unlocked), got '{state.state}'"

    # ------------------------------------------------------------------
    # 2.5  lock_active binary sensor (locked → OFF)
    # ------------------------------------------------------------------

    #
    # test_lock_active_sensor_locked
    #
    async def test_lock_active_sensor_locked(
        self,
        hass: HomeAssistant,
    ) -> None:
        """lock_active binary sensor is OFF when lock mode is FORCE_CLOSE."""

        entry = _create_config_entry(
            hass,
            extra_options={ConfKeys.LOCK_MODE.value: LockMode.FORCE_CLOSE},
        )
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, BINARY_SENSOR_KEY_LOCK_ACTIVE)
        assert entity_id is not None

        state = hass.states.get(entity_id)
        assert state is not None
        # FORCE_CLOSE → is_locked=True → is_on=False → "off"
        assert state.state == "off", f"lock_active should be 'off' (locked), got '{state.state}'"


class TestSensorDataFlow:
    """Verify sensor entities expose correct coordinator data."""

    async def test_diagnostic_time_and_mode_sensors_reflect_external_schedule_values(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Morning and evening diagnostic sensors should surface active external schedule values."""

        entry = _create_config_entry(
            hass,
            {
                ConfKeys.MORNING_OPENING_MODE.value: "external",
                ConfKeys.MORNING_OPENING_TIME.value: "08:00:00",
                TIME_KEY_MORNING_OPENING_EXTERNAL_TIME: "07:45:00",
                ConfKeys.EVENING_CLOSURE_MODE.value: "external",
                ConfKeys.EVENING_CLOSURE_TIME.value: "00:15:00",
                TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME: "18:35:00",
            },
        )
        await _setup_integration(hass, entry)

        expected_states = {
            SENSOR_KEY_MORNING_OPENING_MODE: "external",
            SENSOR_KEY_MORNING_OPENING_TIME: "07:45",
            SENSOR_KEY_EVENING_CLOSURE_MODE: "external",
            SENSOR_KEY_EVENING_CLOSURE_TIME: "18:35",
        }

        for key, expected_state in expected_states.items():
            entity_id = _entity_id_for_key(hass, entry, key)
            assert entity_id is not None, f"Diagnostic sensor {key} not registered"

            state = hass.states.get(entity_id)
            assert state is not None, f"No state for {entity_id}"
            assert state.state == expected_state

    # ------------------------------------------------------------------
    # 2.6  Sun azimuth sensor
    # ------------------------------------------------------------------

    #
    # test_sun_azimuth_sensor_value
    #
    async def test_sun_azimuth_sensor_value(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Sun azimuth sensor shows coordinator's sun_azimuth value."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SENSOR_KEY_SUN_AZIMUTH)
        assert entity_id is not None, "sun_azimuth sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == SUN_AZIMUTH

    # ------------------------------------------------------------------
    # 2.7  Sun elevation sensor
    # ------------------------------------------------------------------

    #
    # test_sun_elevation_sensor_value
    #
    async def test_sun_elevation_sensor_value(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Sun elevation sensor shows coordinator's sun_elevation value."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SENSOR_KEY_SUN_ELEVATION)
        assert entity_id is not None, "sun_elevation sensor not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == SUN_ELEVATION

    # ------------------------------------------------------------------
    # 2.8  Current max temperature sensor
    # ------------------------------------------------------------------

    #
    # _temperature_summaries
    #
    @staticmethod
    def _temperature_summaries(hass: HomeAssistant, entry: MockConfigEntry) -> tuple[State, State]:
        """Return the registered high and low summaries."""
        max_entity_id = _entity_id_for_key(hass, entry, SENSOR_KEY_HEAT_PROTECTION_TEMP_MAX)
        min_entity_id = _entity_id_for_key(hass, entry, SENSOR_KEY_HEAT_PROTECTION_TEMP_MIN)
        assert max_entity_id is not None and min_entity_id is not None
        max_state = hass.states.get(max_entity_id)
        min_state = hass.states.get(min_entity_id)
        assert max_state is not None and min_state is not None
        return max_state, min_state

    async def test_forecast_influence_slider_updates_diagnostic_sensors(
        self,
        hass: HomeAssistant,
    ) -> None:
        """The slider switches both summaries between one and five temperatures without reload."""

        forecast_days = ((30.0, 18.0), (34.0, 21.0), (32.0, 20.0), (28.0, 17.0))
        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry, forecast_days=forecast_days)
        coordinator = _get_coordinator(hass, entry)

        slider_entity_id = _entity_id_for_key(hass, entry, NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE)
        assert slider_entity_id is not None
        assert tuple(state.state for state in self._temperature_summaries(hass, entry)) == ("30.0 °C", "18.0 °C")

        with patch(
            "custom_components.smart_cover_automation.ha_interface.HomeAssistantInterface.get_daily_forecast_bundle",
            create_forecast_mock(*forecast_days),
        ):
            await hass.services.async_call("number", "set_value", {"entity_id": slider_entity_id, "value": 100}, blocking=True)
            await hass.async_block_till_done()

            high, low = self._temperature_summaries(hass, entry)
            assert high.state == "31.6 / 30.0 / 34.0 / 32.0 / 28.0 °C"
            assert low.state == "19.3 / 18.0 / 21.0 / 20.0 / 17.0 °C"
            assert high.attributes["effective_temperature"] == pytest.approx(284 / 9)
            assert high.attributes["today_temperature"] == 30.0
            assert high.attributes["tomorrow_temperature"] == 34.0
            assert high.attributes["day_2_temperature"] == 32.0
            assert high.attributes["day_3_temperature"] == 28.0
            assert high.attributes["temperature_unit"] == "°C"

            await hass.services.async_call("number", "set_value", {"entity_id": slider_entity_id, "value": 0}, blocking=True)
            await hass.async_block_till_done()
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=REQUEST_REFRESH_DEFAULT_COOLDOWN + 1))
            await hass.async_block_till_done()

        assert _get_coordinator(hass, entry) is coordinator
        high, low = self._temperature_summaries(hass, entry)
        assert (high.state, low.state) == ("30.0 °C", "18.0 °C")
        assert high.attributes["today_temperature"] == high.attributes["effective_temperature"] == 30.0
        for attribute, expected_high, expected_low in (
            ("tomorrow_temperature", 34.0, 21.0),
            ("day_2_temperature", 32.0, 20.0),
            ("day_3_temperature", 28.0, 17.0),
        ):
            assert high.attributes[attribute] == expected_high
            assert low.attributes[attribute] == expected_low

    @pytest.mark.parametrize(("daily_low", "expected"), [(-0.04, "0.0 °C"), (-0.06, "-0.1 °C")])
    async def test_temperature_summary_normalizes_displayed_negative_zero(
        self, hass: HomeAssistant, daily_low: float, expected: str
    ) -> None:
        """Normalize rounded zero in the state without changing negative readings."""
        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry, forecast_days=((10.0, daily_low),))

        _, low = self._temperature_summaries(hass, entry)
        assert low.state == expected
        assert low.attributes["effective_temperature"] == daily_low

    @pytest.mark.parametrize(
        ("influence", "expected"),
        [
            (0, ("86.0 °F", STATE_UNKNOWN)),
            (100, ("86.6 / 86.0 / — / 89.6 / 82.4 °F", "— / — / — / 68.0 / 62.6 °F")),
        ],
    )
    async def test_temperature_summaries_keep_missing_day_slots_in_fahrenheit(
        self,
        hass: HomeAssistant,
        influence: int,
        expected: tuple[str, str],
    ) -> None:
        """Missing days don't move later values, and future lows don't stand in for today."""
        hass.config.units = US_CUSTOMARY_SYSTEM
        entry = _create_config_entry(hass, {ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE.value: influence})
        await _setup_integration(
            hass,
            entry,
            forecast_days=((30.0, None), (None, None), (32.0, 20.0), (28.0, 17.0)),
        )
        high, low = self._temperature_summaries(hass, entry)
        assert (high.state, low.state) == expected
        assert high.attributes["today_temperature"] == 86.0
        assert high.attributes["temperature_unit"] == "°F"
        assert low.attributes["effective_temperature"] is None
        assert low.attributes["tomorrow_temperature"] is None
        assert low.attributes["day_2_temperature"] == 68.0


class TestNumberEntityDataFlow:
    """Verify number entities read from config and persist changes."""

    # ------------------------------------------------------------------
    # 2.9  Number entity reads default config value
    # ------------------------------------------------------------------

    #
    # test_number_entity_reads_default_value
    #
    async def test_number_entity_reads_default_value(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Number entity native_value reflects the config default."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD)
        assert entity_id is not None, "daily max temperature threshold number entity not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        # Default is 24.0
        assert float(state.state) == 24.0

    # ------------------------------------------------------------------
    # 2.10  Number entity persists new value to config options
    # ------------------------------------------------------------------

    #
    # test_number_entity_persists_new_value
    #
    async def test_number_entity_persists_new_value(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Setting a number entity value persists to config entry options.

        Calls ``number.set_value`` service on the daily max temperature threshold entity and
        verifies the new value appears in ``entry.options``.
        """

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD)
        assert entity_id is not None

        new_value = 28.0
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entity_id, "value": new_value},
            blocking=True,
        )
        await hass.async_block_till_done()

        # Verify persisted in config options
        assert entry.options.get(ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value) == new_value

    # ------------------------------------------------------------------
    # 2.11  Multiple number entities reflect their respective config keys
    # ------------------------------------------------------------------

    #
    # test_multiple_number_entities_reflect_config
    #
    async def test_multiple_number_entities_reflect_config(
        self,
        hass: HomeAssistant,
    ) -> None:
        """All number entities reflect their corresponding config values."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        # Map of entity key → expected default value
        expected_values = {
            NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD: 24.0,
            NUMBER_KEY_DAILY_MIN_TEMPERATURE_THRESHOLD: 13.0,
            NUMBER_KEY_SUN_ELEVATION_THRESHOLD: 0.0,
            NUMBER_KEY_SUN_AZIMUTH_TOLERANCE: 90.0,
        }

        for key, expected in expected_values.items():
            entity_id = _entity_id_for_key(hass, entry, key)
            assert entity_id is not None, f"Number entity {key} not registered"

            state = hass.states.get(entity_id)
            assert state is not None, f"No state for {entity_id}"
            assert float(state.state) == expected, f"{key}: expected {expected}, got {state.state}"


class TestSelectEntityDataFlow:
    """Verify select entity reads and writes lock mode correctly."""

    # ------------------------------------------------------------------
    # 2.12  Select entity reads default lock mode
    # ------------------------------------------------------------------

    #
    # test_select_reads_default_lock_mode
    #
    async def test_select_reads_default_lock_mode(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Lock mode select shows UNLOCKED by default."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SELECT_KEY_LOCK_MODE)
        assert entity_id is not None, "lock_mode select entity not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == LockMode.UNLOCKED

    # ------------------------------------------------------------------
    # 2.13  Selecting a lock mode updates coordinator and config
    # ------------------------------------------------------------------

    #
    # test_select_changes_lock_mode
    #
    async def test_select_changes_lock_mode(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Changing lock mode via select entity updates config options."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SELECT_KEY_LOCK_MODE)
        assert entity_id is not None

        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": LockMode.FORCE_OPEN},
            blocking=True,
        )
        await hass.async_block_till_done()

        # Coordinator should reflect new lock mode
        coordinator = _get_coordinator(hass, entry)
        assert coordinator.lock_mode == LockMode.FORCE_OPEN

        # Config options should be persisted
        assert entry.options.get(ConfKeys.LOCK_MODE.value) == LockMode.FORCE_OPEN

    async def test_select_reads_default_automatic_reopening_mode(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Automatic reopening select shows PASSIVE by default."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SELECT_KEY_AUTOMATIC_REOPENING_MODE)
        assert entity_id is not None, "automatic_reopening_mode select entity not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == ReopeningMode.PASSIVE

    async def test_select_changes_automatic_reopening_mode(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Changing automatic reopening mode via select entity updates config options."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SELECT_KEY_AUTOMATIC_REOPENING_MODE)
        assert entity_id is not None

        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": ReopeningMode.PASSIVE},
            blocking=True,
        )
        await hass.async_block_till_done()

        coordinator = _get_coordinator(hass, entry)
        assert coordinator.automatic_reopening_mode == ReopeningMode.PASSIVE
        assert entry.options.get(ConfKeys.AUTOMATIC_REOPENING_MODE.value) == ReopeningMode.PASSIVE

    async def test_select_reads_default_heat_protection_mode(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Heat protection select shows AUTO by default."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SELECT_KEY_HEAT_PROTECTION_MODE)
        assert entity_id is not None, "heat_protection_mode select entity not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == HeatProtectionMode.AUTO

    async def test_select_changes_heat_protection_mode(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Changing heat protection mode via select entity updates config options."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, SELECT_KEY_HEAT_PROTECTION_MODE)
        assert entity_id is not None

        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": HeatProtectionMode.FORCED_ALL_WINDOWS},
            blocking=True,
        )
        await hass.async_block_till_done()

        coordinator = _get_coordinator(hass, entry)
        assert coordinator.heat_protection_mode == HeatProtectionMode.FORCED_ALL_WINDOWS
        assert entry.options.get(ConfKeys.HEAT_PROTECTION_MODE.value) == HeatProtectionMode.FORCED_ALL_WINDOWS


class TestSwitchEntityDataFlow:
    """Verify switch entities toggle config and reflect state."""

    # ------------------------------------------------------------------
    # 2.14  Enabled switch reads default (True)
    # ------------------------------------------------------------------

    #
    # test_enabled_switch_default_on
    #
    async def test_enabled_switch_default_on(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Enabled switch is ON by default."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, ConfKeys.ENABLED.value)
        assert entity_id is not None, "enabled switch not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "on"

    # ------------------------------------------------------------------
    # 2.15  Toggling enabled switch persists to config
    # ------------------------------------------------------------------

    #
    # test_enabled_switch_turn_off_persists
    #
    async def test_enabled_switch_turn_off_persists(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Turning off the enabled switch persists False to config options."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, ConfKeys.ENABLED.value)
        assert entity_id is not None

        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )
        await hass.async_block_till_done()

        assert entry.options.get(ConfKeys.ENABLED.value) is False

    # ------------------------------------------------------------------
    # 2.16  Simulation mode switch reads default (False)
    # ------------------------------------------------------------------

    #
    # test_simulation_mode_switch_default_off
    #
    async def test_simulation_mode_switch_default_off(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Simulation mode switch is OFF by default."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, ConfKeys.SIMULATION_MODE.value)
        assert entity_id is not None, "simulation_mode switch not registered"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "off"

    # ------------------------------------------------------------------
    # 2.17  Toggling simulation mode switch persists to config
    # ------------------------------------------------------------------

    #
    # test_simulation_mode_switch_turn_on_persists
    #
    async def test_simulation_mode_switch_turn_on_persists(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Turning on simulation mode persists True to config options."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, ConfKeys.SIMULATION_MODE.value)
        assert entity_id is not None

        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": entity_id},
            blocking=True,
        )
        await hass.async_block_till_done()

        assert entry.options.get(ConfKeys.SIMULATION_MODE.value) is True


class TestTimeEntityDataFlow:
    """Verify time entities reflect config and persist changes."""

    # ------------------------------------------------------------------
    # 2.18  External morning opening time persists through real HA service
    # ------------------------------------------------------------------

    #
    # test_morning_opening_external_time_entity_persists_new_value
    #
    async def test_morning_opening_external_time_entity_persists_new_value(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Setting the external morning-opening time entity should update options and entity state."""

        entry = _create_config_entry(
            hass,
            extra_options={ConfKeys.MORNING_OPENING_MODE.value: "external"},
        )
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, TIME_KEY_MORNING_OPENING_EXTERNAL_TIME)
        assert entity_id is not None, "morning opening external time entity not registered"

        await hass.services.async_call(
            "time",
            "set_value",
            {"entity_id": entity_id, "time": "07:45:00"},
            blocking=True,
        )
        await hass.async_block_till_done()

        assert entry.options[TIME_KEY_MORNING_OPENING_EXTERNAL_TIME] == "07:45:00"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "07:45:00"

    # ------------------------------------------------------------------
    # 2.19  External morning opening time survives reload
    # ------------------------------------------------------------------

    #
    # test_morning_opening_external_time_entity_persists_across_reload
    #
    async def test_morning_opening_external_time_entity_persists_across_reload(
        self,
        hass: HomeAssistant,
    ) -> None:
        """The external morning-opening time should remain available after a full reload."""

        entry = _create_config_entry(
            hass,
            extra_options={ConfKeys.MORNING_OPENING_MODE.value: "external"},
        )

        with patch(
            "custom_components.smart_cover_automation.ha_interface.HomeAssistantInterface.get_daily_forecast_bundle",
            create_forecast_mock((HOT_TEMP, 18.0)),
        ):
            await _setup_integration(hass, entry)

            entity_id = _entity_id_for_key(hass, entry, TIME_KEY_MORNING_OPENING_EXTERNAL_TIME)
            assert entity_id is not None, "morning opening external time entity not registered"

            await hass.services.async_call(
                "time",
                "set_value",
                {"entity_id": entity_id, "time": "08:10:00"},
                blocking=True,
            )
            await hass.async_block_till_done()

            assert entry.options[TIME_KEY_MORNING_OPENING_EXTERNAL_TIME] == "08:10:00"

            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        reloaded_entity_id = _entity_id_for_key(hass, entry, TIME_KEY_MORNING_OPENING_EXTERNAL_TIME)
        assert reloaded_entity_id is not None
        assert reloaded_entity_id == entity_id

        reloaded_state = hass.states.get(reloaded_entity_id)
        assert reloaded_state is not None
        assert reloaded_state.state == "08:10:00"

    async def test_evening_closure_external_time_entity_persists_new_value(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Setting the external evening-closure time entity should update options and entity state."""

        entry = _create_config_entry(
            hass,
            extra_options={ConfKeys.EVENING_CLOSURE_MODE.value: "external"},
        )
        await _setup_integration(hass, entry)

        entity_id = _entity_id_for_key(hass, entry, TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME)
        assert entity_id is not None, "evening closure external time entity not registered"

        await hass.services.async_call(
            "time",
            "set_value",
            {"entity_id": entity_id, "time": "18:35:00"},
            blocking=True,
        )
        await hass.async_block_till_done()

        assert entry.options[TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME] == "18:35:00"

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == "18:35:00"

    async def test_evening_closure_external_time_entity_persists_across_reload(
        self,
        hass: HomeAssistant,
    ) -> None:
        """The external evening-closure time should remain available after a full reload."""

        entry = _create_config_entry(
            hass,
            extra_options={ConfKeys.EVENING_CLOSURE_MODE.value: "external"},
        )

        with patch(
            "custom_components.smart_cover_automation.ha_interface.HomeAssistantInterface.get_daily_forecast_bundle",
            create_forecast_mock((HOT_TEMP, 18.0)),
        ):
            await _setup_integration(hass, entry)

            entity_id = _entity_id_for_key(hass, entry, TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME)
            assert entity_id is not None, "evening closure external time entity not registered"

            await hass.services.async_call(
                "time",
                "set_value",
                {"entity_id": entity_id, "time": "18:50:00"},
                blocking=True,
            )
            await hass.async_block_till_done()

            assert entry.options[TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME] == "18:50:00"

            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        reloaded_entity_id = _entity_id_for_key(hass, entry, TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME)
        assert reloaded_entity_id is not None
        assert reloaded_entity_id == entity_id

        reloaded_state = hass.states.get(reloaded_entity_id)
        assert reloaded_state is not None
        assert reloaded_state.state == "18:50:00"


class TestMorningOpeningIntegrationFlow:
    """Verify morning-opening behavior through real integration setup."""

    # ------------------------------------------------------------------
    # 2.20  Relative morning opening resolves sunrise after full setup
    # ------------------------------------------------------------------

    #
    # test_relative_morning_opening_resolves_sunrise_after_setup
    #
    async def test_relative_morning_opening_resolves_sunrise_after_setup(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Relative morning opening should resolve its datetime from sunrise after real integration setup."""

        from datetime import date, datetime

        sunrise_time = datetime(2025, 11, 5, 7, 0, 0, tzinfo=dt_util.get_default_time_zone())

        def _astral_event(_hass: HomeAssistant, event: str, target_date: date) -> datetime | None:
            """Return a deterministic sunrise for the requested morning-opening date."""

            if event == "sunrise":
                return sunrise_time
            return None

        entry = _create_config_entry(
            hass,
            extra_options={
                ConfKeys.EVENING_CLOSURE.value: EveningClosureControl.CLOSE_AND_KEEP_CLOSED,
                ConfKeys.EVENING_CLOSURE_MODE.value: "fixed_time",
                ConfKeys.EVENING_CLOSURE_TIME.value: "21:00:00",
                ConfKeys.EVENING_CLOSURE_COVER_LIST.value: [TEST_COVER],
                ConfKeys.MORNING_OPENING_MODE.value: "relative_to_sunrise",
                ConfKeys.MORNING_OPENING_TIME.value: "00:00:00",
            },
        )

        with patch(
            "custom_components.smart_cover_automation.automation_engine.get_astral_event_date",
            side_effect=_astral_event,
        ):
            await _setup_integration(hass, entry)

            coordinator = _get_coordinator(hass, entry)
            resolved_opening = coordinator._automation_engine._get_morning_opening_time_for_date(date(2025, 11, 5))

        assert resolved_opening == sunrise_time


class TestEntityRegistration:
    """Verify entity registration and unique_id wiring."""

    # ------------------------------------------------------------------
    # 2.21  All expected entities are registered
    # ------------------------------------------------------------------

    #
    # test_all_expected_entities_registered
    #
    async def test_all_expected_entities_registered(
        self,
        hass: HomeAssistant,
    ) -> None:
        """All expected platform entities are created in the entity registry.

        Checks that every known entity key has a corresponding registry entry,
        catching typos or missing ``async_add_entities`` calls.
        """

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)

        registered_keys = {e.unique_id.removeprefix(f"{ENTRY_ID}_") for e in entities}

        # Binary sensors
        for key in (
            BINARY_SENSOR_KEY_STATUS,
            BINARY_SENSOR_KEY_TEMP_HOT,
            BINARY_SENSOR_KEY_WEATHER_SUNNY,
            BINARY_SENSOR_KEY_LOCK_ACTIVE,
        ):
            assert key in registered_keys, f"Binary sensor '{key}' not registered"

        # Sensors
        for key in (
            SENSOR_KEY_SUN_AZIMUTH,
            SENSOR_KEY_SUN_ELEVATION,
            SENSOR_KEY_HEAT_PROTECTION_TEMP_MAX,
            SENSOR_KEY_HEAT_PROTECTION_TEMP_MIN,
        ):
            assert key in registered_keys, f"Sensor '{key}' not registered"

        # Number entities
        for key in (
            NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD,
            NUMBER_KEY_DAILY_MIN_TEMPERATURE_THRESHOLD,
            NUMBER_KEY_SUN_ELEVATION_THRESHOLD,
            NUMBER_KEY_SUN_AZIMUTH_TOLERANCE,
        ):
            assert key in registered_keys, f"Number entity '{key}' not registered"

        # Select
        assert SELECT_KEY_LOCK_MODE in registered_keys, "Lock mode select not registered"
        assert SELECT_KEY_AUTOMATIC_REOPENING_MODE in registered_keys, "Automatic reopening mode select not registered"
        assert SELECT_KEY_HEAT_PROTECTION_MODE in registered_keys, "Heat protection mode select not registered"

        # Switches
        for key in (
            ConfKeys.ENABLED.value,
            ConfKeys.SIMULATION_MODE.value,
        ):
            assert key in registered_keys, f"Switch '{key}' not registered"

    # ------------------------------------------------------------------
    # 2.22  All entities belong to integration platform
    # ------------------------------------------------------------------

    #
    # test_all_entities_belong_to_integration
    #
    async def test_all_entities_belong_to_integration(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Every registered entity has platform == DOMAIN."""

        entry = _create_config_entry(hass)
        await _setup_integration(hass, entry)

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)

        assert len(entities) > 0, "No entities registered"
        for entity in entities:
            assert entity.platform == DOMAIN, f"Entity {entity.entity_id} has platform '{entity.platform}', expected '{DOMAIN}'"
