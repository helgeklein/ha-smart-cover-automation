"""Unit tests for configuration resolution and validation logic.

This module contains comprehensive unit tests for the Smart Cover Automation
configuration system, focusing on the core configuration resolution logic
that transforms raw user input into validated, typed configuration objects.

Key testing areas include:
1. **Configuration Registry Validation**: Tests that CONF_SPECS contains all
   required configuration keys and maintains proper structure
2. **Data Type Resolution**: Tests automatic type coercion and normalization
3. **Priority Resolution**: Tests options vs data precedence handling
4. **Default Value Fallback**: Tests behavior when coercion fails or values are missing
5. **Collection Handling**: Tests various input formats for covers configuration
6. **Accessor Methods**: Tests configuration object interface methods
7. **Configuration Contract Validation**: Tests consistency across all components

The configuration resolution system is critical because it:
- Converts raw Home Assistant config entry data into typed objects
- Handles user input validation and sanitization
- Provides sensible defaults when values are missing or invalid
- Ensures the integration can work with various input formats
- Maintains backward compatibility with older configuration formats

These unit tests ensure that regardless of how users configure the integration
(through UI, YAML, or programmatically), the system produces consistent,
valid configuration objects that the automation logic can rely on.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.smart_cover_automation.config import (
    CONF_SPECS,
    ConfKeys,
    ResolvedConfig,
    _ConfSpec,
    _Converters,
    _field_name,
    is_runtime_configurable_key,
    resolve,
    resolve_effective_blocked_time_range_bounds,
    resolve_entry,
)
from custom_components.smart_cover_automation.const import (
    BlockedTimeRangeMode,
    DaytimeMovementDirections,
    EveningClosureControl,
    HeatProtectionMode,
    MorningOpeningMode,
    ReopeningMode,
)

# =============================================================================
# Configuration Registry and Contract Validation Tests
# =============================================================================


class TestConfigurationRegistry:
    """Tests for configuration registry integrity and contract validation.

    These tests ensure that the configuration system components (ConfKeys,
    CONF_SPECS, and ResolvedConfig) are properly synchronized and maintain
    their contracts.
    """

    def test_keys_and_defaults_registry_complete(self):
        """Test that CONF_SPECS registry contains all configuration keys with proper structure.

        This test validates the configuration specification registry to ensure:
        1. All ConfKeys enum members have corresponding CONF_SPECS entries
        2. All configuration keys are properly typed as strings (Home Assistant requirement)

        The CONF_SPECS registry is the authoritative source for configuration validation
        rules, default values, and type coercion logic. This test ensures that every
        configuration option defined in the ConfKeys enum has a proper specification.

        If this test fails, it indicates that a new configuration option was added
        to ConfKeys but the corresponding CONF_SPECS entry was not created, which
        would cause runtime errors during configuration resolution.
        """
        # CONF_SPECS must contain all enum members and mirrors string view
        assert set(CONF_SPECS.keys()) == set(ConfKeys)
        assert all(isinstance(key.value, str) for key in CONF_SPECS.keys())

    def test_keys_and_defaults_registry_complete_mirrors_contract(self):
        """Test that ConfKeys, CONF_SPECS, and ResolvedConfig are perfectly synchronized.

        This test ensures that all three configuration components contain exactly
        the same set of configuration keys. This is critical because:

        - ConfKeys defines which configuration options exist
        - CONF_SPECS defines how those options are validated and their defaults
        - ResolvedConfig defines the runtime structure for storing those options

        If any component is missing a key or has extra keys, it indicates:
        1. A new configuration option was added but not properly integrated
        2. An old configuration option was removed but cleanup was incomplete
        3. A typo or naming inconsistency exists between components

        The test provides detailed mismatch information to help identify exactly
        which keys are missing or extra in each component.
        """
        # Extract all configuration key names from each component
        enum_names = {k.value for k in ConfKeys}  # Keys defined in enum
        spec_names = {k.value for k in CONF_SPECS.keys()}  # Keys with validation specs
        dc_names = {f.name for f in fields(ResolvedConfig)}  # Keys in runtime dataclass
        mapped_names = {_field_name(k) for k in ConfKeys}  # Mapped field names

        # Ensure ConfKeys and CONF_SPECS are perfectly synchronized
        assert enum_names == spec_names, (
            f"ConfKeys vs CONF_SPECS mismatch:\nmissing_in_specs={enum_names - spec_names}\nextra_in_specs={spec_names - enum_names}"
        )

        # Ensure mapped ConfKeys field names and ResolvedConfig are perfectly synchronized
        assert mapped_names == dc_names, (
            f"ConfKeys (mapped) vs ResolvedConfig mismatch:\nmissing_in_dc={mapped_names - dc_names}\nextra_in_dc={dc_names - mapped_names}"
        )

    def test_no_none_defaults_in_specs(self):
        """Test that all configuration specifications have non-None default values.

        This test ensures that every configuration option has a meaningful default
        value defined in CONF_SPECS. None defaults are problematic because:

        1. They can cause runtime errors when the configuration is accessed
        2. They provide poor user experience (users must configure everything)
        3. They make it difficult to determine if a value was intentionally unset
        4. They complicate configuration validation and merging logic

        All configuration options should have sensible defaults that allow the
        integration to function out-of-the-box with minimal user configuration.
        This promotes a better user experience and reduces support burden.

        If this test fails, it means a configuration option was added without
        providing a proper default value, which must be fixed before release.
        """
        # Find any configuration specs that have None as their default value
        none_defaults = [k.value for k, spec in CONF_SPECS.items() if spec.default is None]

        # Assert that no configuration options have None defaults
        assert not none_defaults, f"None defaults found in CONF_SPECS: {none_defaults}"

    def test_conf_spec_rejects_none_default(self):
        """Configuration specs should reject None defaults at construction time."""

        with pytest.raises(ValueError, match="must not be None"):
            _ConfSpec(default=None, converter=str)

    def test_spec_defaults_are_valid_types(self):
        """Test that all CONF_SPECS default values can be processed by their converters.

        This test ensures that each configuration specification's converter function
        can successfully process its own default value. This validates that:

        1. Default values are already in the correct format for their converters
        2. Converters don't unexpectedly modify correct input values
        3. The type conversion system is internally consistent

        This is important because the configuration resolution system relies on
        converters being able to process their own defaults as a fallback mechanism
        when user input fails validation. If a converter can't handle its own
        default, it indicates a fundamental design issue that could cause runtime
        errors during configuration resolution.

        The test verifies both that conversion succeeds and that the converted
        value equals the original default (i.e., converters are idempotent for
        correctly-typed inputs).
        """
        for key, spec in CONF_SPECS.items():
            # Each spec's converter should be able to process its own default
            try:
                converted_default = spec.converter(spec.default)
                # The converted value should be the same as the original default
                # (since defaults should already be the correct type)
                assert converted_default == spec.default, f"CONF_SPECS[{key}].converter changed the default value"
            except Exception as e:
                pytest.fail(f"CONF_SPECS[{key}].converter failed on its own default: {e}")

    def test_contract_violation_detection(self):
        """Test that contract violations would be properly detected.

        This test demonstrates what would happen if the configuration contract was
        violated by simulating various mismatch scenarios between ConfKeys,
        CONF_SPECS, and ResolvedConfig. It serves as both documentation and
        validation of the contract enforcement logic.

        The test verifies that:
        1. The current configuration state is valid (all components synchronized)
        2. Simulated violations would be detectable by contract validation logic
        3. The contract validation system would catch common development errors

        Common contract violations this would detect:
        - Adding a new ConfKeys member without updating CONF_SPECS
        - Adding a new ResolvedConfig field without updating ConfKeys
        - Adding CONF_SPECS entries without corresponding enum members
        - Inconsistent naming between components

        This test helps ensure that future configuration changes maintain the
        strict synchronization requirements of the configuration system.
        """
        # Save original values
        original_enum_names = {k.value for k in ConfKeys}
        original_spec_names = {k.value for k in CONF_SPECS.keys()}
        original_dc_names = {f.name for f in fields(ResolvedConfig)}
        original_mapped_names = {_field_name(k) for k in ConfKeys}

        # All should be equal in the current valid state
        assert original_enum_names == original_spec_names
        assert original_mapped_names == original_dc_names

        # Simulate what would happen with mismatches
        fake_enum_names = original_enum_names | {"fake_key"}
        fake_spec_names = original_spec_names | {"extra_spec_key"}
        fake_dc_names = original_dc_names | {"extra_field"}

        # These would trigger validation errors
        assert fake_enum_names != original_spec_names  # Would trigger ConfKeys vs CONF_SPECS mismatch
        assert fake_enum_names != original_mapped_names  # Would trigger ConfKeys vs ResolvedConfig mismatch
        assert fake_spec_names != original_enum_names  # Would trigger CONF_SPECS vs ConfKeys mismatch
        assert fake_dc_names != original_mapped_names  # Would trigger ResolvedConfig vs ConfKeys mismatch


# =============================================================================
# Configuration Resolution and Priority Tests
# =============================================================================


class TestConfigurationResolution:
    """Tests for configuration resolution logic including priority handling and type coercion.

    These tests verify that the resolve() function correctly handles various input
    formats, applies priority rules, and performs type conversions.
    """

    def test_resolve_priority_and_coercion_with_defaults_fallback(self):
        """Test configuration priority resolution, type coercion, and default fallback behavior.

        This test verifies the sophisticated configuration resolution logic that handles:
        1. **Priority Resolution**: Options take precedence over data when both are present
        2. **Type Coercion**: String values are automatically converted to appropriate types
        3. **Default Fallback**: When coercion fails, system falls back to default values

        Home Assistant stores configuration in two places:
        - data: Initial setup configuration (from config flow)
        - options: Runtime configuration changes (from options flow)

        The resolution system must handle various scenarios:
        - Options override data when both exist
        - Successful type coercion from strings (HA stores everything as strings)
        - Graceful fallback to defaults when values can't be coerced

        This ensures users can reconfigure the integration through the options flow
        while maintaining robust behavior even with invalid input.
        """
        # Setup test data with options
        options = {
            ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value: "20.0",  # String that will be coerced to float
            ConfKeys.ENABLED.value: 0,  # Integer that will be coerced to boolean
            ConfKeys.COVERS_MIN_POSITION_DELTA.value: "not-an-int",  # Invalid -> falls back to default
        }

        rs: ResolvedConfig = resolve(options)

        # Coercion success: string to float
        assert rs.daily_max_temperature_threshold == 20.0

        # Coercion success: integer to boolean
        # 0 -> False (integer to boolean coercion)
        assert rs.enabled is False

        # Coercion failure falls back to default and coerces that
        # "not-an-int" can't be converted to int, so uses default value 5
        assert rs.covers_min_position_delta == 5

    def test_resolve_cover_movement_stagger_delay(self):
        """Test that the stagger delay resolves as an integer number of seconds."""

        resolved = resolve({ConfKeys.COVER_MOVEMENT_STAGGER_DELAY.value: "12"})

        assert resolved.cover_movement_stagger_delay == 12

    @pytest.mark.parametrize("stored,expected", [(0, 0), (35, 35), (35.0, 35), (34.6, 35), (100, 100)])
    def test_resolve_heat_protection_forecast_influence(self, stored, expected):
        """Valid forecast influence values should resolve to whole percentages."""

        influence = resolve({ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE.value: stored}).heat_protection_forecast_influence

        assert influence == expected
        assert isinstance(influence, int)

    @pytest.mark.parametrize("stored", [-5, -0.4, 100.4, 105, True, float("nan"), float("inf"), "invalid", None])
    def test_resolve_heat_protection_forecast_influence_defaults_on_invalid_input(self, stored):
        """Unusable forecast influence values should disable the forecast's influence."""

        assert resolve({ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE.value: stored}).heat_protection_forecast_influence == 0

    def test_heat_protection_forecast_influence_defaults_and_runtime_configurability(self):
        """Existing entries keep their behavior, and changing the value doesn't require a reload."""

        assert resolve({}).heat_protection_forecast_influence == 0
        assert is_runtime_configurable_key(ConfKeys.HEAT_PROTECTION_FORECAST_INFLUENCE.value)

    def test_resolve_tilt_drift_tolerance_defaults_on_invalid_input(self):
        """Invalid tilt drift tolerance values should safely fall back to the default."""

        resolved = resolve({ConfKeys.TILT_DRIFT_TOLERANCE.value: "not-an-int"})

        assert resolved.tilt_drift_tolerance == 5

    def test_resolve_entry_reads_from_attributes(self):
        """Test that resolve_entry() extracts configuration from Home Assistant config entry objects.

        This test verifies the convenience function that extracts configuration
        from Home Assistant ConfigEntry objects. Home Assistant stores user configuration
        in the options attribute of config entries:

        - **options**: User configuration (both from initial setup and options flow)
        - **data**: Empty (only marks integration as installed)

        The resolve_entry() function is a wrapper around resolve() that automatically
        extracts the options attribute from the config entry object, making it easier
        for the integration code to work with Home Assistant's config entry format.

        This pattern is common in Home Assistant integrations and provides a clean
        interface between Home Assistant's configuration management and the
        integration's internal configuration handling.
        """
        # Create mock config entry with options attribute (like Home Assistant provides)
        entry = SimpleNamespace(
            options={
                ConfKeys.ENABLED.value: False,
                ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value: 22,
            },
            data={},  # Empty (only marks integration as installed)
        )

        # resolve_entry() should extract and resolve configuration from the entry
        rs = resolve_entry(entry)
        assert rs.enabled is False  # From options
        assert rs.daily_max_temperature_threshold == 22.0  # From options (coerced to float)

    def test_resolve_evening_closure_ignore_manual_override_duration(self):
        """Test resolving the evening closure manual override bypass option."""

        rs = resolve({ConfKeys.EVENING_CLOSURE_IGNORE_MANUAL_OVERRIDE_DURATION.value: True})

        assert rs.evening_closure_ignore_manual_override_duration is True

    @pytest.mark.parametrize(
        ("value", "expected_enabled", "expected_keep_closed"),
        [
            (EveningClosureControl.OFF, False, False),
            (EveningClosureControl.CLOSE_ONCE, True, False),
            (EveningClosureControl.CLOSE_AND_KEEP_CLOSED, True, True),
        ],
    )
    def test_resolve_evening_closure_derived_flags(self, value, expected_enabled, expected_keep_closed):
        """The evening closure setting determines the derived enabled and keep-closed flags."""

        rs = resolve({ConfKeys.EVENING_CLOSURE.value: value})

        assert rs.evening_closure == value
        assert rs.evening_closure_enabled is expected_enabled
        assert rs.evening_closure_keep_closed is expected_keep_closed

    def test_resolve_evening_closure_default_is_off(self):
        """Evening closure is off by default."""

        assert resolve({}).evening_closure == EveningClosureControl.OFF

    def test_resolve_morning_opening_defaults_and_fixed_time(self):
        """Test morning opening defaults and fixed-time resolution."""

        rs_default = resolve({})
        assert rs_default.morning_opening_mode.value == "fixed_time"
        assert rs_default.morning_opening_time == time(8, 0, 0)
        assert rs_default.sun_azimuth_tolerance == 60
        assert rs_default.sun_elevation_threshold == 0.0
        assert rs_default.sun_elevation_max == 90.0

        rs_fixed = resolve(
            {
                ConfKeys.MORNING_OPENING_MODE.value: "fixed_time",
                ConfKeys.MORNING_OPENING_TIME.value: "08:15:00",
            }
        )
        assert rs_fixed.morning_opening_mode.value == "fixed_time"
        assert rs_fixed.morning_opening_time == time(8, 15, 0)

    def test_resolve_morning_opening_legacy_relative_mode_alias(self):
        """Test that legacy relative-to-sunrise values resolve to the renamed after-sunrise mode."""

        rs = resolve(
            {
                ConfKeys.MORNING_OPENING_MODE.value: "relative_to_sunrise",
                ConfKeys.MORNING_OPENING_TIME.value: "00:10:00",
            }
        )

        assert rs.morning_opening_mode == MorningOpeningMode.AFTER_SUNRISE
        assert rs.morning_opening_time == time(0, 10, 0)

    def test_resolve_automatic_reopening_mode(self):
        """Test automatic reopening mode defaults and explicit resolution."""

        rs_default = resolve({})
        rs_passive = resolve({ConfKeys.AUTOMATIC_REOPENING_MODE.value: ReopeningMode.PASSIVE.value})

        assert rs_default.automatic_reopening_mode == ReopeningMode.PASSIVE
        assert rs_passive.automatic_reopening_mode == ReopeningMode.PASSIVE

    def test_resolve_daytime_movement_directions_default(self):
        """Test daytime movement directions default to both directions."""

        resolved = resolve({})

        assert resolved.daytime_movement_directions == DaytimeMovementDirections.OPEN_AND_CLOSE

    def test_resolve_heat_protection_mode(self):
        """Test heat protection mode defaults and explicit resolution."""

        rs_default = resolve({})
        rs_forced = resolve({ConfKeys.HEAT_PROTECTION_MODE.value: HeatProtectionMode.FORCED_ALL_WINDOWS.value})

        assert rs_default.heat_protection_mode == HeatProtectionMode.AUTO
        assert rs_forced.heat_protection_mode == HeatProtectionMode.FORCED_ALL_WINDOWS

    def test_resolve_evening_max_uses_default_when_unset(self):
        """Test evening closure max uses its own default when unset."""

        rs = resolve(
            {
                ConfKeys.COVERS_MAX_CLOSURE.value: 23,
            }
        )

        assert rs.covers_max_closure == 23
        assert rs.evening_closure_max_closure == CONF_SPECS[ConfKeys.EVENING_CLOSURE_MAX_CLOSURE].default

    def test_resolve_evening_max_invalid_value_falls_back_to_default(self):
        """Test invalid evening closure max input falls back safely to the default."""

        rs = resolve(
            {
                ConfKeys.EVENING_CLOSURE_MAX_CLOSURE.value: "not-a-number",
            }
        )

        assert rs.evening_closure_max_closure == CONF_SPECS[ConfKeys.EVENING_CLOSURE_MAX_CLOSURE].default

    def test_resolve_raises_when_resolved_config_fields_are_missing(self):
        """Configuration resolution should fail clearly when the dataclass contract is broken."""

        actual_fields = fields(ResolvedConfig)
        fake_fields = actual_fields + (SimpleNamespace(name="missing_field"),)

        with patch("custom_components.smart_cover_automation.config.fields", return_value=fake_fields):
            with pytest.raises(RuntimeError, match="missing_field"):
                resolve({})

    def test_resolve_effective_blocked_time_range_bounds_handles_invalid_external_values(self):
        """Invalid external blocked-time values should degrade to missing bounds."""

        resolved = resolve({ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value: BlockedTimeRangeMode.EXTERNAL.value})

        start_time, end_time = resolve_effective_blocked_time_range_bounds(
            resolved,
            {
                "automation_disabled_time_range_external_start": "not-a-time",
                "automation_disabled_time_range_external_end": "06:15:00",
            },
        )

        assert start_time is None
        assert end_time == time(6, 15)

    def test_resolve_effective_blocked_time_range_bounds_handles_invalid_external_end_value(self):
        """Invalid external blocked-time end values should not break bound resolution."""

        resolved = resolve({ConfKeys.AUTOMATION_DISABLED_TIME_RANGE_MODE.value: BlockedTimeRangeMode.EXTERNAL.value})

        start_time, end_time = resolve_effective_blocked_time_range_bounds(
            resolved,
            {
                "automation_disabled_time_range_external_start": "22:30:00",
                "automation_disabled_time_range_external_end": object(),
            },
        )

        assert start_time == time(22, 30)
        assert end_time is None


