"""Tests for the conditional visibility of the step-7 fields (HA 2026.11+ ``visible`` conditions).

- Blocked time range: its settings are only shown while it is enabled; start and end only in the
  fixed time mode.
- Evening closure: all other evening closure and morning opening settings are only shown while
  evening closure is on. The time fields are hidden in the external modes.
- Morning opening: mode, time and time limits are only shown while it is on.
- Earliest/latest time limits: only shown in the sun-relative modes; the time fields only while
  their limit is switched on.

A field that depends on a hidden field is hidden, too: HA treats a hidden field as empty.

Covered here:
- the schema markers carry the expected ``visible`` conditions,
- real HA strips hidden fields from the submitted input, so stored values are kept,
- the HTTP API used by the frontend serializes the conditions.
"""

from __future__ import annotations

from typing import Any

import pytest
from aiohttp.web_exceptions import NotAppKeyWarning
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.field_visibility import ConditionOperator
from homeassistant.setup import async_setup_component

from custom_components.smart_cover_automation import const
from custom_components.smart_cover_automation.config import ConfKeys, resolve
from custom_components.smart_cover_automation.config_flow import FlowHelper

# Reuse the real-HA module's autouse fixtures (sun setup, logbook mock, lingering timers)
from .test_config_flow_real_ha import (  # noqa: F401
    TEST_COVER_1,
    _as_dict,
    _create_loaded_entry,
    _register_cover_entity,
    _register_weather_entity,
    _step_2_azimuth_input,
    expected_lingering_tasks,
    expected_lingering_timers,
    setup_dependencies,
)

# Sun-relative modes in which the time limits are shown
EVENING_SUN_RELATIVE_MODES = [const.EveningClosureMode.BEFORE_SUNSET.value, const.EveningClosureMode.AFTER_SUNSET.value]
MORNING_SUN_RELATIVE_MODES = [const.MorningOpeningMode.BEFORE_SUNRISE.value, const.MorningOpeningMode.AFTER_SUNRISE.value]

# Expected visibility conditions
EVENING_CLOSURE_ON = {
    "field": ConfKeys.EVENING_CLOSURE.value,
    "operator": ConditionOperator.IN,
    "value": [const.EveningClosureControl.CLOSE_ONCE.value, const.EveningClosureControl.CLOSE_AND_KEEP_CLOSED.value],
}
MORNING_OPENING_ON = {"field": ConfKeys.MORNING_OPENING_ENABLED.value, "value": True}
EVENING_TIME_MODES = {
    "field": ConfKeys.EVENING_CLOSURE_MODE.value,
    "operator": ConditionOperator.IN,
    "value": [
        const.EveningClosureMode.BEFORE_SUNSET.value,
        const.EveningClosureMode.AFTER_SUNSET.value,
        const.EveningClosureMode.FIXED_TIME.value,
    ],
}
MORNING_TIME_MODES = {
    "field": ConfKeys.MORNING_OPENING_MODE.value,
    "operator": ConditionOperator.IN,
    "value": [
        const.MorningOpeningMode.BEFORE_SUNRISE.value,
        const.MorningOpeningMode.AFTER_SUNRISE.value,
        const.MorningOpeningMode.FIXED_TIME.value,
    ],
}
TIME_RANGE_ENABLED = {"field": ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value, "value": True}
TIME_RANGE_FIXED_TIME = {
    "field": ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value,
    "operator": ConditionOperator.IN,
    "value": [const.BlockedTimeRangeMode.FIXED_TIME.value],
}

# Evening closure is off by default; tests that need its settings switch it on
EVENING_CLOSURE_ON_INPUT = {ConfKeys.EVENING_CLOSURE.value: const.EveningClosureControl.CLOSE_ONCE.value}

