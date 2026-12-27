"""Runtime data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.loader import Integration

    from .coordinator import DataUpdateCoordinator
    from .cover_automation import CoverState


# Type safety: entry.runtime_data will be of type RuntimeData
type IntegrationConfigEntry = ConfigEntry[RuntimeData]


#
# CoordinatorData
#
@dataclass(slots=True)
class CoordinatorData:
    """Type-safe structure for coordinator data.

    This dataclass ensures type safety for all values stored in the coordinator's data.
    It defines the expected types for sensor attributes that are exposed to Home Assistant
    entities.

    The 'covers' field is always required (even if empty dict), while other fields are
    optional and may be None depending on automation state.

    Attributes:
        covers: Dictionary mapping cover entity IDs to their CoverState objects (required)
        sun_azimuth: Current sun azimuth angle in degrees (0° to 360°)
        sun_elevation: Current sun elevation angle in degrees (-90° to +90°)
        temp_current_max: Current maximum temperature forecast in degrees Celsius
        temp_current_min: Current minimum temperature forecast in degrees Celsius
        temp_effective_max: Maximum temperature evaluated for heat protection (today blended with the forecast) in degrees Celsius
        temp_effective_min: Minimum temperature evaluated for heat protection (today blended with the forecast) in degrees Celsius
        temp_forecast_max: Weighted average of the next days' forecast maximum temperatures in degrees Celsius
        temp_forecast_min: Weighted average of the next days' forecast minimum temperatures in degrees Celsius
        heat_protection_forecast_weight_max: Weight of the forecast in temp_effective_max in percent (0 to 100)
        heat_protection_forecast_weight_min: Weight of the forecast in temp_effective_min in percent (0 to 100)
        temp_hot: Whether the temperature is above threshold (hot day indicator)
        weather_sunny: Whether the weather condition is sunny or partly cloudy
    """

    # Required field
    covers: dict[str, CoverState]

    # Optional fields - may be None depending on automation state
    sun_azimuth: float | None = None
    sun_elevation: float | None = None
    temp_current_max: float | None = None
    temp_current_min: float | None = None
    temp_effective_max: float | None = None
    temp_effective_min: float | None = None
    temp_forecast_max: float | None = None
    temp_forecast_min: float | None = None
    heat_protection_forecast_weight_max: float | None = None
    heat_protection_forecast_weight_min: float | None = None
    temp_hot: bool | None = None
    weather_sunny: bool | None = None


@dataclass(slots=True)
class RuntimeData:
    """Data for the integration."""

    coordinator: DataUpdateCoordinator
    integration: Integration
    config: dict[str, Any]