# =============================================================================
# Covers Configuration Tests
# =============================================================================


class TestCoversConfiguration:
    """Tests for covers configuration handling and normalization.

    These tests verify that the covers configuration is properly normalized
    from various input formats to a consistent tuple format.
    """

    def test_list_covers_normalized_via_resolve(self):
        """Test that covers configuration is normalized from list to tuple format.

        This test verifies that the configuration resolution system properly normalizes
        the covers configuration from various input formats to a consistent tuple format.

        Home Assistant users can provide covers as:
        - Lists from UI configuration
        - Lists from YAML configuration
        - Various other iterable formats

        The resolve() function should normalize all these formats to tuples for
        internal consistency and immutability. Tuples are preferred because:
        1. They're immutable (can't be accidentally modified)
        2. They're hashable (can be used as dict keys if needed)
        3. They provide consistent iteration behavior

        This normalization ensures that the rest of the codebase can rely on
        covers always being a tuple, regardless of input format.
        """
        # covers provided as a list should be normalized to a tuple by resolve()
        options = {ConfKeys.COVERS.value: ["cover.a", "cover.b"]}
        rs = resolve(options)
        assert isinstance(rs.covers, tuple)
        assert rs.covers == ("cover.a", "cover.b")

    @pytest.mark.parametrize(
        "covers_input,expected",
        [
            (None, ()),  # No covers configured -> empty tuple
            ([], ()),  # Empty list -> empty tuple
            (("a", "b"), ("a", "b")),  # Tuple input -> preserved as tuple
            (["x", 123], ("x", "123")),  # Mixed types -> normalized to string tuple
        ],
    )
    def test_resolve_covers_common_shapes(self, covers_input, expected):
        """Test covers configuration resolution for common input formats.

        This parameterized test verifies that the covers configuration resolution
        handles various common input formats correctly:

        1. **None input**: When no covers are configured, results in empty tuple
        2. **Empty list**: When user provides empty list, results in empty tuple
        3. **Tuple input**: When covers are already tuples, they're preserved
        4. **Mixed types**: When list contains non-strings, they're normalized to strings

        The covers configuration is fundamental to the integration since it defines
        which cover entities the automation should control. The resolution system
        must handle various input formats gracefully and normalize them to a
        consistent format for the automation logic.

        String normalization is important because Home Assistant entity IDs are
        always strings, so any non-string values (like numbers from UI input)
        must be converted to strings to be valid entity references.
        """
        rs = resolve({ConfKeys.COVERS.value: covers_input})
        assert rs.covers == expected

    def test_resolve_covers_string_and_non_iterable_behaviors(self):
        """Test covers configuration resolution for edge case input formats.

        This test verifies the configuration system's behavior with unusual but
        possible input formats for the covers configuration:

        1. **String Input**: When a user provides a string instead of a list,
           the system treats it as an iterable of characters. This is back-compatible
           behavior that handles misconfiguration gracefully.

        2. **Non-iterable Input**: When completely invalid objects are provided,
           the system uses safe fallback behavior and returns an empty tuple.

        These edge cases can occur when:
        - Users manually edit configuration files incorrectly
        - API clients send malformed data
        - Configuration migration goes wrong

        The system should handle these gracefully without crashing, allowing
        users to fix their configuration through the UI rather than requiring
        manual file editing or integration reinstallation.
        """
        # String input is treated as an iterable of characters (back-compat behavior)
        rs = resolve({ConfKeys.COVERS.value: "cover.window"})
        assert rs.covers == tuple("cover.window")

        # Non-iterable input results in an empty tuple via safe fallback
        class NotIterable:
            """Test class that doesn't implement iteration protocol."""

            pass

        rs2 = resolve({ConfKeys.COVERS.value: NotIterable()})
        assert rs2.covers == ()