# (mode key, sun-relative modes, limit switch key, limit time key)
TIME_LIMITS = [
    (
        ConfKeys.EVENING_CLOSURE_MODE,
        EVENING_SUN_RELATIVE_MODES,
        ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED,
        ConfKeys.EVENING_CLOSURE_EARLIEST_TIME,
    ),
    (
        ConfKeys.EVENING_CLOSURE_MODE,
        EVENING_SUN_RELATIVE_MODES,
        ConfKeys.EVENING_CLOSURE_LATEST_ENABLED,
        ConfKeys.EVENING_CLOSURE_LATEST_TIME,
    ),
    (
        ConfKeys.MORNING_OPENING_MODE,
        MORNING_SUN_RELATIVE_MODES,
        ConfKeys.MORNING_OPENING_EARLIEST_ENABLED,
        ConfKeys.MORNING_OPENING_EARLIEST_TIME,
    ),
    (
        ConfKeys.MORNING_OPENING_MODE,
        MORNING_SUN_RELATIVE_MODES,
        ConfKeys.MORNING_OPENING_LATEST_ENABLED,
        ConfKeys.MORNING_OPENING_LATEST_TIME,
    ),
]


#
# _section_markers
#
def _section_markers(section_name: str) -> dict[str, Any]:
    """Return the schema markers of one step-7 section by field name."""

    schema = FlowHelper.build_schema_step_7(covers=[TEST_COVER_1], resolved_settings=resolve({}))
    section_key = next(key for key in schema.schema if str(key) == section_name)
    section_schema = schema.schema[section_key].schema.schema
    return {marker.schema: marker for marker in section_schema}


#
# _evening_section_markers
#
def _evening_section_markers() -> dict[str, Any]:
    """Return the step-7 evening closure section's schema markers by field name."""

    return _section_markers(const.STEP_7_SECTION_CLOSE_AFTER_SUNSET)


#
# _open_step_7
#
async def _open_step_7(hass: HomeAssistant, extra_options: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any]]:
    """Create an entry and walk the options flow up to the step-7 form.

    Returns:
        The config entry and the step-7 form result.
    """

    _register_cover_entity(hass, TEST_COVER_1)
    _register_weather_entity(hass)
    entry = _create_loaded_entry(hass, extra_options=extra_options)

    # Inputs for the steps before step 7; empty inputs keep the stored values
    step_inputs: dict[str, dict[str, Any]] = {
        "init": {
            ConfKeys.WEATHER_ENTITY_ID.value: entry.options[ConfKeys.WEATHER_ENTITY_ID.value],
            ConfKeys.COVERS.value: [TEST_COVER_1],
        },
        "2": _step_2_azimuth_input({f"{TEST_COVER_1}_{const.COVER_SFX_AZIMUTH}": 180.0}),
        "3": {
            ConfKeys.DAYTIME_STRATEGY.value: "let_light_in",
            ConfKeys.DAYTIME_MOVEMENT_DIRECTIONS.value: "open_only",
        },
    }

    result = _as_dict(await hass.config_entries.options.async_init(entry.entry_id))
    while result["step_id"] != "7":
        result = _as_dict(await hass.config_entries.options.async_configure(result["flow_id"], step_inputs.get(result["step_id"], {})))
        assert result["type"] is FlowResultType.FORM

    return entry, result


