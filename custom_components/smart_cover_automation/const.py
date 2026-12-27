"""
Constants for smart_cover_automation.

Logging Information:
- INFO includes automation decisions and cover actions
- Set log level to WARNING for configuration issues
- Set log level to ERROR for system failures

Note: Detailed cover position/evaluation calculations are not logged by default.

To enable verbose logging, either use the integration's Options (Verbose logging)
or add this to your configuration.yaml:
logger:
  logs:
    custom_components.smart_cover_automation: debug
"""

from __future__ import annotations

from datetime import timedelta
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, Final

# For static type checking only
if TYPE_CHECKING:
    from .log import Log

# Module-level logger for the integration.
# This is an instance of the custom Log class which wraps Python's standard logger.
# Without an entry_id, log messages have no prefix.
# With an entry_id, messages are prefixed with [xxxxx] to identify the instance.
#
# Note: Imported lazily to avoid circular imports.
#       Instantiated at module load time by _init_logger().
LOGGER: Log

# Config-entry schema version used to identify entries that need migration.
CONFIG_ENTRY_VERSION: Final[int] = 3


#
# _init_logger
#
def _init_logger() -> None:
    """Initialize the module-level LOGGER. Called once at module load time."""

    global LOGGER  # noqa: PLW0603
    try:
        from .log import Log

        LOGGER = Log()
    except ImportError:
        # Fallback for when module is loaded outside package context (e.g., CI tests)
        # Import log.py directly to avoid triggering __init__.py which needs homeassistant
        import importlib.util
        from pathlib import Path

        log_path = Path(__file__).parent / "log.py"
        spec = importlib.util.spec_from_file_location("log", log_path)
        if spec and spec.loader:
            log_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(log_module)
            LOGGER = log_module.Log()
        else:
            raise ImportError("Could not load log.py")