# =============================================================================
# Configuration Accessor Tests
# =============================================================================


class TestConfigurationAccessors:
    """Tests for ResolvedConfig accessor methods and interface.

    These tests verify that the configuration object provides convenient
    methods for accessing configuration values.
    """

    def test_resolved_settings_accessors(self):
        """Test ResolvedConfig accessor methods for configuration value retrieval.

        This test verifies that the ResolvedConfig object provides convenient
        accessor methods for retrieving configuration values:

        1. **get() method**: Allows retrieving values by ConfKeys enum, providing
           type safety and preventing typos in configuration key names

        2. **as_enum_dict() method**: Returns a complete mapping of all configuration
           values keyed by enum values, useful for serialization or debugging

        These accessor methods provide a clean interface for the rest of the codebase
        to interact with configuration values without directly accessing attributes.
        They also ensure that all configuration options are accounted for and
        provide type hints for better development experience.

        The enum-based access pattern prevents configuration key typos and makes
        refactoring safer by providing compile-time checking of configuration usage.
        """
        # Setup resolved configuration with specific test values
        rs = resolve(
            {
                ConfKeys.ENABLED.value: True,  # Boolean configuration
                ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD.value: 30,  # Numeric configuration (will be coerced to float)
            }
        )

        # get() method reads configuration values by enum key
        assert rs.get(ConfKeys.DAILY_MAX_TEMPERATURE_THRESHOLD) == 30.0

        # as_enum_dict() returns complete mapping by enum for all configuration options
        enum_dict = rs.as_enum_dict()
        assert set(enum_dict.keys()) == set(ConfKeys)  # Contains all configuration keys
        assert enum_dict[ConfKeys.ENABLED] is True  # Preserves configured values