#
# _submit_step_7
#
async def _submit_step_7(
    hass: HomeAssistant,
    flow_id: str,
    evening_section: dict[str, Any] | None = None,
    time_range_section: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Submit the step-7 form with the given section inputs."""

    user_input: dict[str, Any] = {}
    if evening_section is not None:
        user_input[const.STEP_7_SECTION_CLOSE_AFTER_SUNSET] = evening_section
    if time_range_section is not None:
        user_input[const.STEP_7_SECTION_TIME_RANGE] = time_range_section

    result = _as_dict(await hass.config_entries.options.async_configure(flow_id, user_input))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result


class TestEveningSectionSchemaMarkers:
    """The step-7 schema marks the evening closure section's fields as conditionally visible."""

    #
    # test_time_limit_fields_have_visible_conditions
    #
    @pytest.mark.parametrize(("mode_key", "modes", "enabled_key", "time_key"), TIME_LIMITS)
    def test_time_limit_fields_have_visible_conditions(
        self,
        mode_key: ConfKeys,
        modes: list[str],
        enabled_key: ConfKeys,
        time_key: ConfKeys,
    ) -> None:
        """The switch depends on the mode; the time on the mode and the switch."""

        markers = _evening_section_markers()
        mode_condition = {"field": mode_key.value, "operator": ConditionOperator.IN, "value": modes}

        enabled_marker = markers[enabled_key.value]
        assert isinstance(enabled_marker, data_entry_flow.Required)
        assert enabled_marker.visible == mode_condition

        time_marker = markers[time_key.value]
        assert isinstance(time_marker, data_entry_flow.Required)
        assert time_marker.visible == [mode_condition, {"field": enabled_key.value, "value": True}]

    #
    # test_evening_closure_select_is_always_visible
    #
    def test_evening_closure_select_is_always_visible(self) -> None:
        """The evening closure select itself is not conditional."""

        markers = _evening_section_markers()
        assert getattr(markers[ConfKeys.EVENING_CLOSURE.value], "visible", None) is None

    #
    # test_evening_closure_settings_depend_on_evening_closure
    #
    @pytest.mark.parametrize(
        "key",
        [
            ConfKeys.EVENING_CLOSURE_MODE,
            ConfKeys.MORNING_OPENING_ENABLED,
            ConfKeys.EVENING_CLOSURE_COVER_LIST,
            ConfKeys.EVENING_CLOSURE_IGNORE_MANUAL_OVERRIDE_DURATION,
        ],
        ids=lambda k: k.value,
    )
    def test_evening_closure_settings_depend_on_evening_closure(self, key: ConfKeys) -> None:
        """The other evening closure settings are only shown while evening closure is on.

        All remaining fields depend on the evening closure mode or the morning opening switch,
        so they are hidden, too, while evening closure is off.
        """

        assert _evening_section_markers()[key.value].visible == EVENING_CLOSURE_ON

    #
    # test_morning_opening_mode_depends_on_morning_opening_switch
    #
    def test_morning_opening_mode_depends_on_morning_opening_switch(self) -> None:
        """The morning opening mode is only shown while morning opening is on.

        The morning time and time limits depend on the (then hidden) mode, so they are hidden, too.
        """

        assert _evening_section_markers()[ConfKeys.MORNING_OPENING_MODE.value].visible == MORNING_OPENING_ON

    #
    # test_time_fields_are_hidden_in_external_mode
    #
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (ConfKeys.EVENING_CLOSURE_TIME, EVENING_TIME_MODES),
            (ConfKeys.MORNING_OPENING_TIME, MORNING_TIME_MODES),
        ],
        ids=["evening", "morning"],
    )
    def test_time_fields_are_hidden_in_external_mode(self, key: ConfKeys, expected: dict[str, Any]) -> None:
        """The evening closure and morning opening time fields are not shown in the external modes."""

        assert _evening_section_markers()[key.value].visible == expected


class TestTimeRangeSchemaMarkers:
    """The step-7 schema marks the blocked time range fields as conditionally visible."""

    #
    # test_time_range_switch_is_always_visible
    #
    def test_time_range_switch_is_always_visible(self) -> None:
        """The blocked time range switch itself is not conditional."""

        markers = _section_markers(const.STEP_7_SECTION_TIME_RANGE)
        assert getattr(markers[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value], "visible", None) is None

    #
    # test_time_range_settings_depend_on_switch_and_mode
    #
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            (ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE, TIME_RANGE_ENABLED),
            (ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_PRE_CLOSE_ENABLED, TIME_RANGE_ENABLED),
            (ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START, TIME_RANGE_FIXED_TIME),
            (ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END, TIME_RANGE_FIXED_TIME),
        ],
        ids=["mode", "pre_close", "start", "end"],
    )
    def test_time_range_settings_depend_on_switch_and_mode(self, key: ConfKeys, expected: dict[str, Any]) -> None:
        """Mode and pre-closing depend on the switch; start and end on the fixed time mode.

        While the blocked time range is disabled, its mode is hidden, so start and end are hidden, too.
        """

        assert _section_markers(const.STEP_7_SECTION_TIME_RANGE)[key.value].visible == expected


