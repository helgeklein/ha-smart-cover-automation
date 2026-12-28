"""Sensor platform for smart_cover_automation.

This module provides sensors that monitor various aspects of the
Smart Cover Automation integration. The sensors provide real-time
information about the automation system's operation.

The sensors that appear in Home Assistant are:
"""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.util.unit_conversion import TemperatureConverter

from .config import resolve_effective_blocked_time_range_bounds
from .const import (
    HEAT_PROTECTION_FORECAST_INFLUENCE_MIN,
    SENSOR_KEY_AUTOMATION_DISABLED_TIME_RANGE,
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
    EveningClosureMode,
    MorningOpeningMode,
)
from .entity import IntegrationEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import DataUpdateCoordinator
    from .data import IntegrationConfigEntry
    from .heat_protection_forecast import HeatProtectionTemperatureAssessment

_ATTR_EFFECTIVE_TEMPERATURE: Final = "effective_temperature"
_ATTR_TODAY_TEMPERATURE: Final = "today_temperature"
_ATTR_FUTURE_TEMPERATURES: Final = ("tomorrow_temperature", "day_2_temperature", "day_3_temperature")
_ATTR_TEMPERATURE_UNIT: Final = "temperature_unit"
_TEMPERATURE_DISPLAY_PRECISION: Final = 1
_MISSING_TEMPERATURE: Final = "\N{EM DASH}"


#
# async_setup_entry
#
async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 Unused function argument: `hass`
    entry: IntegrationConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensor platform for the integration.

    This function is called by Home Assistant when the integration is loaded.
    It creates and registers all sensor entities for the integration.

    Args:
        hass: The Home Assistant instance (unused but required by interface)
        entry: The config entry containing integration configuration and runtime data
        async_add_entities: Callback to register new entities with Home Assistant
    """
    coordinator = entry.runtime_data.coordinator

    # Create all sensor entities
    entities = [
        AutomationDisabledTimeRangeSensor(coordinator),
        EveningClosureTimeSensor(coordinator),
        EveningClosureModeSensor(coordinator),
        MorningOpeningTimeSensor(coordinator),
        MorningOpeningModeSensor(coordinator),
        SunAzimuthSensor(coordinator),
        SunElevationSensor(coordinator),
        HeatProtectionTemperatureSensor(coordinator, maximum=True),
        HeatProtectionTemperatureSensor(coordinator, maximum=False),
    ]

    async_add_entities(entities)


#
# IntegrationSensor
#
class IntegrationSensor(IntegrationEntity, SensorEntity):  # pyright: ignore[reportIncompatibleVariableOverride]
    """Base sensor entity for Smart Cover Automation integration.

    This abstract base class provides common functionality for all sensor
    entities in the integration. It handles the basic entity setup and provides
    a foundation for specific sensor implementations.

    The class provides:
    - Integration with the coordinator for data updates
    - Automatic availability tracking based on coordinator health
    - Consistent entity naming and identification patterns
    - Integration with Home Assistant's sensor platform
    """

    #
    # __init__
    #
    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        entity_description: SensorEntityDescription,
    ) -> None:
        """Initialize the sensor entity.

        Args:
            coordinator: The DataUpdateCoordinator that manages automation logic
                         and provides data for this sensor
            entity_description: Configuration describing the entity's properties
                                (name, device class, etc.)
        """
        # Initialize the base entity with coordinator integration
        super().__init__(coordinator)

        # Store the entity description that defines this sensor's characteristics
        self.entity_description = entity_description

        # Override the unique ID or HA uses the device class instead of the key.
        # Expected resulting entity_id pattern:
        #   sensor.smart_cover_automation_{translated_key}
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{entity_description.key}"

    # Note: Multiple inheritance from IntegrationEntity (CoordinatorEntity) and
    # SensorEntity causes a Pylance conflict on the 'available' property.
    # Both base classes define it differently, but they're compatible at runtime.
    # The CoordinatorEntity's implementation provides the correct coordinator-based
    # availability logic we want, so no override is needed.

    @staticmethod
    def _parse_configured_time(raw_value: object) -> time | None:
        """Parse a stored option time value into a time object."""

        if raw_value in (None, ""):
            return None

        from .config import _Converters

        try:
            return _Converters.to_time(raw_value)
        except AttributeError, TypeError, ValueError:
            return None

    @staticmethod
    def _format_time_value(value: time | None) -> str | None:
        """Format a time object as HH:MM, or None when unavailable."""

        if value is None:
            return None

        return f"{value.hour:02d}:{value.minute:02d}"


#
# AutomationDisabledTimeRangeSensor
#
class AutomationDisabledTimeRangeSensor(IntegrationSensor):
    """Sensor that reports the configured automation disabled time range.

    The sensor displays:
    - "off" when the time range feature is disabled
    - "start-end" (e.g., "22:00-06:00") when the time range feature is enabled
    """

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """
        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_AUTOMATION_DISABLED_TIME_RANGE,
            translation_key=SENSOR_KEY_AUTOMATION_DISABLED_TIME_RANGE,
            entity_category=EntityCategory.DIAGNOSTIC,
            icon="mdi:clock-time-eight",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> str:  # pyright: ignore
        """Return the automation disabled time range as a formatted string.

        Returns:
            Translation key "off" if the feature is disabled, or "HH:MM-HH:MM" format if enabled.
        """
        resolved = self.coordinator._resolved_settings()

        if not resolved.automation_disabled_time_range:
            # Return translation key that will be translated to "Off" in UI
            return "off"

        start_time, end_time = resolve_effective_blocked_time_range_bounds(
            resolved,
            dict(self.coordinator.config_entry.options or {}),
        )
        if start_time is None or end_time is None:
            return "external"

        # Format times as HH:MM
        start_str = f"{start_time.hour:02d}:{start_time.minute:02d}"
        end_str = f"{end_time.hour:02d}:{end_time.minute:02d}"

        return f"{start_str}-{end_str}"