# =============================================================================
# Time Converter Tests
# =============================================================================


class TestTimeConverter:
    """Tests for time converter functionality.

    These tests verify that the time converter properly handles various
    input formats for time-of-day values and converts them to datetime.time objects.
    """

    @pytest.mark.parametrize(
        "time_input,expected_hour,expected_minute,expected_second,test_description",
        [
            # time object inputs (should be returned as-is)
            (time(0, 0, 0), 0, 0, 0, "midnight as time object"),
            (time(12, 0, 0), 12, 0, 0, "noon as time object"),
            (time(16, 0, 0), 16, 0, 0, "default cutover time as time object"),
            (time(23, 59, 59), 23, 59, 59, "end of day as time object"),
            (time(8, 30, 0), 8, 30, 0, "morning time as time object"),
            (time(18, 45, 30), 18, 45, 30, "evening time with seconds as time object"),
            # String inputs - HH:MM format
            ("00:00", 0, 0, 0, "midnight HH:MM string"),
            ("12:00", 12, 0, 0, "noon HH:MM string"),
            ("16:00", 16, 0, 0, "default cutover time HH:MM string"),
            ("23:59", 23, 59, 0, "end of day HH:MM string"),
            ("08:30", 8, 30, 0, "morning time HH:MM string"),
            ("18:45", 18, 45, 0, "evening time HH:MM string"),
            ("01:05", 1, 5, 0, "single-digit hour/minute HH:MM string"),
            # String inputs - HH:MM:SS format
            ("00:00:00", 0, 0, 0, "midnight HH:MM:SS string"),
            ("12:00:00", 12, 0, 0, "noon HH:MM:SS string"),
            ("16:00:00", 16, 0, 0, "default cutover time HH:MM:SS string"),
            ("23:59:59", 23, 59, 59, "end of day HH:MM:SS string"),
            ("08:30:45", 8, 30, 45, "morning time HH:MM:SS string"),
            ("18:45:30", 18, 45, 30, "evening time HH:MM:SS string"),
            ("01:05:09", 1, 5, 9, "single-digit values HH:MM:SS string"),
            # String inputs with whitespace
            (" 16:00 ", 16, 0, 0, "HH:MM with surrounding spaces"),
            (" 16:00:00 ", 16, 0, 0, "HH:MM:SS with surrounding spaces"),
            ("\t12:30\n", 12, 30, 0, "HH:MM with tabs and newlines"),
            # Common real-world scenarios
            ("06:00", 6, 0, 0, "early morning"),
            ("07:30", 7, 30, 0, "breakfast time"),
            ("09:00", 9, 0, 0, "work start"),
            ("12:30", 12, 30, 0, "lunch time"),
            ("15:00", 15, 0, 0, "mid-afternoon"),
            ("17:00", 17, 0, 0, "evening"),
            ("20:00", 20, 0, 0, "dinner time"),
            ("22:00", 22, 0, 0, "late evening"),
        ],
    )
    def test_time_converter_valid_inputs(self, time_input, expected_hour, expected_minute, expected_second, test_description):
        """Comprehensive parametrized test for time converter with valid inputs."""
        from custom_components.smart_cover_automation.config import _Converters

        result = _Converters.to_time(time_input)
        assert isinstance(result, time), f"Result should be time object for {test_description}"
        assert result.hour == expected_hour, f"Failed hour for {test_description}: expected {expected_hour}, got {result.hour}"
        assert result.minute == expected_minute, f"Failed minute for {test_description}: expected {expected_minute}, got {result.minute}"
        assert result.second == expected_second, f"Failed second for {test_description}: expected {expected_second}, got {result.second}"

    @pytest.mark.parametrize(
        "invalid_input,test_description",
        [
            # Invalid types
            (12345, "integer input"),
            (16.5, "float input"),
            (None, "None value"),
            ([], "empty list"),
            ({}, "empty dict"),
            ({"hour": 16, "minute": 0}, "dict with time components"),
            # Invalid string formats
            ("", "empty string"),
            ("invalid", "non-time string"),
            ("25:00", "invalid hour (>23)"),
            ("12:60", "invalid minute (>59)"),
            ("12:30:60", "invalid second (>59)"),
            ("-1:00", "negative hour"),
            ("12:-30", "negative minute"),
            ("12:30:-15", "negative second"),
            ("12", "single number"),
            ("12:30:45:00", "too many components"),
            ("12:30:45:00:00", "way too many components"),
            ("12:abc", "non-numeric minute"),
            ("ab:30", "non-numeric hour"),
            ("12:30:xy", "non-numeric second"),
        ],
    )
    def test_time_converter_invalid_inputs(self, invalid_input, test_description):
        """Test that time converter raises ValueError for invalid inputs."""
        from custom_components.smart_cover_automation.config import _Converters

        with pytest.raises((ValueError, AttributeError, TypeError)) as exc_info:
            _Converters.to_time(invalid_input)
        # Verify that an exception was raised (the specific type may vary)
        assert exc_info.value is not None, f"Should raise exception for {test_description}"


