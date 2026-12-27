"""Sensor platform for smart_cover_automation.

This module provides sensors that monitor various aspects of the
Smart Cover Automation integration. The sensors provide real-time
information about the automation system's operation.

The sensors that appear in Home Assistant are:
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from typing import TYPE_CHECKING

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature

from .config import resolve_effective_blocked_time_range_bounds
from .const import (
    SENSOR_KEY_AUTOMATION_DISABLED_TIME_RANGE,
    SENSOR_KEY_EVENING_CLOSURE_MODE,
    SENSOR_KEY_EVENING_CLOSURE_TIME,
    SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MAX,
    SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MIN,
    SENSOR_KEY_MORNING_OPENING_MODE,
    SENSOR_KEY_MORNING_OPENING_TIME,
    SENSOR_KEY_SUN_AZIMUTH,
    SENSOR_KEY_SUN_ELEVATION,
    SENSOR_KEY_TEMP_CURRENT_MAX,
    SENSOR_KEY_TEMP_CURRENT_MIN,
    SENSOR_KEY_TEMP_EFFECTIVE_MAX,
    SENSOR_KEY_TEMP_EFFECTIVE_MIN,
    SENSOR_KEY_TEMP_FORECAST_MAX,
    SENSOR_KEY_TEMP_FORECAST_MIN,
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
    from .data import CoordinatorData, IntegrationConfigEntry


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
        TempCurrentMaxSensor(coordinator),
        TempCurrentMinSensor(coordinator),
        *[HeatProtectionForecastSensor(coordinator, description) for description in HEAT_PROTECTION_FORECAST_SENSOR_DESCRIPTIONS],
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
# TempCurrentMaxSensor
#
class TempCurrentMaxSensor(IntegrationSensor):
    """Sensor that reports the current maximum temperature."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """
        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_TEMP_CURRENT_MAX,
            translation_key=SENSOR_KEY_TEMP_CURRENT_MAX,
            entity_category=EntityCategory.DIAGNOSTIC,
            device_class=SensorDeviceClass.TEMPERATURE,
            # We're not setting state_class (SensorStateClass) to avoid cluttering long-term statistics
            icon="mdi:thermometer-chevron-up",
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> float | None:  # pyright: ignore
        """Return the current maximum temperature.

        Returns:
            Float representing the current maximum temperature in degrees Celsius,
            or None if that is unavailable.
        """
        if self.coordinator.data:
            return self.coordinator.data.temp_current_max
        else:
            return None


#
# TempCurrentMinSensor
#
class TempCurrentMinSensor(IntegrationSensor):
    """Sensor that reports the current minimum temperature."""

    def __init__(self, coordinator: DataUpdateCoordinator) -> None:
        """Initialize the sensor.

        Args:
            coordinator: Provides the data for this sensor
        """
        entity_description = SensorEntityDescription(
            key=SENSOR_KEY_TEMP_CURRENT_MIN,
            translation_key=SENSOR_KEY_TEMP_CURRENT_MIN,
            entity_category=EntityCategory.DIAGNOSTIC,
            device_class=SensorDeviceClass.TEMPERATURE,
            icon="mdi:thermometer-chevron-down",
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        )
        super().__init__(coordinator, entity_description)

    @property
    def native_value(self) -> float | None:  # pyright: ignore
        """Return the current minimum temperature.

        Returns:
            Float representing the current minimum temperature in degrees Celsius,
            or None if that is unavailable.
        """
        if self.coordinator.data:
            return self.coordinator.data.temp_current_min
        else:
            return None


#
# HeatProtectionForecastSensorDescription
#
@dataclass(frozen=True, kw_only=True)
class HeatProtectionForecastSensorDescription(SensorEntityDescription):
    """Describes a diagnostic sensor of the forecast-aware heat protection evaluation."""

    value_fn: Callable[[CoordinatorData], float | None]


# We're not setting state_class (SensorStateClass) to avoid cluttering long-term statistics
HEAT_PROTECTION_FORECAST_SENSOR_DESCRIPTIONS: tuple[HeatProtectionForecastSensorDescription, ...] = (
    HeatProtectionForecastSensorDescription(
        key=SENSOR_KEY_TEMP_EFFECTIVE_MAX,
        translation_key=SENSOR_KEY_TEMP_EFFECTIVE_MAX,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.TEMPERATURE,
        icon="mdi:thermometer-chevron-up",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: data.temp_effective_max,
    ),
    HeatProtectionForecastSensorDescription(
        key=SENSOR_KEY_TEMP_EFFECTIVE_MIN,
        translation_key=SENSOR_KEY_TEMP_EFFECTIVE_MIN,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.TEMPERATURE,
        icon="mdi:thermometer-chevron-down",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: data.temp_effective_min,
    ),
    HeatProtectionForecastSensorDescription(
        key=SENSOR_KEY_TEMP_FORECAST_MAX,
        translation_key=SENSOR_KEY_TEMP_FORECAST_MAX,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.TEMPERATURE,
        icon="mdi:thermometer-chevron-up",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: data.temp_forecast_max,
    ),
    HeatProtectionForecastSensorDescription(
        key=SENSOR_KEY_TEMP_FORECAST_MIN,
        translation_key=SENSOR_KEY_TEMP_FORECAST_MIN,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.TEMPERATURE,
        icon="mdi:thermometer-chevron-down",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: data.temp_forecast_min,
    ),
    HeatProtectionForecastSensorDescription(
        key=SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MAX,
        translation_key=SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MAX,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:scale-balance",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value_fn=lambda data: data.heat_protection_forecast_weight_max,
    ),
    HeatProtectionForecastSensorDescription(
        key=SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MIN,
        translation_key=SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MIN,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:scale-balance",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value_fn=lambda data: data.heat_protection_forecast_weight_min,
    ),
)


#
# HeatProtectionForecastSensor
#
class HeatProtectionForecastSensor(IntegrationSensor):
    """Sensor that reports one value of the forecast-aware heat protection evaluation."""

    entity_description: HeatProtectionForecastSensorDescription

    @property
    def native_value(self) -> float | None:  # pyright: ignore
        """Return the described value, or None if it is unavailable."""

        if self.coordinator.data:
            return self.entity_description.value_fn(self.coordinator.data)
        else:
            return None