#
# LogSeverity
#
class LogSeverity(Enum):
    """Log severity levels for structured logging."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


DOMAIN: Final[str] = "smart_cover_automation"
INTEGRATION_NAME: Final[str] = "Smart Cover Automation"
DEFAULT_COVER_AZIMUTH: Final[int] = 180

# Per-cover configuration key suffixes
COVER_SFX_AZIMUTH: Final[str] = "cover_azimuth"  # Cover/window azimuth (°)
COVER_SFX_SUN_AZIMUTH_TOLERANCE: Final[str] = "cover_sun_azimuth_tolerance"  # Per-cover override for sun azimuth tolerance (°).
COVER_SFX_SUN_AZIMUTH_TOLERANCE_START: Final[str] = (
    "cover_sun_azimuth_tolerance_start"  # Per-cover override for when sun starts hitting the cover (° before cover azimuth).
)
COVER_SFX_SUN_AZIMUTH_TOLERANCE_END: Final[str] = (
    "cover_sun_azimuth_tolerance_end"  # Per-cover override for when sun stops hitting the cover (° after cover azimuth).
)
COVER_SFX_SUN_ELEVATION_MIN: Final[str] = "cover_sun_elevation_min"  # Per-cover override for minimum sun elevation (°).
COVER_SFX_SUN_ELEVATION_MAX: Final[str] = "cover_sun_elevation_max"  # Per-cover override for maximum sun elevation (°).
COVER_SFX_MAX_CLOSURE: Final[str] = "cover_max_closure"  # Cover maximum closure position (%)
COVER_SFX_MIN_CLOSURE: Final[str] = "cover_min_closure"  # Cover minimum closure position (%)
COVER_SFX_EVENING_CLOSURE_MAX_CLOSURE: Final[str] = (
    "cover_evening_closure_max_closure"  # Cover position (%) used specifically for evening closure.
)
COVER_SFX_WEATHER_HOT_EXTERNAL_CONTROL: Final[str] = "cover_weather_hot_external_control"  # Per-cover hot weather override.
COVER_SFX_TILT_MODE_DAY: Final[str] = "cover_tilt_mode_day"  # Per-cover tilt mode override (day)
COVER_SFX_TILT_MODE_NIGHT: Final[str] = "cover_tilt_mode_night"  # Per-cover tilt mode override (night)
COVER_SFX_TILT_EXTERNAL_VALUE_DAY: Final[str] = "cover_tilt_external_value_day"  # Per-cover externally controlled tilt value (day)
COVER_SFX_TILT_EXTERNAL_VALUE_NIGHT: Final[str] = "cover_tilt_external_value_night"  # Per-cover externally controlled tilt value (night)
COVER_SFX_DAYTIME_STRATEGY: Final[str] = "daytime_strategy"  # Per-cover daytime position strategy override.
COVER_SFX_DAYTIME_EXTERNAL_POSITION: Final[str] = "daytime_external_position"  # Per-cover externally controlled daytime position.
COVER_SFX_WINDOW_SENSORS: Final[str] = "cover_window_sensors"  # Window sensor entity IDs
DAYTIME_STRATEGY_USE_GLOBAL: Final[str] = "use_global"  # UI-only per-cover strategy value that clears the override.

# Per-cover position history configuration
COVER_POSITION_HISTORY_SIZE: Final[int] = 3  # Number of positions to store in history
COVER_AUTOMATION_SETTLE_CYCLES: Final[int] = 2  # Coordinator cycles to tolerate recent automation settling (1 cycle + safety margin).
# A cover that reports opening/closing for longer than this is assumed to be stuck in that state (e.g., because its final
# state report got lost) and is processed again. Real cover movements take well under this duration.
COVER_MOVING_STUCK_TIMEOUT: Final = timedelta(minutes=5)
AUTOMATION_OWNERSHIP_REASON_LOCK: Final[str] = "lock"


#
# LockMode
#
class LockMode(StrEnum):
    """Lock mode enum - single source of truth for all lock mode values."""

    UNLOCKED = "unlocked"
    HOLD_POSITION = "hold_position"
    FORCE_OPEN = "force_open"
    FORCE_CLOSE = "force_close"


#
# TiltMode
#
class EveningClosureMode(StrEnum):
    """Evening closure timing mode."""

    BEFORE_SUNSET = "before_sunset"  # Close a configurable duration before sunset
    AFTER_SUNSET = "after_sunset"  # Close a configurable duration after sunset
    FIXED_TIME = "fixed_time"  # Close at a fixed time of day
    EXTERNAL = "external"  # Close at a time supplied via entity


#
# MorningOpeningMode
#
class MorningOpeningMode(StrEnum):
    """Morning opening timing mode."""

    BEFORE_SUNRISE = "before_sunrise"  # Open a configurable duration before sunrise
    AFTER_SUNRISE = "after_sunrise"  # Open a configurable duration after sunrise
    RELATIVE_TO_SUNRISE = AFTER_SUNRISE
    FIXED_TIME = "fixed_time"  # Open at a fixed time of day
    EXTERNAL = "external"  # Open at a time supplied via entity


#
# BlockedTimeRangeMode
#
class BlockedTimeRangeMode(StrEnum):
    """Blocked time range timing mode."""

    FIXED_TIME = "fixed_time"  # Use the configured start/end times from options
    EXTERNAL = "external"  # Use runtime start/end times supplied via entities


#
# ReopeningMode
#
class ReopeningMode(StrEnum):
    """Automatic reopening behavior after automation-driven closing."""

    ACTIVE = "active"
    PASSIVE = "passive"
    OFF = "off"


#
# DaytimeStrategy
#
class DaytimeStrategy(StrEnum):
    """Target position strategy for normal daytime automation."""

    LET_LIGHT_IN = "let_light_in"
    PRIVACY = "privacy"
    EXTERNAL = "external"


#
# DaytimeMovementDirections
#
class DaytimeMovementDirections(StrEnum):
    """Allowed directions for normal daytime automation."""

    OPEN_ONLY = "open_only"
    CLOSE_ONLY = "close_only"
    OPEN_AND_CLOSE = "open_and_close"


#
# HeatProtectionMode
#
class HeatProtectionMode(StrEnum):
    """How heat protection should interpret weather and sun exposure."""

    OFF = "off"
    AUTO = "auto"
    FORCED_SUNNY_WINDOWS = "forced_sunny_windows"
    FORCED_ALL_WINDOWS = "forced_all_windows"


#
# TiltMode
#
class TiltMode(StrEnum):
    """Tilt angle control mode for covers with tiltable slats."""

    OPEN = "open"  # Horizontal position — let light in (tilt = 100)
    CLOSED = "closed"  # Vertical position — block light (tilt = 0)
    MANUAL = "manual"  # Restore manually set angle after cover movement
    AUTO = "auto"  # Dynamically block direct sunlight (day only)
    EXTERNAL = "external"  # Use a Home Assistant entity to supply the tilt angle
    SET_VALUE = "set_value"  # Fixed user-specified tilt angle


#
# EveningClosureControl
#
class EveningClosureControl(StrEnum):
    """Evening closure behavior (configuration wizard and select entity)."""

    OFF = "off"  # No evening closure
    CLOSE_ONCE = "close_once"  # Close once in the evening; covers may be reopened manually
    CLOSE_AND_KEEP_CLOSED = "close_and_keep_closed"  # Close in the evening and re-close overnight if reopened


#
# TiltControl
#
class TiltControl(StrEnum):
    """When the integration may change the tilt angle (configuration wizard and select entity)."""

    OFF = "off"  # Never change the tilt angle
    DAY_ONLY = "day_only"  # Change the tilt angle during the day only
    NIGHT_ONLY = "night_only"  # Change the tilt angle at night (evening closure) only
    DAY_AND_NIGHT = "day_and_night"  # Change the tilt angle during the day and at night


# Service constants
SERVICE_SET_LOCK: Final[str] = "set_lock"  # Service name for setting lock mode
SERVICE_FIELD_LOCK_MODE: Final[str] = "lock_mode"  # Field name for lock mode parameter

# Entity keys
BINARY_SENSOR_KEY_STATUS: Final[str] = "status"  # Key for the status binary sensor entity
BINARY_SENSOR_KEY_EVENING_CLOSURE: Final[str] = "close_covers_after_sunset"  # Key for the evening closure binary sensor entity
BINARY_SENSOR_KEY_TEMP_HOT: Final[str] = "temp_hot"  # Key for the temp_hot binary sensor entity
BINARY_SENSOR_KEY_WEATHER_SUNNY: Final[str] = "weather_sunny"  # Key for the weather_sunny binary sensor entity
BINARY_SENSOR_KEY_LOCK_ACTIVE: Final[str] = "lock_active"  # Key for the lock active binary sensor entity
SWITCH_KEY_WEATHER_SUNNY_EXTERNAL_CONTROL: Final[str] = (
    "weather_sunny_external_control"  # Key for the weather sunny external control switch entity
)
SWITCH_KEY_WEATHER_HOT_EXTERNAL_CONTROL: Final[str] = (
    "weather_hot_external_control"  # Key for the weather hot external control switch entity
)
SWITCH_KEY_COVER_WEATHER_HOT_EXTERNAL_CONTROL: Final[str] = (
    "cover_weather_hot_external_control"  # Translation key for per-cover hot weather external control switch entities
)
SENSOR_KEY_AUTOMATION_DISABLED_TIME_RANGE: Final[str] = (
    "automation_disabled_time_range"  # Key for the automation disabled time range sensor entity
)
SENSOR_KEY_EVENING_CLOSURE_TIME: Final[str] = "close_covers_after_sunset_delay"  # Key for the evening closure time sensor entity
SENSOR_KEY_EVENING_CLOSURE_MODE: Final[str] = "close_covers_after_sunset_mode"  # Key for the evening closure mode sensor entity
SENSOR_KEY_MORNING_OPENING_TIME: Final[str] = "morning_opening_time"  # Key for the morning opening time sensor entity
SENSOR_KEY_MORNING_OPENING_MODE: Final[str] = "morning_opening_mode"  # Key for the morning opening mode sensor entity
NUMBER_KEY_SUN_AZIMUTH_TOLERANCE: Final[str] = "sun_azimuth_tolerance"  # Key for the sun azimuth tolerance number entity
NUMBER_KEY_COVERS_MAX_CLOSURE: Final[str] = "covers_max_closure"  # Key for the covers maximum closure number entity
NUMBER_KEY_COVERS_MIN_CLOSURE: Final[str] = "covers_min_closure"  # Key for the covers minimum closure number entity
NUMBER_KEY_MANUAL_OVERRIDE_DURATION: Final[str] = "manual_override_duration"  # Key for the manual override duration number entity
NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY: Final[str] = "tilt_external_value_day"  # Key for global external tilt value number entity (day)
NUMBER_KEY_TILT_EXTERNAL_VALUE_NIGHT: Final[str] = "tilt_external_value_night"  # Key for global external tilt value number entity (night)
NUMBER_KEY_DAYTIME_EXTERNAL_POSITION: Final[str] = "daytime_external_position"  # Key for global external daytime position number entity
NUMBER_KEY_COVER_TILT_EXTERNAL_VALUE_DAY: Final[str] = (
    "cover_tilt_external_value_day"  # Translation key for per-cover external tilt value number entities (day)
)
NUMBER_KEY_COVER_TILT_EXTERNAL_VALUE_NIGHT: Final[str] = (
    "cover_tilt_external_value_night"  # Translation key for per-cover external tilt value number entities (night)
)
NUMBER_KEY_COVER_DAYTIME_EXTERNAL_POSITION: Final[str] = (
    "cover_daytime_external_position"  # Translation key for per-cover external daytime position number entities
)
TIME_KEY_MORNING_OPENING_EXTERNAL_TIME: Final[str] = (
    "morning_opening_external_time"  # Key for the global external morning opening time entity
)
TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME: Final[str] = (
    "evening_closure_external_time"  # Key for the global external evening closure time entity
)
TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_START: Final[str] = (
    "automation_disabled_time_range_external_start"  # Key for the global external blocked-time start entity
)
TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_END: Final[str] = (
    "automation_disabled_time_range_external_end"  # Key for the global external blocked-time end entity
)
SENSOR_KEY_SUN_AZIMUTH: Final[str] = "sun_azimuth"  # Key for the sun azimuth sensor entity
SENSOR_KEY_SUN_ELEVATION: Final[str] = "sun_elevation"  # Key for the sun sun_elevation sensor entity
SENSOR_KEY_TEMP_CURRENT_MAX: Final[str] = "temp_current_max"  # Key for the current maximum temperature sensor entity
SENSOR_KEY_TEMP_CURRENT_MIN: Final[str] = "temp_current_min"  # Key for the current minimum temperature sensor entity
SENSOR_KEY_TEMP_EFFECTIVE_MAX: Final[str] = "temp_effective_max"  # Key for the effective maximum temperature sensor entity
SENSOR_KEY_TEMP_EFFECTIVE_MIN: Final[str] = "temp_effective_min"  # Key for the effective minimum temperature sensor entity
SENSOR_KEY_TEMP_FORECAST_MAX: Final[str] = "temp_forecast_max"  # Key for the forecast maximum temperature sensor entity
SENSOR_KEY_TEMP_FORECAST_MIN: Final[str] = "temp_forecast_min"  # Key for the forecast minimum temperature sensor entity
SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MAX: Final[str] = (
    "heat_protection_forecast_weight_max"  # Key for the sensor entity with the forecast weight applied to the maximum temperature
)
SENSOR_KEY_HEAT_PROTECTION_FORECAST_WEIGHT_MIN: Final[str] = (
    "heat_protection_forecast_weight_min"  # Key for the sensor entity with the forecast weight applied to the minimum temperature
)
SENSOR_KEY_LOCK_MODE: Final[str] = "lock_mode"  # Key for the lock mode sensor entity
SELECT_KEY_LOCK_MODE: Final[str] = "lock_mode"  # Key for the lock mode select entity
SELECT_KEY_AUTOMATIC_REOPENING_MODE: Final[str] = "automatic_reopening_mode"  # Key for the automatic reopening mode select entity
SELECT_KEY_HEAT_PROTECTION_MODE: Final[str] = "heat_protection_mode"  # Key for the heat protection mode select entity
SELECT_KEY_EVENING_CLOSURE: Final[str] = "evening_closure"  # Key for the evening closure select entity
SELECT_KEY_TILT_CONTROL: Final[str] = "tilt_control"  # Key for the tilt angle control select entity
LEGACY_OPTION_KEY_EVENING_CLOSURE_KEEP_CLOSED: Final[str] = (
    "close_covers_after_sunset_keep_closed"  # Legacy key, merged into the evening closure setting (config entry v3)
)
LEGACY_OPTION_KEY_TEMPERATURE_THRESHOLD: Final[str] = "temp_threshold"  # Legacy key for the old heat-protection max threshold option
NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD: Final[str] = (
    "daily_max_temperature_threshold"  # Key for the daily max temperature threshold number entity
)
NUMBER_KEY_DAILY_MIN_TEMPERATURE_THRESHOLD: Final[str] = (
    "daily_min_temperature_threshold"  # Key for the daily min temperature threshold number entity
)
NUMBER_KEY_HEAT_PROTECTION_FORECAST_INFLUENCE: Final[str] = (
    "heat_protection_forecast_influence"  # Key for the heat protection forecast influence number entity
)
NUMBER_KEY_SUN_ELEVATION_THRESHOLD: Final[str] = "sun_elevation_threshold"  # Key for the sun elevation threshold number entity
NUMBER_KEY_SUN_ELEVATION_MAX: Final[str] = "sun_elevation_max"  # Key for the maximum sun elevation number entity

# Options flow translation keys
ERROR_INVALID_COVER: Final[str] = "invalid_cover"
ERROR_INVALID_INTEGER: Final[str] = "invalid_integer"
ERROR_INVALID_WEATHER_ENTITY: Final[str] = "invalid_weather_entity"
ERROR_NO_COVERS: Final[str] = "no_covers"
ERROR_NO_WEATHER_ENTITY: Final[str] = "no_weather_entity"
STEP_2_SECTION_AZIMUTH: Final[str] = "section_azimuth"
STEP_2_SECTION_SUN_AZIMUTH_TOLERANCE_START: Final[str] = "section_sun_azimuth_tolerance_start"
STEP_2_SECTION_SUN_AZIMUTH_TOLERANCE_END: Final[str] = "section_sun_azimuth_tolerance_end"
STEP_2_SECTION_SUN_ELEVATION_MIN: Final[str] = "section_sun_elevation_min"
STEP_2_SECTION_SUN_ELEVATION_MAX: Final[str] = "section_sun_elevation_max"
STEP_3_SECTION_DAYTIME_STRATEGY: Final[str] = "section_daytime_strategy"
STEP_4_SECTION_MAX_CLOSURE: Final[str] = "section_max_closure"
STEP_4_SECTION_MIN_CLOSURE: Final[str] = "section_min_closure"
STEP_4_SECTION_EVENING_MAX_CLOSURE: Final[str] = "section_evening_max_closure"
STEP_5_SECTION_TILT_DAY: Final[str] = "section_tilt_day"
STEP_5_SECTION_TILT_NIGHT: Final[str] = "section_tilt_night"
STEP_6_SECTION_ADDITIONAL_SETTINGS: Final[str] = "section_additional_settings"
STEP_6_SECTION_WINDOW_SENSORS: Final[str] = "section_window_sensors"
STEP_7_SECTION_TIME_RANGE: Final[str] = "section_time_range"
STEP_7_SECTION_CLOSE_AFTER_SUNSET: Final[str] = "section_close_after_sunset"

# Home Assistant string literals
HA_OPTIONS: Final[str] = "options"
HA_SUN_ATTR_AZIMUTH: Final[str] = "azimuth"
HA_SUN_ATTR_ELEVATION: Final[str] = "elevation"
HA_SUN_ENTITY_ID: Final[str] = "sun.sun"
HA_SUN_STATE_BELOW_HORIZON: Final[str] = "below_horizon"
HA_WEATHER_COND_SUNNY: Final[str] = "sunny"
HA_WEATHER_COND_PARTCLOUDY: Final[str] = "partlycloudy"

# Weather conditions that indicate sunny conditions
WEATHER_SUNNY_CONDITIONS: Final[tuple[str, ...]] = (
    HA_WEATHER_COND_SUNNY,
    HA_WEATHER_COND_PARTCLOUDY,
)

# Home Assistant cover positions
COVER_POS_FULLY_OPEN: Final = 100
COVER_POS_FULLY_CLOSED: Final = 0
MAX_TILT_DELAY_SECONDS: Final = 86_400
OPTION_KEY_TILT_DELAYS_IN_SECONDS: Final = "tilt_delays_in_seconds"

# Coordinator
UPDATE_INTERVAL: Final = timedelta(seconds=60)

# Forecast-aware heat protection
HEAT_PROTECTION_FORECAST_HORIZON_DAYS: Final[int] = 3  # Number of future days considered after the evaluated day
HEAT_PROTECTION_FORECAST_INFLUENCE_MIN: Final[int] = 0  # Minimum forecast influence (%)
HEAT_PROTECTION_FORECAST_INFLUENCE_MAX: Final[int] = 100  # Maximum forecast influence (%)
HEAT_PROTECTION_FORECAST_INFLUENCE_STEP: Final[int] = 5  # Step size of the forecast influence slider (%)
DEFAULT_HEAT_PROTECTION_FORECAST_INFLUENCE: Final[int] = 0  # By default, only the current day is evaluated
# Relative weights of the future days (+1, +2, +3)
HEAT_PROTECTION_FORECAST_DAY_WEIGHTS: Final[tuple[float, float, float]] = (3.0, 2.0, 1.0)
HEAT_PROTECTION_FORECAST_MAX_SHARE: Final[float] = 2.0 / 3.0  # Total forecast weight at maximum influence (3:3:2:1 across all days)
HEAT_PROTECTION_TEMPERATURE_TOLERANCE: Final[float] = 1e-9  # Absorbs floating-point rounding noise in threshold comparisons (°C)
FRACTION_TO_PERCENT: Final[float] = 100.0  # Conversion factor from fractions (0..1) to percentages

MAX_COVER_MOVEMENT_STAGGER_DELAY_SECONDS: Final[int] = 3600
SUNSET_CLOSING_WINDOW_MINUTES: Final[int] = 10  # Duration of the evening closure window

# Logbook service/translation keys
SERVICE_LOGBOOK_ENTRY: Final[str] = "logbook_entry"
TRANSL_LOGBOOK_TEMPLATE_COVER_MOVEMENT: Final[str] = "template_cover_movement"
TRANSL_LOGBOOK_VERB_OPENING: Final[str] = "verb_opening"
TRANSL_LOGBOOK_VERB_CLOSING: Final[str] = "verb_closing"
TRANSL_LOGBOOK_REASON_HEAT_PROTECTION: Final[str] = "reason_heat_protection"
TRANSL_LOGBOOK_REASON_END_HEAT_PROTECTION: Final[str] = "reason_end_heat_protection"
TRANSL_LOGBOOK_REASON_END_MANUAL_OVERRIDE: Final[str] = "reason_end_manual_override"
TRANSL_LOGBOOK_REASON_LET_LIGHT_IN: Final[str] = "reason_let_light_in"
TRANSL_LOGBOOK_REASON_DAYTIME_PRIVACY: Final[str] = "reason_daytime_privacy"
TRANSL_LOGBOOK_REASON_DAYTIME_EXTERNAL_CONTROL: Final[str] = "reason_daytime_external_control"
TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET: Final[str] = "reason_close_after_sunset"
TRANSL_LOGBOOK_REASON_END_EVENING_CLOSURE: Final[str] = "reason_end_evening_closure"
TRANSL_LOGBOOK_REASON_KEEP_CLOSED_AFTER_EVENING_CLOSURE: Final[str] = "reason_keep_closed_after_evening_closure"
TRANSL_ATTR_NAME: Final[str] = "name"
TRANSL_KEY_SERVICES: Final[str] = "services"
TRANSL_KEY_FIELDS: Final[str] = "fields"

# hass.data keys
DATA_COORDINATORS: Final[str] = "coordinators"

# Persistent runtime-state storage
STORAGE_VERSION: Final[int] = 1
STORAGE_KEY_AUTOMATION_STATE: Final[str] = "automation_state"
STORAGE_KEY_AUTOMATION_CLOSED_MARKERS: Final[str] = "automation_closed_markers"
STORAGE_KEY_AUTOMATION_MANAGED_STATES: Final[str] = "automation_managed_states"
STORAGE_KEY_CURRENT_DAY_TEMPERATURE_EXTREMA: Final[str] = "current_day_temperature_extrema"
STORAGE_SAVE_DELAY_SECONDS: Final[int] = 1

# Initialize the module-level logger
_init_logger()