# =============================================================================
# Duration Converter Tests
# =============================================================================


class TestDurationConverter:
    """Tests for duration converter functionality.

    These tests verify that the duration converter properly handles various
    input formats for time durations and converts them to seconds.
    """

    @pytest.mark.parametrize(
        "duration_input,expected_seconds,test_description",
        [
            # Integer inputs (including negative handling)
            (0, 0, "zero integer"),
            (30, 30, "positive integer"),
            (1800, 1800, "large positive integer"),
            (3600, 3600, "hour in seconds"),
            (-1, 0, "negative integer clamped to zero"),
            (-100, 0, "large negative integer clamped to zero"),
            # HA duration format - individual components
            ({"seconds": 30}, 30, "seconds only"),
            ({"minutes": 5}, 300, "minutes only"),
            ({"hours": 1}, 3600, "hours only"),
            ({"days": 1}, 86400, "days only"),
            # HA duration format - combinations
            ({"minutes": 30}, 1800, "30 minutes"),
            ({"hours": 1, "minutes": 30}, 5400, "1 hour 30 minutes"),
            ({"hours": 1, "minutes": 30, "seconds": 45}, 5445, "complex combination"),
            ({"days": 1, "hours": 2, "minutes": 30, "seconds": 15}, 95415, "full combination"),
            # Zero value handling
            ({"hours": 0, "minutes": 30, "seconds": 0}, 1800, "zero values ignored"),
            ({"days": 0, "hours": 0, "minutes": 0, "seconds": 0}, 0, "all zeros"),
            # Missing keys (should default to 0)
            ({}, 0, "empty dict"),
            ({"minutes": 10}, 600, "missing other keys"),
            # Edge cases - negative values in dict
            ({"minutes": -10}, 0, "negative minutes clamped"),
            ({"hours": 1, "minutes": -30}, 1800, "mixed positive/negative"),
            # Float values
            ({"minutes": 30.5, "seconds": 15.7}, 1845, "float values converted"),
            ({"hours": 1.5}, 5400, "1.5 hours"),
            # Large values
            ({"days": 365}, 31536000, "1 year in seconds"),
            # Common real-world scenarios
            ({"minutes": 1}, 60, "1 minute"),
            ({"minutes": 15}, 900, "15 minutes"),
            ({"minutes": 30}, 1800, "30 minutes (default)"),
            ({"hours": 2}, 7200, "2 hours"),
        ],
    )
    def test_duration_converter_comprehensive(self, duration_input, expected_seconds, test_description):
        """Comprehensive parametrized test for duration converter with various inputs."""
        from custom_components.smart_cover_automation.config import _Converters

        result = _Converters.to_duration_seconds(duration_input)
        assert result == expected_seconds, f"Failed for {test_description}: expected {expected_seconds}, got {result}"
        assert isinstance(result, int), f"Result should be integer for {test_description}"

    def test_duration_converter_integration_with_conf_specs(self):
        """Test that the duration converter works correctly with CONF_SPECS."""
        from custom_components.smart_cover_automation.config import CONF_SPECS, ConfKeys

        # Get the manual override duration spec
        spec = CONF_SPECS[ConfKeys.MANUAL_OVERRIDE_DURATION]

        # Test that the default value is handled correctly
        assert spec.converter(spec.default) == 1800  # Default should be 1800 seconds

        # Test that the converter is the correct function
        assert spec.converter.__name__ == "to_duration_seconds"

        # Test various inputs through the spec converter
        assert spec.converter({"minutes": 45}) == 2700
        assert spec.converter(3600) == 3600
        assert spec.converter({"hours": 1, "minutes": 15}) == 4500

    def test_duration_converter_returns_none_for_unsupported_input_type(self):
        """Unsupported duration input types currently resolve to None."""

        assert _Converters.to_duration_seconds("not-a-duration") is None