class TestTimeLimitVisibilityRealHA:
    """Real HA flow manager: hidden fields are dropped from the submitted input."""

    #
    # test_hidden_time_limits_keep_stored_values
    #
    async def test_hidden_time_limits_keep_stored_values(self, hass: HomeAssistant) -> None:
        """In the fixed-time modes, submitted time limit values are ignored and stored ones kept."""

        stored = {
            ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED.value: True,
            ConfKeys.EVENING_CLOSURE_EARLIEST_TIME.value: "18:30:00",
            ConfKeys.MORNING_OPENING_LATEST_ENABLED.value: True,
            ConfKeys.MORNING_OPENING_LATEST_TIME.value: "07:15:00",
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                **EVENING_CLOSURE_ON_INPUT,
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.FIXED_TIME.value,
                ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.FIXED_TIME.value,
                # Hidden fields: the frontend wouldn't send them; HA must drop them if sent anyway
                ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED.value: False,
                ConfKeys.EVENING_CLOSURE_EARLIEST_TIME.value: "17:00:00",
                ConfKeys.MORNING_OPENING_LATEST_ENABLED.value: False,
                ConfKeys.MORNING_OPENING_LATEST_TIME.value: "09:00:00",
            },
        )

        for key, value in stored.items():
            assert entry.options[key] == value

    #
    # test_hidden_time_field_keeps_stored_value_when_limit_is_off
    #
    async def test_hidden_time_field_keeps_stored_value_when_limit_is_off(self, hass: HomeAssistant) -> None:
        """Switching a limit off hides its time field, which then keeps its stored value."""

        stored = {
            ConfKeys.EVENING_CLOSURE_LATEST_ENABLED.value: True,
            ConfKeys.EVENING_CLOSURE_LATEST_TIME.value: "21:30:00",
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                **EVENING_CLOSURE_ON_INPUT,
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.AFTER_SUNSET.value,
                ConfKeys.EVENING_CLOSURE_LATEST_ENABLED.value: False,
                ConfKeys.EVENING_CLOSURE_LATEST_TIME.value: "20:00:00",
            },
        )

        assert entry.options[ConfKeys.EVENING_CLOSURE_LATEST_ENABLED.value] is False
        assert entry.options[ConfKeys.EVENING_CLOSURE_LATEST_TIME.value] == "21:30:00"

    #
    # test_visible_time_limits_are_saved
    #
    async def test_visible_time_limits_are_saved(self, hass: HomeAssistant) -> None:
        """In the sun-relative modes, time limits are saved normally."""

        entry, result = await _open_step_7(hass)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                **EVENING_CLOSURE_ON_INPUT,
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.AFTER_SUNSET.value,
                ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED.value: True,
                ConfKeys.EVENING_CLOSURE_EARLIEST_TIME.value: "18:30:00",
                ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.BEFORE_SUNRISE.value,
                ConfKeys.MORNING_OPENING_LATEST_ENABLED.value: True,
                ConfKeys.MORNING_OPENING_LATEST_TIME.value: "07:15:00",
            },
        )

        assert entry.options[ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED.value] is True
        assert entry.options[ConfKeys.EVENING_CLOSURE_EARLIEST_TIME.value] == "18:30:00"
        assert entry.options[ConfKeys.MORNING_OPENING_LATEST_ENABLED.value] is True
        assert entry.options[ConfKeys.MORNING_OPENING_LATEST_TIME.value] == "07:15:00"