#
# EveningClosureTimeSensor
#
class EveningClosureTimeSensor(IntegrationSensor):
    """Sensor that reports the configured time for evening closure.

    The sensor displays the time value as HH:MM.
    """

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """

        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_EVENING_CLOSURE_TIME,
            translation_key=SENSOR_KEY_EVENING_CLOSURE_TIME,
            entity_category=EntityCategory.DIAGNOSTIC,
            icon="mdi:timer-outline",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> str | None:  # pyright: ignore
        """Return the configured time value for evening closure.

        Returns:
            String in HH:MM format, or None if the external value is unavailable.
        """

        resolved = self.coordinator._resolved_settings()
        time_value: time | None = resolved.evening_closure_time

        if resolved.evening_closure_mode == EveningClosureMode.EXTERNAL:
            options = dict(self.coordinator.config_entry.options or {})
            time_value = self._parse_configured_time(options.get(TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME))

        return self._format_time_value(time_value)


#
# EveningClosureModeSensor
#
class EveningClosureModeSensor(IntegrationSensor):
    """Sensor that reports the configured evening closure mode."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """

        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_EVENING_CLOSURE_MODE,
            translation_key=SENSOR_KEY_EVENING_CLOSURE_MODE,
            entity_category=EntityCategory.DIAGNOSTIC,
            icon="mdi:clock-time-eight",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> str:  # pyright: ignore
        """Return the configured evening closure mode.

        Returns:
            String value of the evening closure mode.
        """

        resolved = self.coordinator._resolved_settings()

        return resolved.evening_closure_mode


#
# MorningOpeningTimeSensor
#
class MorningOpeningTimeSensor(IntegrationSensor):
    """Sensor that reports the configured time for morning opening."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """

        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_MORNING_OPENING_TIME,
            translation_key=SENSOR_KEY_MORNING_OPENING_TIME,
            entity_category=EntityCategory.DIAGNOSTIC,
            icon="mdi:timer-outline",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> str | None:  # pyright: ignore
        """Return the configured time value for morning opening.

        Returns:
            String in HH:MM format, or None if the external value is unavailable.
        """

        resolved = self.coordinator._resolved_settings()
        time_value: time | None = resolved.morning_opening_time

        if resolved.morning_opening_mode == MorningOpeningMode.EXTERNAL:
            options = dict(self.coordinator.config_entry.options or {})
            time_value = self._parse_configured_time(options.get(TIME_KEY_MORNING_OPENING_EXTERNAL_TIME))

        return self._format_time_value(time_value)


#
# MorningOpeningModeSensor
#
class MorningOpeningModeSensor(IntegrationSensor):
    """Sensor that reports the configured morning opening mode."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """

        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_MORNING_OPENING_MODE,
            translation_key=SENSOR_KEY_MORNING_OPENING_MODE,
            entity_category=EntityCategory.DIAGNOSTIC,
            icon="mdi:clock-time-eight",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> str:  # pyright: ignore
        """Return the configured morning opening mode."""

        resolved = self.coordinator._resolved_settings()

        return resolved.morning_opening_mode


