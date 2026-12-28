"""
Custom integration to smartly automate window covers with Home Assistant.

For more details about this integration, please refer to
https://github.com/helgeklein/ha-smart_cover_automation
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from functools import partial
from inspect import isawaitable
from typing import TYPE_CHECKING, Any, Final, cast

from homeassistant.const import ATTR_ENTITY_ID, Platform  # pyright: ignore[reportMissingImports]
from homeassistant.core import ServiceCall  # pyright: ignore[reportMissingImports]
from homeassistant.helpers import entity_registry as er  # pyright: ignore[reportMissingImports]
from homeassistant.loader import async_get_loaded_integration  # pyright: ignore[reportMissingImports]

from . import const
from .config import CONF_SPECS, ConfKeys, evening_closure_from_legacy_options, is_runtime_configurable_key
from .config_flow import OptionsFlowHandler
from .const import (
    COVER_SFX_DAYTIME_EXTERNAL_POSITION,
    COVER_SFX_DAYTIME_STRATEGY,
    COVER_SFX_TILT_EXTERNAL_VALUE_DAY,
    COVER_SFX_TILT_EXTERNAL_VALUE_NIGHT,
    DATA_COORDINATORS,
    DOMAIN,
    HA_OPTIONS,
    INTEGRATION_NAME,
    LEGACY_OPTION_KEY_TEMPERATURE_THRESHOLD,
    LOGGER,
    NUMBER_KEY_COVERS_MAX_CLOSURE,
    NUMBER_KEY_COVERS_MIN_CLOSURE,
    NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD,
    NUMBER_KEY_DAYTIME_EXTERNAL_POSITION,
    NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY,
    NUMBER_KEY_TILT_EXTERNAL_VALUE_NIGHT,
    SERVICE_FIELD_LOCK_MODE,
    SERVICE_LOGBOOK_ENTRY,
    SERVICE_SET_LOCK,
    TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_END,
    TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_START,
    TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME,
    TIME_KEY_MORNING_OPENING_EXTERNAL_TIME,
    TRANSL_LOGBOOK_REASON_HEAT_PROTECTION,
    TRANSL_LOGBOOK_VERB_OPENING,
)
from .coordinator import DataUpdateCoordinator
from .data import RuntimeData
from .log import Log
from .util import cover_supports_tilt

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant  # pyright: ignore[reportMissingImports]

    from .data import IntegrationConfigEntry

# List of platforms provided by this integration
PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

REMOVED_ENTITY_UNIQUE_ID_KEYS: Final[tuple[str, ...]] = (
    "nighttime_block_opening",
    NUMBER_KEY_COVERS_MAX_CLOSURE,
    NUMBER_KEY_COVERS_MIN_CLOSURE,
    "temp_current_max",
    "temp_current_min",
    # Forecast diagnostics briefly available on main before sensor consolidation.
    "temp_effective_max",
    "temp_effective_min",
    "temp_forecast_max",
    "temp_forecast_min",
    "heat_protection_forecast_weight_max",
    "heat_protection_forecast_weight_min",
)


#
# _get_entry_options_dict
#
def _get_entry_options_dict(entry: IntegrationConfigEntry) -> dict[str, Any]:
    """Return config entry options as a plain dict."""

    raw_options = getattr(entry, HA_OPTIONS, None)
    if isinstance(raw_options, Mapping):
        return dict(raw_options)
    return {}


async def async_migrate_entry(hass: HomeAssistant, entry: IntegrationConfigEntry) -> bool:
    """Migrate a config entry to the current schema version."""

    if entry.version > const.CONFIG_ENTRY_VERSION:
        return False

    if entry.version == const.CONFIG_ENTRY_VERSION:
        return True

    updated_options = _get_entry_options_dict(entry)

    # v1 → v2: daytime movement directions were introduced; keep the previous behavior
    if entry.version < 2:
        updated_options.setdefault(
            ConfKeys.DAYTIME_MOVEMENT_DIRECTIONS.value,
            const.DaytimeMovementDirections.OPEN_ONLY,
        )

    # v2 → v3: the evening closure on/off switch and "keep covers closed" were merged into one setting
    if entry.version < 3:
        _migrate_evening_closure_options(updated_options)

    hass.config_entries.async_update_entry(
        entry,
        options=updated_options,
        version=const.CONFIG_ENTRY_VERSION,
    )
    return True


#
# _migrate_evening_closure_options
#
def _migrate_evening_closure_options(options: dict[str, Any]) -> None:
    """Merge the legacy evening closure on/off and keep-closed options into the evening closure setting.

    Modifies options in place. Entries that never configured evening closure keep using the default.
    """

    legacy_keep_closed = options.pop(const.LEGACY_OPTION_KEY_EVENING_CLOSURE_KEEP_CLOSED, None)
    legacy_enabled = options.get(ConfKeys.EVENING_CLOSURE.value)
    if legacy_enabled is None:
        return

    options[ConfKeys.EVENING_CLOSURE.value] = evening_closure_from_legacy_options(legacy_enabled, legacy_keep_closed)


#
# _get_valid_external_tilt_value_keys
#
def _get_valid_external_tilt_value_keys(hass: HomeAssistant, entry: IntegrationConfigEntry) -> set[str]:
    """Return the external tilt value keys that should exist for this entry."""

    options = _get_entry_options_dict(entry)
    covers = tuple(options.get(ConfKeys.COVERS.value, ()))
    valid_keys: set[str] = set()

    if options.get(ConfKeys.TILT_MODE_DAY.value) == const.TiltMode.EXTERNAL:
        valid_keys.add(NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY)

    if options.get(ConfKeys.TILT_MODE_NIGHT.value) == const.TiltMode.EXTERNAL:
        valid_keys.add(NUMBER_KEY_TILT_EXTERNAL_VALUE_NIGHT)

    for cover in covers:
        supports_tilt = cover_supports_tilt(hass, cover)
        if supports_tilt is False:
            continue

        if options.get(f"{cover}_{const.COVER_SFX_TILT_MODE_DAY}") == const.TiltMode.EXTERNAL:
            valid_keys.add(f"{cover}_{COVER_SFX_TILT_EXTERNAL_VALUE_DAY}")
        if options.get(f"{cover}_{const.COVER_SFX_TILT_MODE_NIGHT}") == const.TiltMode.EXTERNAL:
            valid_keys.add(f"{cover}_{COVER_SFX_TILT_EXTERNAL_VALUE_NIGHT}")

    return valid_keys


#
# _is_external_tilt_value_key
#
def _is_external_tilt_value_key(key: str) -> bool:
    """Return whether the key stores an external tilt value."""

    return key in (NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY, NUMBER_KEY_TILT_EXTERNAL_VALUE_NIGHT) or key.endswith(
        (f"_{COVER_SFX_TILT_EXTERNAL_VALUE_DAY}", f"_{COVER_SFX_TILT_EXTERNAL_VALUE_NIGHT}")
    )


def _get_valid_external_daytime_position_keys(entry: IntegrationConfigEntry) -> set[str]:
    """Return external daytime-position keys required by the active strategies."""

    options = _get_entry_options_dict(entry)
    covers = tuple(options.get(ConfKeys.COVERS.value, ()))
    valid_keys: set[str] = set()
    if options.get(ConfKeys.DAYTIME_STRATEGY.value) == const.DaytimeStrategy.EXTERNAL:
        valid_keys.add(NUMBER_KEY_DAYTIME_EXTERNAL_POSITION)

    for cover in covers:
        if options.get(f"{cover}_{COVER_SFX_DAYTIME_STRATEGY}") == const.DaytimeStrategy.EXTERNAL:
            valid_keys.add(f"{cover}_{COVER_SFX_DAYTIME_EXTERNAL_POSITION}")

    return valid_keys


def _is_external_daytime_position_key(key: str) -> bool:
    """Return whether the key stores an external daytime cover position."""

    return key == NUMBER_KEY_DAYTIME_EXTERNAL_POSITION or key.endswith(f"_{COVER_SFX_DAYTIME_EXTERNAL_POSITION}")


#
# _get_valid_external_morning_opening_keys
#
def _get_valid_external_morning_opening_keys(entry: IntegrationConfigEntry) -> set[str]:
    """Return the external morning opening time keys that should exist for this entry."""

    options = _get_entry_options_dict(entry)
    if options.get(ConfKeys.MORNING_OPENING_MODE.value) == const.MorningOpeningMode.EXTERNAL:
        return {TIME_KEY_MORNING_OPENING_EXTERNAL_TIME}

    return set()


#
# _get_valid_external_evening_closure_keys
#
def _get_valid_external_evening_closure_keys(entry: IntegrationConfigEntry) -> set[str]:
    """Return the external evening closure time keys that should exist for this entry."""

    options = _get_entry_options_dict(entry)
    if options.get(ConfKeys.EVENING_CLOSURE_MODE.value) == const.EveningClosureMode.EXTERNAL:
        return {TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME}

    return set()


#
# _get_valid_external_blocked_time_range_keys
#
def _get_valid_external_blocked_time_range_keys(entry: IntegrationConfigEntry) -> set[str]:
    """Return the external blocked time range keys that should exist for this entry."""

    options = _get_entry_options_dict(entry)
    if options.get(ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value) == const.BlockedTimeRangeMode.EXTERNAL:
        return {
            TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_START,
            TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_END,
        }

    return set()


#
# _is_external_morning_opening_key
#
def _is_external_morning_opening_key(key: str) -> bool:
    """Return whether the key stores an external morning opening time."""

    return key == TIME_KEY_MORNING_OPENING_EXTERNAL_TIME


#
# _is_external_evening_closure_key
#
def _is_external_evening_closure_key(key: str) -> bool:
    """Return whether the key stores an external evening closure time."""

    return key == TIME_KEY_EVENING_CLOSURE_EXTERNAL_TIME


#
# _is_external_blocked_time_range_key
#
def _is_external_blocked_time_range_key(key: str) -> bool:
    """Return whether the key stores an external blocked-time boundary."""

    return key in (
        TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_START,
        TIME_KEY_AUTOMATION_DISABLED_TIME_RANGE_EXTERNAL_END,
    )


#
# _async_migrate_tilt_delays_to_seconds
#
async def _async_migrate_tilt_delays_to_seconds(hass: HomeAssistant, entry: IntegrationConfigEntry) -> None:
    """Migrate the tilt-to-cover reopening delay from minutes to seconds."""

    current_options = _get_entry_options_dict(entry)
    if current_options.get(const.OPTION_KEY_TILT_DELAYS_IN_SECONDS) is True:
        return

    updated_options = dict(current_options)
    delay_key = ConfKeys.TILT_OPEN_TO_COVER_OPEN_DELAY.value
    legacy_delay = updated_options.get(delay_key)
    if legacy_delay is not None:
        try:
            updated_options[delay_key] = int(legacy_delay) * 60
        except TypeError, ValueError:
            # Preserve malformed values for normal configuration validation.
            pass

    updated_options[const.OPTION_KEY_TILT_DELAYS_IN_SECONDS] = True
    hass.config_entries.async_update_entry(entry, options=updated_options)


#
# _async_migrate_temperature_threshold_keys
#
async def _async_migrate_temperature_threshold_keys(hass: HomeAssistant, entry: IntegrationConfigEntry) -> None:
    """Migrate renamed heat-protection threshold options and entity unique IDs.

    Keep this migration while direct upgrades from versions that still stored the
    legacy ``temp_threshold`` option or entity unique ID are supported. Once such
    upgrades are no longer supported, this migration and the related legacy
    fallback in config resolution can be removed together.
    """

    logger = Log(entry_id=entry.entry_id)
    current_options = _get_entry_options_dict(entry)
    updated_options = dict(current_options)
    changed = False
    default_daily_min_threshold = CONF_SPECS[ConfKeys.DAILY_MIN_TEMPERATURE_THRESHOLD].default

    if LEGACY_OPTION_KEY_TEMPERATURE_THRESHOLD in updated_options:
        legacy_value = updated_options.pop(LEGACY_OPTION_KEY_TEMPERATURE_THRESHOLD)
        if ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value not in updated_options:
            updated_options[ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value] = legacy_value
        changed = True

    if ConfKeys.DAILY_MIN_TEMPERATURE_THRESHOLD.value not in updated_options:
        updated_options[ConfKeys.DAILY_MIN_TEMPERATURE_THRESHOLD.value] = default_daily_min_threshold
        changed = True

    if changed:
        logger.info("Migrating temperature threshold options to daily max/min heat protection")
        hass.config_entries.async_update_entry(entry, options=updated_options)

    try:
        registry = er.async_get(hass)
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        logger.debug("Skipping temperature threshold entity migration for entry %s: %s", entry.entry_id, err)
        return

    old_unique_ids = {
        f"{entry.entry_id}_{LEGACY_OPTION_KEY_TEMPERATURE_THRESHOLD}",
        f"{const.DOMAIN}_{LEGACY_OPTION_KEY_TEMPERATURE_THRESHOLD}",
    }
    new_unique_id = f"{entry.entry_id}_{NUMBER_KEY_DAILY_MAX_TEMPERATURE_THRESHOLD}"

    for entity in entries:
        if entity.unique_id not in old_unique_ids:
            continue

        logger.info(
            "Migrating entity %s unique_id from %s to %s",
            entity.entity_id,
            entity.unique_id,
            new_unique_id,
        )
        try:
            registry.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)
        except ValueError as err:
            logger.warning("Could not migrate temperature threshold entity unique_id for %s: %s", entity.entity_id, err)
        except Exception as err:
            logger.warning(
                "Unexpected error migrating temperature threshold entity unique_id for %s: %s",
                entity.entity_id,
                err,
            )


#
# _async_migrate_unique_ids
#
async def _async_migrate_unique_ids(hass: HomeAssistant, entry: IntegrationConfigEntry) -> None:
    """Migrate legacy unique IDs to the new format (entry_id based).

    Old format: {DOMAIN}_{key} (e.g. smart_cover_automation_status)
    New format: {entry_id}_{key} (e.g. 1a2b3c4d_status)

    This preserves the user-facing entity_id while allowing multiple instances.
    """
    logger = Log(entry_id=entry.entry_id)

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)

    # Filter for entities that need migration to avoid unnecessary logging on every boot
    legacy_candidates = [entity for entity in entries if entity.unique_id.startswith(f"{const.DOMAIN}_")]

    if not legacy_candidates:
        return

    logger.info(
        "Starting unique ID migration for entry %s. Found %d entities to migrate.",
        entry.entry_id,
        len(legacy_candidates),
    )

    migrated_count = 0
    for entity in legacy_candidates:
        old_unique_id = entity.unique_id
        # Extract key part
        key = old_unique_id.replace(f"{const.DOMAIN}_", "", 1)
        new_unique_id = f"{entry.entry_id}_{key}"

        logger.info(f"Migrating entity {entity.entity_id} unique_id from {old_unique_id} to {new_unique_id}")
        try:
            registry.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)
            migrated_count += 1
        except ValueError as err:
            # Collision detected. The new ID might be taken by an orphaned entity.
            # Derive domain from entity_id (safe way)
            entity_domain = entity.entity_id.split(".", 1)[0]

            # Check who owns the new unique_id
            existing_entity_id = registry.async_get_entity_id(entity_domain, entity.platform, new_unique_id)

            collision_resolved = False
            if existing_entity_id:
                logger.warning(
                    "Collision detected while migrating %s to %s. Existing owner: %s",
                    entity.entity_id,
                    new_unique_id,
                    existing_entity_id,
                )
                existing_entry = registry.async_get(existing_entity_id)
                # If the blocking entity has no config entry connected, it's an orphan/zombie
                if existing_entry and existing_entry.config_entry_id is None:
                    logger.warning(
                        "Found orphaned entity %s blocking migration to %s. Removing it.",
                        existing_entity_id,
                        new_unique_id,
                    )
                    registry.async_remove(existing_entity_id)
                    # Retry migration
                    try:
                        registry.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)
                        migrated_count += 1
                        collision_resolved = True
                    except ValueError as retry_err:
                        logger.error("Migration retry failed for %s: %s", entity.entity_id, retry_err)
            else:
                logger.warning(
                    f"Collaboration collision detected for {entity.entity_id} but no blocking entity found in registry query: {err}"
                )

            if not collision_resolved:
                # If we get here, it's a real conflict we can't auto-resolve
                logger.warning(f"Error migrating unique_id for {entity.entity_id}: {err}")
        except Exception as err:
            logger.error(f"Unexpected error migrating {entity.entity_id}: {err}")

    logger.info(f"Finished unique ID migration. Migrated {migrated_count} entities.")


#
# _async_remove_stale_registry_entities
#
async def _async_remove_stale_registry_entities(hass: HomeAssistant, entry: IntegrationConfigEntry) -> None:
    """Remove entity-registry entries for entities intentionally retired from the integration.

    Existing installations can keep registry entries for removed entities, which
    then show up in Home Assistant as unavailable. Remove only the known retired
    entities for this config entry so upgrades stay clean without touching any
    active entities.
    """

    logger = Log(entry_id=entry.entry_id)

    try:
        registry = er.async_get(hass)
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        logger.debug("Skipping stale entity-registry cleanup for entry %s: %s", entry.entry_id, err)
        return

    removed_unique_ids = {f"{entry.entry_id}_{key}" for key in REMOVED_ENTITY_UNIQUE_ID_KEYS} | {
        f"{const.DOMAIN}_{key}" for key in REMOVED_ENTITY_UNIQUE_ID_KEYS
    }

    stale_entries = [entity for entity in entries if entity.unique_id in removed_unique_ids]
    valid_external_tilt_value_keys = _get_valid_external_tilt_value_keys(hass, entry)
    valid_external_daytime_position_keys = _get_valid_external_daytime_position_keys(entry)
    valid_external_morning_opening_keys = _get_valid_external_morning_opening_keys(entry)
    valid_external_evening_closure_keys = _get_valid_external_evening_closure_keys(entry)
    valid_external_blocked_time_range_keys = _get_valid_external_blocked_time_range_keys(entry)
    valid_auto_managed_keys = (
        valid_external_tilt_value_keys
        | valid_external_daytime_position_keys
        | valid_external_morning_opening_keys
        | valid_external_evening_closure_keys
        | valid_external_blocked_time_range_keys
    )
    valid_auto_managed_unique_ids = {f"{entry.entry_id}_{key}" for key in valid_auto_managed_keys}
    stale_entries.extend(
        entity
        for entity in entries
        if entity.unique_id.startswith(f"{entry.entry_id}_")
        and (
            _is_external_tilt_value_key(entity.unique_id.removeprefix(f"{entry.entry_id}_"))
            or _is_external_daytime_position_key(entity.unique_id.removeprefix(f"{entry.entry_id}_"))
            or _is_external_morning_opening_key(entity.unique_id.removeprefix(f"{entry.entry_id}_"))
            or _is_external_evening_closure_key(entity.unique_id.removeprefix(f"{entry.entry_id}_"))
            or _is_external_blocked_time_range_key(entity.unique_id.removeprefix(f"{entry.entry_id}_"))
        )
        and entity.unique_id not in valid_auto_managed_unique_ids
    )

    current_options = _get_entry_options_dict(entry)
    stale_auto_managed_option_keys = {
        key
        for key in current_options
        if _is_external_tilt_value_key(key)
        or _is_external_daytime_position_key(key)
        or _is_external_morning_opening_key(key)
        or _is_external_evening_closure_key(key)
        or _is_external_blocked_time_range_key(key)
    } - valid_auto_managed_keys
    if stale_auto_managed_option_keys:
        updated_options = dict(current_options)
        for key in stale_auto_managed_option_keys:
            updated_options.pop(key, None)
        hass.config_entries.async_update_entry(entry, options=updated_options)

    if not stale_entries:
        return

    logger.info(
        "Removing %d stale entity-registry entries for entry %s.",
        len(stale_entries),
        entry.entry_id,
    )

    for entity in stale_entries:
        logger.info("Removing stale entity-registry entry %s (%s)", entity.entity_id, entity.unique_id)
        try:
            registry.async_remove(entity.entity_id)
        except (AttributeError, KeyError, TypeError, ValueError) as err:
            logger.warning("Failed to remove stale entity-registry entry %s: %s", entity.entity_id, err)


#
# _async_register_lock_service
#
async def _async_register_lock_service(hass: HomeAssistant) -> None:
    """Register the set_lock service.

    Args:
        hass: Home Assistant instance
    """
    import probatio as vol  # pyright: ignore[reportMissingImports]
    from homeassistant.helpers import config_validation as cv  # pyright: ignore[reportMissingImports]
    from homeassistant.helpers import service  # pyright: ignore[reportMissingImports]

    #
    # async_handle_set_lock
    #
    async def async_handle_set_lock(call: ServiceCall) -> None:
        """Handle set_lock service call.

        Args:
            call: Service call with lock_mode parameter
        """
        lock_mode = call.data[SERVICE_FIELD_LOCK_MODE]

        # Extract target config entry IDs from the service call (if any)
        extracted_target_entry_ids = service.async_extract_config_entry_ids(call)
        if isawaitable(extracted_target_entry_ids):
            target_entry_ids = await cast(Any, extracted_target_entry_ids)
        else:
            target_entry_ids = cast(set[str], extracted_target_entry_ids)

        LOGGER.info(f"Service call: set_lock(lock_mode={lock_mode}, targets={len(target_entry_ids)})")

        # Validate lock mode
        valid_modes = [mode.value for mode in const.LockMode]

        if lock_mode not in valid_modes:
            LOGGER.error(f"Invalid lock mode: {lock_mode}. Valid modes: {valid_modes}")
            raise ValueError(f"Invalid lock mode: {lock_mode}")

        # Resolve coordinators
        domain_data = hass.data.get(DOMAIN, {})
        coordinators = domain_data.get(DATA_COORDINATORS, {})

        if not coordinators:
            LOGGER.warning("Set lock service called but no coordinators are registered")
            return

        # Determine which coordinators to update
        if target_entry_ids:
            # Apply only to targeted instances
            target_coordinators = [coordinators[entry_id] for entry_id in target_entry_ids if entry_id in coordinators]
        else:
            # No target specified -> Apply to ALL instances (global broadcast)
            target_coordinators = list(coordinators.values())

        if not target_coordinators:
            LOGGER.warning(
                "Set lock service: No matching coordinators found for targets: %s",
                target_entry_ids,
            )
            return

        # Apply lock mode to all targeted coordinators
        for coordinator in target_coordinators:
            await coordinator.async_set_lock_mode(lock_mode)

    # Define service schema
    set_lock_schema = vol.Schema(
        {
            vol.Required(SERVICE_FIELD_LOCK_MODE): cv.string,
            vol.Optional(ATTR_ENTITY_ID): cv.entity_ids,
        }
    )

    # Register service (only if not already registered)
    if not hass.services.has_service(DOMAIN, SERVICE_SET_LOCK):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_LOCK,
            async_handle_set_lock,
            schema=set_lock_schema,
        )
        LOGGER.debug("Set lock service registered")


#
# _handle_logbook_entry_service
#
async def _handle_logbook_entry_service(hass: HomeAssistant, call: ServiceCall) -> None:
    """Handle service calls that create logbook entries.

    This service is registered once per Home Assistant instance and routes
    logbook entry requests to the appropriate coordinator based on:
    1. Explicit config_entry_id (if provided)
    2. Cover entity_id match
    3. First available coordinator (fallback)
    """
    domain_state = hass.data.get(DOMAIN) or {}
    registered_coordinators = domain_state.get(DATA_COORDINATORS, {})

    if not registered_coordinators:
        LOGGER.warning("Logbook service called but no coordinators are registered")
        return

    entity_id = call.data.get("entity_id")
    target_position = call.data.get("target_position")

    if entity_id is None or target_position is None:
        LOGGER.warning("Logbook service requires 'entity_id' and 'target_position'")
        return

    try:
        target_pos_int = int(target_position)
    except TypeError, ValueError:
        LOGGER.warning("Invalid target_position '%s' provided to logbook service", target_position)
        return

    verb_key = call.data.get("verb_key", TRANSL_LOGBOOK_VERB_OPENING)
    reason_key = call.data.get("reason_key", TRANSL_LOGBOOK_REASON_HEAT_PROTECTION)

    coordinator_for_call: DataUpdateCoordinator | None = None

    # Optional explicit config entry targeting
    config_entry_id = call.data.get("config_entry_id")
    if config_entry_id:
        coordinator_for_call = registered_coordinators.get(config_entry_id)

    # Try to match coordinator by cover entity if still unresolved
    if coordinator_for_call is None:
        for candidate in registered_coordinators.values():
            if candidate is None:
                continue
            covers = {} if candidate.data is None else candidate.data.covers
            if entity_id in covers:
                coordinator_for_call = candidate
                break

    # Fall back to the first available coordinator
    if coordinator_for_call is None:
        coordinator_for_call = next(iter(registered_coordinators.values()), None)

    if coordinator_for_call is None:
        LOGGER.warning("Logbook service could not locate an active coordinator")
        return

    await coordinator_for_call._ha_interface.add_logbook_entry(
        verb_key=verb_key,
        entity_id=entity_id,
        reason_key=reason_key,
        target_pos=target_pos_int,
    )


#
# async_setup_entry
#
async def async_setup_entry(
    hass: HomeAssistant,
    entry: IntegrationConfigEntry,
) -> bool:
    """Main init function to set up the integration.

    This function is called by Home Assistant during:
    - Initial setup of the integration via the UI (after the user completes the config flow)
    - Integration reload (via UI or when config options change)
    - HA restart

    What this function does:
    - Creates the coordinator
    - Merges config + options
    - Stores runtime data on the entry
    - Starts the coordinator
    - Sets up platforms
    - Sets up the reload listener
    """
    logger = Log(entry_id=entry.entry_id)

    # Configure logging level early to capture setup/migration logs
    options = dict(getattr(entry, HA_OPTIONS, {}) or {})
    if options.get(ConfKeys.VERBOSE_LOGGING.value, False):
        logger.setLevel(logging.DEBUG)
        logger.debug("Verbose logging enabled by configuration (early setup)")

    logger.info("Starting integration setup")

    try:
        await _async_migrate_tilt_delays_to_seconds(hass, entry)
        await _async_migrate_temperature_threshold_keys(hass, entry)

        # Migrate unique IDs if needed
        await _async_migrate_unique_ids(hass, entry)

        # Remove registry entries for entities that no longer exist in this integration.
        await _async_remove_stale_registry_entities(hass, entry)

        # Create the coordinator
        coordinator = DataUpdateCoordinator(hass, entry)

        # Get configuration from options (all user settings are stored in options)
        merged_config = dict(getattr(entry, HA_OPTIONS, {}) or {})

        # Store the config in the coordinator for comparison during reload
        coordinator._merged_config = merged_config

        # Store shared state
        entry.runtime_data = RuntimeData(
            coordinator,
            async_get_loaded_integration(hass, entry.domain),
            merged_config,
        )

        restore_result = coordinator.async_restore_runtime_state()
        if isawaitable(restore_result):
            await restore_result

        # Track coordinator references for service handling
        domain_data = hass.data.setdefault(DOMAIN, {})
        coordinators = domain_data.setdefault(DATA_COORDINATORS, {})
        coordinators[entry.entry_id] = coordinator

        # Register services once per hass instance
        if not hass.services.has_service(DOMAIN, SERVICE_LOGBOOK_ENTRY):
            hass.services.async_register(
                DOMAIN,
                SERVICE_LOGBOOK_ENTRY,
                partial(_handle_logbook_entry_service, hass),
            )

        # Register lock service
        await _async_register_lock_service(hass)

        # Call each platform's async_setup_entry()
        logger.debug(f"Setting up platforms: {PLATFORMS}")
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

        # Trigger initial coordinator refresh after platforms are set up
        # This ensures all entities are registered before the first state update
        logger.debug("Starting initial coordinator refresh")
        await coordinator.async_config_entry_first_refresh()

        # Register the update listener
        entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    except (OSError, ValueError, TypeError) as err:
        # "Expected" errors: only log an error message
        logger.error(f"Failed to set up {INTEGRATION_NAME} integration: {err}")
        return False
    except (ImportError, AttributeError, KeyError) as err:
        # "Unexpected" errors: log exception with stack trace
        logger.exception(f"Error during {INTEGRATION_NAME} setup: {err}")
        return False
    except Exception as err:
        # "Unexpected" errors: log exception with stack trace
        logger.exception(f"Error during {INTEGRATION_NAME} setup: {err}")
        return False
    else:
        logger.info(f"{INTEGRATION_NAME} integration setup completed")
        return True


#
# async_get_options_flow
#
async def async_get_options_flow(entry: IntegrationConfigEntry) -> OptionsFlowHandler:
    """Return the options flow for this handler.

    This function is called by Home Assistant when:
    - The user clicks the gear icon to bring up the integration's options dialog.
    """
    return OptionsFlowHandler(entry)


#
# async_unload_entry
#
async def async_unload_entry(
    hass: HomeAssistant,
    entry: IntegrationConfigEntry,
) -> bool:
    """Handle removal of an entry."""
    logger = Log(entry_id=entry.entry_id)

    logger.info(f"Unloading {INTEGRATION_NAME} integration")
    try:
        if hasattr(entry, "runtime_data") and entry.runtime_data:
            coordinator = entry.runtime_data.coordinator
            coordinator.cancel_pending_cover_executions()
            persist_result = coordinator.async_persist_runtime_state()
            if isawaitable(persist_result):
                await persist_result

        result = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

        domain_state = hass.data.get(DOMAIN)
        if domain_state and DATA_COORDINATORS in domain_state:
            coordinators: dict[str, DataUpdateCoordinator] = domain_state[DATA_COORDINATORS]
            coordinators.pop(entry.entry_id, None)

            if not coordinators:
                domain_state.pop(DATA_COORDINATORS, None)
                if not domain_state:
                    hass.data.pop(DOMAIN, None)
                if hass.services.has_service(DOMAIN, SERVICE_LOGBOOK_ENTRY):
                    hass.services.async_remove(DOMAIN, SERVICE_LOGBOOK_ENTRY)

        return result
    except (OSError, ValueError, TypeError) as err:
        # "Expected" errors: only log an error message
        logger.error(f"Error unloading {INTEGRATION_NAME} integration: {err}")
        return False
    except Exception as err:
        # "Unexpected" errors: log exception with stack trace
        logger.exception(f"Error unloading {INTEGRATION_NAME} integration: {err}")
        return False


#
# async_remove_entry
#
async def async_remove_entry(
    hass: HomeAssistant,
    entry: IntegrationConfigEntry,
) -> None:
    """Handle permanent removal of a config entry."""
    logger = Log(entry_id=entry.entry_id)

    logger.info(f"Removing {INTEGRATION_NAME} integration entry")

    try:
        coordinator = DataUpdateCoordinator(hass, entry)
        remove_result = coordinator.async_remove_runtime_state()
        if isawaitable(remove_result):
            await remove_result
    except (OSError, ValueError, TypeError) as err:
        logger.error(f"Error removing persisted state for {INTEGRATION_NAME} integration: {err}")
    except Exception as err:
        logger.exception(f"Error removing persisted state for {INTEGRATION_NAME} integration: {err}")


#
# async_reload_entry
#
async def async_reload_entry(
    hass: HomeAssistant,
    entry: IntegrationConfigEntry,
) -> None:
    """Reload config entry or just refresh coordinator based on what changed.

    For runtime options that have corresponding entities (switches, numbers),
    we only need to refresh the coordinator. For structural changes, we need a full reload.
    """
    logger = Log(entry_id=entry.entry_id)

    # These keys can be changed at runtime via their corresponding entities
    # without requiring a full reload. The list is centrally defined in config.py
    # based on the runtime_configurable flag in CONF_SPECS.
    if hasattr(entry, "runtime_data") and entry.runtime_data:
        coordinator = entry.runtime_data.coordinator

        # Get the old configuration that the coordinator was using
        old_config = coordinator._merged_config

        # Get the new configuration from the updated entry (all settings are in options)
        new_config = dict(getattr(entry, HA_OPTIONS, {}) or {})

        # Determine which keys have actually changed
        changed_keys = {key for key in set(old_config.keys()) | set(new_config.keys()) if old_config.get(key) != new_config.get(key)}
        changes = ", ".join(f"{key}={new_config.get(key)}" for key in sorted(changed_keys))

        # If the only changes are to runtime-configurable keys, just refresh
        if changed_keys and all(is_runtime_configurable_key(key) for key in changed_keys):
            logger.info(f"Runtime settings change detected ({changes}), refreshing coordinator")

            # Update the stored config with new values
            coordinator._merged_config = new_config
            entry.runtime_data.config = new_config

            # Trigger a coordinator refresh to apply the changes
            await coordinator.async_request_refresh()
            return

    # For all other changes (structural, new keys, etc.), do a full reload
    logger.info(f"Reloading {INTEGRATION_NAME} integration")
    await hass.config_entries.async_reload(entry.entry_id)


# Re-export common package-level symbols for convenience imports in tooling/tests
__all__ = [
    "DOMAIN",
    "PLATFORMS",
    "async_setup_entry",
    "async_unload_entry",
    "async_reload_entry",
]