# Home Assistant's own http component stores plain-string keys in the aiohttp app, which makes
# aiohttp emit NotAppKeyWarning. In CI, tests/conftest.py turns all warnings into errors, which
# would make the http setup fail. The warning is outside this integration's control.
@pytest.mark.filterwarnings(f"ignore::{NotAppKeyWarning.__module__}.{NotAppKeyWarning.__name__}")
class TestTimeLimitVisibilityHttpApi:
    """The options flow HTTP API (used by the frontend) serializes the visible conditions."""

    #
    # test_step_7_form_serializes_visible_conditions
    #
    async def test_step_7_form_serializes_visible_conditions(self, hass: HomeAssistant, hass_client: Any) -> None:
        """The serialized step-7 form contains the conditions of all time limit fields."""

        assert await async_setup_component(hass, "config", {})
        _entry, result = await _open_step_7(hass)

        client = await hass_client()
        response = await client.get(f"/api/config/config_entries/options/flow/{result['flow_id']}")
        assert response.status == 200
        body = await response.json()
        assert body["step_id"] == "7"

        section = next(field for field in body["data_schema"] if field["name"] == const.STEP_7_SECTION_CLOSE_AFTER_SUNSET)
        fields = {field["name"]: field for field in section["schema"]}

        for mode_key, modes, enabled_key, time_key in TIME_LIMITS:
            mode_condition = {"field": mode_key.value, "operator": ConditionOperator.IN.value, "value": modes}
            assert fields[enabled_key.value]["visible"] == mode_condition
            assert fields[time_key.value]["visible"] == [mode_condition, {"field": enabled_key.value, "value": True}]

        assert "visible" not in fields[ConfKeys.EVENING_CLOSURE.value]
        evening_closure_on = {**EVENING_CLOSURE_ON, "operator": ConditionOperator.IN.value}
        assert fields[ConfKeys.EVENING_CLOSURE_MODE.value]["visible"] == evening_closure_on
        assert fields[ConfKeys.MORNING_OPENING_ENABLED.value]["visible"] == evening_closure_on
        assert fields[ConfKeys.MORNING_OPENING_MODE.value]["visible"] == MORNING_OPENING_ON
        assert fields[ConfKeys.EVENING_CLOSURE_TIME.value]["visible"] == {**EVENING_TIME_MODES, "operator": ConditionOperator.IN.value}

        time_range = next(field for field in body["data_schema"] if field["name"] == const.STEP_7_SECTION_TIME_RANGE)
        time_range_fields = {field["name"]: field for field in time_range["schema"]}
        assert "visible" not in time_range_fields[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value]
        assert time_range_fields[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value]["visible"] == TIME_RANGE_ENABLED
        assert time_range_fields[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value]["visible"] == {
            **TIME_RANGE_FIXED_TIME,
            "operator": ConditionOperator.IN.value,
        }


class TestMorningOpeningVisibilityRealHA:
    """Real HA flow manager: switching morning opening off hides and keeps its settings."""

    #
    # test_morning_opening_off_keeps_hidden_values
    #
    async def test_morning_opening_off_keeps_hidden_values(self, hass: HomeAssistant) -> None:
        """With morning opening off, its mode, time and time limits keep their stored values."""

        stored = {
            ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.AFTER_SUNRISE.value,
            ConfKeys.MORNING_OPENING_EARLIEST_ENABLED.value: True,
            ConfKeys.MORNING_OPENING_EARLIEST_TIME.value: "06:45:00",
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                ConfKeys.EVENING_CLOSURE.value: const.EveningClosureControl.CLOSE_ONCE.value,
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.FIXED_TIME.value,
                ConfKeys.MORNING_OPENING_ENABLED.value: False,
                # Hidden fields: the frontend wouldn't send them; HA must drop them if sent anyway
                ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.FIXED_TIME.value,
                ConfKeys.MORNING_OPENING_EARLIEST_ENABLED.value: False,
            },
        )

        assert entry.options[ConfKeys.EVENING_CLOSURE.value] == const.EveningClosureControl.CLOSE_ONCE
        assert entry.options[ConfKeys.MORNING_OPENING_ENABLED.value] is False
        for key, value in stored.items():
            assert entry.options[key] == value, key