#
# SunAzimuthSensor
#
class SunAzimuthSensor(IntegrationSensor):
    """Sensor that reports the current sun azimuth angle."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """
        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_SUN_AZIMUTH,
            translation_key=SENSOR_KEY_SUN_AZIMUTH,
            entity_category=EntityCategory.DIAGNOSTIC,
            # No suitable device class exists for angles - using icon instead
            # We're not setting state_class (SensorStateClass) to avoid cluttering long-term statistics
            icon="mdi:sun-compass",
            native_unit_of_measurement="°",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> float | None:  # pyright: ignore
        """Return the current sun azimuth angle in degrees.

        Returns:
            Float representing the sun's azimuth angle (0° to 360°),
            or None if sun position data is unavailable.
        """
        if self.coordinator.data:
            return self.coordinator.data.sun_azimuth
        else:
            return None


#
# SunElevationSensor
#
class SunElevationSensor(IntegrationSensor):
    """Sensor that reports the current sun elevation angle."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """
        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_SUN_ELEVATION,
            translation_key=SENSOR_KEY_SUN_ELEVATION,
            entity_category=EntityCategory.DIAGNOSTIC,
            # No suitable device class exists for angles - using icon instead
            # We're not setting state_class (SensorStateClass) to avoid cluttering long-term statistics
            icon="mdi:sun-angle-outline",
            native_unit_of_measurement="°",
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> float | None:  # pyright: ignore
        """Return the current sun elevation angle in degrees.

        Returns:
            Float representing the sun's elevation angle (min. -90° at nadir to max. +90° at zenith),
            or None if sun position data is unavailable.
        """
        if self.coordinator.data:
            return self.coordinator.data.sun_elevation
        else:
            return None


#
# HeatProtectionTemperatureSensor
#
class HeatProtectionTemperatureSensor(IntegrationSensor):
    """Show the effective high or low and the daily temperatures behind it."""

    def __init__(self, coordinator: DataUpdateCoordinator, *, maximum: bool) -> None:
        """Initialize a text sensor for daily highs or daily lows."""
        key = SENSOR_KEY_HEAT_PROTECTION_TEMP_MAX if maximum else SENSOR_KEY_HEAT_PROTECTION_TEMP_MIN
        # Numeric temperature metadata would make Home Assistant reject the composite state.
        super().__init__(
            coordinator,
            SensorEntityDescription(
                key=key,
                translation_key=key,
                entity_category=EntityCategory.DIAGNOSTIC,
                icon="mdi:thermometer-chevron-up" if maximum else "mdi:thermometer-chevron-down",
            ),
        )
        self._maximum = maximum

    @property
    def _assessment(self) -> HeatProtectionTemperatureAssessment | None:
        data = self.coordinator.data
        return data.temperature_assessment if data is not None else None

    def _temperatures(self, assessment: HeatProtectionTemperatureAssessment, unit: UnitOfTemperature) -> dict[str, float | None]:
        """Return unrounded temperatures in display order, in the configured unit."""
        effective: float | None
        today: float | None
        if self._maximum:
            effective, today, future = assessment.effective_max, assessment.today_max, assessment.future_highs
        else:
            effective, today, future = assessment.effective_min, assessment.today_min, assessment.future_lows

        readings: dict[str, float | None] = {_ATTR_EFFECTIVE_TEMPERATURE: effective, _ATTR_TODAY_TEMPERATURE: today}
        if assessment.forecast_influence > HEAT_PROTECTION_FORECAST_INFLUENCE_MIN:
            readings.update(zip(_ATTR_FUTURE_TEMPERATURES, future, strict=True))
        return {
            key: TemperatureConverter.convert(value, UnitOfTemperature.CELSIUS, unit) if value is not None else None
            for key, value in readings.items()
        }

    @property
    def native_value(self) -> str | None:
        """Show the effective temperature alone or followed by the daily values."""
        if (assessment := self._assessment) is None:
            return None

        unit = self.hass.config.units.temperature_unit
        readings = self._temperatures(assessment, unit)
        values = (
            tuple(readings.values())
            if assessment.forecast_influence > HEAT_PROTECTION_FORECAST_INFLUENCE_MIN
            else (readings[_ATTR_EFFECTIVE_TEMPERATURE],)
        )
        if all(value is None for value in values):
            return None

        summary = " / ".join(
            f"{value:.{_TEMPERATURE_DISPLAY_PRECISION}f}" if value is not None else _MISSING_TEMPERATURE for value in values
        )
        return f"{summary} {unit}"

    @property
    def extra_state_attributes(self) -> dict[str, float | str | None] | None:
        """Expose the labeled numeric values for inspection and automations."""
        if (assessment := self._assessment) is None:
            return None

        unit = self.hass.config.units.temperature_unit
        return {**self._temperatures(assessment, unit), _ATTR_TEMPERATURE_UNIT: unit}