class TestEveningClosureVisibilityRealHA:
    """Real HA flow manager: evening closure off and the external modes hide and keep settings."""

    #
    # test_evening_closure_off_keeps_hidden_values
    #
    async def test_evening_closure_off_keeps_hidden_values(self, hass: HomeAssistant) -> None:
        """With evening closure off, all other evening closure and morning opening settings keep their stored values."""

        stored = {
            ConfKeys.EVENING_CLOSURE.value: const.EveningClosureControl.CLOSE_AND_KEEP_CLOSED.value,
            ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.AFTER_SUNSET.value,
            ConfKeys.EVENING_CLOSURE_TIME.value: "00:30:00",
            ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED.value: True,
            ConfKeys.EVENING_CLOSURE_COVER_LIST.value: [TEST_COVER_1],
            ConfKeys.EVENING_CLOSURE_IGNORE_MANUAL_OVERRIDE_DURATION.value: False,
            ConfKeys.MORNING_OPENING_ENABLED.value: True,
            ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.AFTER_SUNRISE.value,
            ConfKeys.MORNING_OPENING_TIME.value: "00:15:00",
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                ConfKeys.EVENING_CLOSURE.value: const.EveningClosureControl.OFF.value,
                # Hidden fields: the frontend wouldn't send them; HA must drop them if sent anyway
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.FIXED_TIME.value,
                ConfKeys.EVENING_CLOSURE_TIME.value: "21:00:00",
                ConfKeys.EVENING_CLOSURE_EARLIEST_ENABLED.value: False,
                ConfKeys.EVENING_CLOSURE_COVER_LIST.value: [],
                ConfKeys.EVENING_CLOSURE_IGNORE_MANUAL_OVERRIDE_DURATION.value: True,
                ConfKeys.MORNING_OPENING_ENABLED.value: False,
                ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.FIXED_TIME.value,
                ConfKeys.MORNING_OPENING_TIME.value: "08:00:00",
            },
        )

        assert entry.options[ConfKeys.EVENING_CLOSURE.value] == const.EveningClosureControl.OFF
        for key, value in stored.items():
            if key != ConfKeys.EVENING_CLOSURE.value:
                assert entry.options[key] == value, key

    #
    # test_external_modes_keep_hidden_times
    #
    async def test_external_modes_keep_hidden_times(self, hass: HomeAssistant) -> None:
        """In the external modes, the time fields are hidden and keep their stored values."""

        stored = {
            ConfKeys.EVENING_CLOSURE_TIME.value: "00:30:00",
            ConfKeys.MORNING_OPENING_TIME.value: "00:15:00",
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                **EVENING_CLOSURE_ON_INPUT,
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.EXTERNAL.value,
                ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.EXTERNAL.value,
                # Hidden fields
                ConfKeys.EVENING_CLOSURE_TIME.value: "21:00:00",
                ConfKeys.MORNING_OPENING_TIME.value: "08:00:00",
            },
        )

        assert entry.options[ConfKeys.EVENING_CLOSURE_MODE.value] == const.EveningClosureMode.EXTERNAL
        assert entry.options[ConfKeys.MORNING_OPENING_MODE.value] == const.MorningOpeningMode.EXTERNAL
        for key, value in stored.items():
            assert entry.options[key] == value, key

    #
    # test_visible_evening_closure_settings_are_saved
    #
    async def test_visible_evening_closure_settings_are_saved(self, hass: HomeAssistant) -> None:
        """With evening closure on and the fixed time modes, all settings are saved normally."""

        entry, result = await _open_step_7(hass)

        await _submit_step_7(
            hass,
            result["flow_id"],
            {
                **EVENING_CLOSURE_ON_INPUT,
                ConfKeys.EVENING_CLOSURE_MODE.value: const.EveningClosureMode.FIXED_TIME.value,
                ConfKeys.EVENING_CLOSURE_TIME.value: "21:00:00",
                ConfKeys.EVENING_CLOSURE_COVER_LIST.value: [TEST_COVER_1],
                ConfKeys.EVENING_CLOSURE_IGNORE_MANUAL_OVERRIDE_DURATION.value: False,
                ConfKeys.MORNING_OPENING_MODE.value: const.MorningOpeningMode.FIXED_TIME.value,
                ConfKeys.MORNING_OPENING_TIME.value: "07:45:00",
            },
        )

        assert entry.options[ConfKeys.EVENING_CLOSURE_TIME.value] == "21:00:00"
        assert entry.options[ConfKeys.EVENING_CLOSURE_COVER_LIST.value] == [TEST_COVER_1]
        assert entry.options[ConfKeys.EVENING_CLOSURE_IGNORE_MANUAL_OVERRIDE_DURATION.value] is False
        assert entry.options[ConfKeys.MORNING_OPENING_TIME.value] == "07:45:00"


class TestTimeRangeVisibilityRealHA:
    """Real HA flow manager: the blocked time range hides and keeps its settings."""

    #
    # test_disabled_time_range_keeps_hidden_values
    #
    async def test_disabled_time_range_keeps_hidden_values(self, hass: HomeAssistant) -> None:
        """With the blocked time range disabled, its settings keep their stored values."""

        stored = {
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value: True,
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value: const.BlockedTimeRangeMode.FIXED_TIME.value,
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value: "23:00:00",
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END.value: "06:30:00",
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_PRE_CLOSE_ENABLED.value: False,
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            time_range_section={
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value: False,
                # Hidden fields
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value: const.BlockedTimeRangeMode.EXTERNAL.value,
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value: "20:00:00",
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END.value: "09:00:00",
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_PRE_CLOSE_ENABLED.value: True,
            },
        )

        assert entry.options[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value] is False
        for key, value in stored.items():
            if key != ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value:
                assert entry.options[key] == value, key

    #
    # test_external_time_range_keeps_hidden_times
    #
    async def test_external_time_range_keeps_hidden_times(self, hass: HomeAssistant) -> None:
        """In the external mode, start and end are hidden and keep their stored values; pre-closing is saved."""

        stored = {
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value: "23:00:00",
            ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END.value: "06:30:00",
        }
        entry, result = await _open_step_7(hass, extra_options=stored)

        await _submit_step_7(
            hass,
            result["flow_id"],
            time_range_section={
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value: True,
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value: const.BlockedTimeRangeMode.EXTERNAL.value,
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_PRE_CLOSE_ENABLED.value: False,
                # Hidden fields
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value: "20:00:00",
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END.value: "09:00:00",
            },
        )

        assert entry.options[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value] == const.BlockedTimeRangeMode.EXTERNAL
        assert entry.options[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_PRE_CLOSE_ENABLED.value] is False
        for key, value in stored.items():
            assert entry.options[key] == value, key

    #
    # test_fixed_time_range_saves_start_and_end
    #
    async def test_fixed_time_range_saves_start_and_end(self, hass: HomeAssistant) -> None:
        """In the fixed time mode, start and end are saved normally."""

        entry, result = await _open_step_7(hass)

        await _submit_step_7(
            hass,
            result["flow_id"],
            time_range_section={
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE.value: True,
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value: const.BlockedTimeRangeMode.FIXED_TIME.value,
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value: "22:30:00",
                ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END.value: "07:00:00",
            },
        )

        assert entry.options[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_START.value] == "22:30:00"
        assert entry.options[ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_END.value] == "07:00:00"
