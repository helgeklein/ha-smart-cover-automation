"""Comprehensive unit tests for the CoverAutomation class.

This module tests CoverAutomation in isolation, focusing on:
- Initialization
- Cover azimuth validation
- Cover state validation
- Cover movement detection
- Manual override detection
- Sun hitting calculations
- Desired position calculations
- Lockout protection
- Cover movement logic
- Logging functionality
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.cover import ATTR_CURRENT_POSITION, CoverEntityFeature
from homeassistant.const import (
    STATE_CLOSED,
    STATE_CLOSING,
    STATE_ON,
    STATE_OPEN,
    STATE_OPENING,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)

from custom_components.smart_cover_automation import const
from custom_components.smart_cover_automation.const import HeatProtectionMode, LockMode, ReopeningMode, TiltMode
from custom_components.smart_cover_automation.cover_automation import (
    CoverAutomation,
    CoverExecutionPlan,
    CoverState,
    OwnershipDebugSnapshot,
)
from custom_components.smart_cover_automation.cover_automation import (
    SensorData as CoverSensorData,
)
from custom_components.smart_cover_automation.cover_position_history import (
    CoverPositionHistoryManager,
    PositionEntry,
    RecentAutomationAction,
)
from custom_components.smart_cover_automation.movement import (
    AutomationManagedState,
    AutomationMode,
    MovementControlReason,
    MovementDecision,
    MovementDirection,
)


def make_sensor_data(*, temp_min: float = 18.0, **kwargs):
    """Create sensor data with a default daily minimum temperature for tests."""

    return CoverSensorData(temp_min=temp_min, **kwargs)


@pytest.fixture
def mock_resolved_config():
    """Create a mock resolved configuration."""
    resolved = MagicMock()
    resolved.covers_max_closure = 0
    resolved.covers_min_closure = 100
    resolved.evening_closure_max_closure = 0
    resolved.sun_elevation_threshold = 10.0
    resolved.sun_azimuth_tolerance = 30.0
    resolved.manual_override_duration = 3600
    resolved.evening_closure_ignore_manual_override_duration = False
    resolved.evening_closure_keep_closed = False
    resolved.evening_closure_cover_list = ()
    resolved.automatic_reopening_mode = ReopeningMode.ACTIVE
    resolved.daytime_strategy = const.DaytimeStrategy.LET_LIGHT_IN
    resolved.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_AND_CLOSE
    resolved.heat_protection_mode = HeatProtectionMode.AUTO
    resolved.covers_min_position_delta = 5
    resolved.tilt_drift_tolerance = 5
    resolved.tilt_mode_day = TiltMode.AUTO
    resolved.tilt_open_to_cover_open_delay = 0
    resolved.cover_movement_to_tilt_delay = 0
    resolved.tilt_vertical_position = 0
    resolved.tilt_horizontal_position = 100
    return resolved


@pytest.fixture
def mock_ha_interface():
    """Create a mock Home Assistant interface."""
    ha_interface = MagicMock()
    ha_interface.get_entity_state = MagicMock(return_value=None)
    ha_interface.set_cover_position = AsyncMock(return_value=50)
    ha_interface.add_logbook_entry = AsyncMock()
    return ha_interface


@pytest.fixture
def mock_cover_pos_history_mgr():
    """Create a mock cover position history manager."""
    mgr = MagicMock()
    mgr.get_latest_entry = MagicMock(return_value=None)
    mgr.get_recent_automation_action = MagicMock(return_value=None)
    mgr.set_recent_automation_action = MagicMock()
    mgr.clear_recent_automation_action = MagicMock()
    mgr.mark_closed_by_automation = MagicMock()
    mgr.set_automation_owned_position = MagicMock()
    mgr.get_automation_owned_position = MagicMock(return_value=None)
    mgr.clear_closed_by_automation = MagicMock()
    mgr.set_delayed_reopen_action = MagicMock()
    mgr.get_delayed_reopen_action = MagicMock(return_value=None)
    mgr.clear_delayed_reopen_action = MagicMock()
    mgr.was_closed_by_automation = MagicMock(return_value=False)
    mgr.get_closed_by_automation_reason = MagicMock(return_value=None)
    mgr.mark_manual_override_blocked = MagicMock()
    mgr.clear_manual_override_blocked = MagicMock()
    mgr.was_manual_override_blocking = MagicMock(return_value=False)
    mgr.add = MagicMock()
    mgr.get_entries = MagicMock(return_value=[])
    return mgr


@pytest.fixture
def basic_config():
    """Create a basic test configuration."""
    return {
        "cover.test_cover_azimuth": 180.0,
    }


@pytest.fixture
def cover_automation(mock_resolved_config, basic_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger):
    """Create a CoverAutomation instance for testing."""
    # Ensure lock mode is unlocked for these tests
    mock_resolved_config.lock_mode = LockMode.UNLOCKED
    return CoverAutomation(
        entity_id="cover.test",
        resolved=mock_resolved_config,
        config=basic_config,
        cover_pos_history_mgr=mock_cover_pos_history_mgr,
        ha_interface=mock_ha_interface,
        logger=mock_logger,
    )


@pytest.fixture
def sensor_data():
    """Create sample sensor data."""
    return make_sensor_data(
        sun_azimuth=180.0,
        sun_elevation=45.0,
        temp_max=30.0,
        temp_hot=True,
        weather_condition="sunny",
        weather_sunny=True,
        evening_closure=False,
        post_evening_closure=False,
    )


@pytest.fixture
def mock_state():
    """Create a mock cover state."""
    state = MagicMock()
    state.state = STATE_OPEN
    state.attributes = {
        ATTR_CURRENT_POSITION: 100,
        "supported_features": CoverEntityFeature.SET_POSITION,
    }
    return state


class TestCoverAutomationInitialization:
    """Test CoverAutomation initialization."""

    def test_initialization_with_valid_config(self, cover_automation, basic_config):
        """Test that CoverAutomation initializes correctly with valid configuration."""
        assert cover_automation.entity_id == "cover.test"
        assert cover_automation.config == basic_config
        assert cover_automation.resolved is not None
        assert cover_automation._cover_pos_history_mgr is not None
        assert cover_automation._ha_interface is not None

    def test_initialization_stores_all_dependencies(
        self, mock_resolved_config, basic_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger
    ):
        """Test that all dependencies are stored correctly."""
        cover_auto = CoverAutomation(
            entity_id="cover.living_room",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=mock_cover_pos_history_mgr,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )

        assert cover_auto.entity_id == "cover.living_room"
        assert cover_auto.resolved == mock_resolved_config
        assert cover_auto.config == basic_config
        assert cover_auto._cover_pos_history_mgr == mock_cover_pos_history_mgr
        assert cover_auto._ha_interface == mock_ha_interface


class TestGetCoverAzimuth:
    """Test _get_cover_azimuth method."""

    def test_get_cover_azimuth_valid(self, cover_automation):
        """Test getting valid cover azimuth."""
        azimuth = cover_automation._get_cover_azimuth()
        assert azimuth == 180.0

    def test_get_cover_azimuth_missing(self, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger):
        """Test handling missing cover azimuth."""
        config = {}  # No azimuth configured
        cover_auto = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=config,
            cover_pos_history_mgr=mock_cover_pos_history_mgr,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        azimuth = cover_auto._get_cover_azimuth()
        assert azimuth is None

    def test_get_cover_azimuth_invalid_type(self, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger):
        """Test handling invalid cover azimuth type."""
        config = {"cover.test_cover_azimuth": "invalid"}
        cover_auto = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=config,
            cover_pos_history_mgr=mock_cover_pos_history_mgr,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        azimuth = cover_auto._get_cover_azimuth()
        assert azimuth is None

    def test_get_cover_azimuth_zero(self, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger):
        """Test cover azimuth of zero (North)."""
        config = {"cover.test_cover_azimuth": 0.0}
        cover_auto = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=config,
            cover_pos_history_mgr=mock_cover_pos_history_mgr,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        azimuth = cover_auto._get_cover_azimuth()
        assert azimuth == 0.0


class TestValidateCoverState:
    """Test _validate_cover_state method."""

    def test_validate_cover_state_valid(self, cover_automation, mock_state):
        """Test validation of valid cover state."""
        result = cover_automation._validate_cover_state(mock_state)
        assert result is True

    def test_validate_cover_state_none(self, cover_automation):
        """Test validation when state is None."""
        result = cover_automation._validate_cover_state(None)
        assert result is False

    def test_validate_cover_state_none_state_value(self, cover_automation):
        """Test validation when state.state is None."""
        state = MagicMock()
        state.state = None
        result = cover_automation._validate_cover_state(state)
        assert result is False

    def test_validate_cover_state_empty_string(self, cover_automation):
        """Test validation when state is empty string."""
        state = MagicMock()
        state.state = ""
        result = cover_automation._validate_cover_state(state)
        assert result is False

    def test_validate_cover_state_unavailable(self, cover_automation):
        """Test validation when state is unavailable."""
        state = MagicMock()
        state.state = STATE_UNAVAILABLE
        result = cover_automation._validate_cover_state(state)
        assert result is False

    def test_validate_cover_state_unknown(self, cover_automation):
        """Test validation when state is unknown."""
        state = MagicMock()
        state.state = STATE_UNKNOWN
        result = cover_automation._validate_cover_state(state)
        assert result is False


class TestIsCoverMoving:
    """Test _is_cover_moving method."""

    def test_is_cover_moving_opening(self, cover_automation):
        """Test detection of opening cover."""
        state = MagicMock()
        state.state = STATE_OPENING
        result = cover_automation._is_cover_moving(state)
        assert result is True

    def test_is_cover_moving_closing(self, cover_automation):
        """Test detection of closing cover."""
        state = MagicMock()
        state.state = STATE_CLOSING
        result = cover_automation._is_cover_moving(state)
        assert result is True

    def test_is_cover_moving_open(self, cover_automation):
        """Test detection when cover is open (not moving)."""
        state = MagicMock()
        state.state = STATE_OPEN
        result = cover_automation._is_cover_moving(state)
        assert result is False

    def test_is_cover_moving_closed(self, cover_automation):
        """Test detection when cover is closed (not moving)."""
        state = MagicMock()
        state.state = STATE_CLOSED
        result = cover_automation._is_cover_moving(state)
        assert result is False

    def test_is_cover_moving_case_insensitive(self, cover_automation):
        """Test that state check is case insensitive."""
        state = MagicMock()
        state.state = "OPENING"
        result = cover_automation._is_cover_moving(state)
        assert result is True

    @pytest.mark.parametrize("moving_state", [STATE_OPENING, STATE_CLOSING])
    def test_is_cover_moving_recent_movement(self, cover_automation, mock_logger, moving_state):
        """A cover that started moving recently is skipped."""
        state = MagicMock()
        state.state = moving_state
        state.last_changed = datetime.now(timezone.utc) - timedelta(seconds=30)

        assert cover_automation._is_cover_moving(state) is True
        mock_logger.warning.assert_not_called()

    @pytest.mark.parametrize("moving_state", [STATE_OPENING, STATE_CLOSING])
    def test_is_cover_moving_stuck_state_is_not_moving(self, cover_automation, mock_logger, moving_state):
        """A cover reporting a moving state beyond the timeout is assumed stuck and processed.

        Scenario: the cover's final state report got lost after it opened in the morning, so it
        kept reporting "opening" for hours. Skipping it made a one-time evening closure miss it.
        """
        state = MagicMock()
        state.state = moving_state
        state.last_changed = datetime.now(timezone.utc) - const.COVER_MOVING_STUCK_TIMEOUT - timedelta(seconds=10)

        assert cover_automation._is_cover_moving(state) is False
        mock_logger.warning.assert_called_once()
        assert "assuming the state is stuck" in mock_logger.warning.call_args[0][0]

    def test_is_cover_moving_stuck_state_warns_once_per_stuck_state(
        self, mock_resolved_config, basic_config, mock_ha_interface, mock_logger
    ):
        """A stuck state is warned about once, independently of evaluation timing.

        The first detection may happen long after the timeout, e.g., after a blocked time range,
        and the cover may be evaluated several times per cycle. The warning state must also
        survive CoverAutomation being recreated every cycle.
        """
        history_manager = CoverPositionHistoryManager()
        stuck_since = datetime.now(timezone.utc) - timedelta(hours=3)

        def is_moving(last_changed: datetime) -> bool:
            state = MagicMock()
            state.state = STATE_OPENING
            state.last_changed = last_changed
            # A new instance per evaluation, as in the automation engine
            cover_automation = CoverAutomation(
                entity_id="cover.test",
                resolved=mock_resolved_config,
                config=basic_config,
                cover_pos_history_mgr=history_manager,
                ha_interface=mock_ha_interface,
                logger=mock_logger,
            )
            return cover_automation._is_cover_moving(state)

        # First detection, hours after the timeout: warning
        assert is_moving(stuck_since) is False
        assert mock_logger.warning.call_count == 1

        # Same stuck state again: debug only
        assert is_moving(stuck_since) is False
        assert mock_logger.warning.call_count == 1
        assert any("assuming the state is stuck" in call[0][0] for call in mock_logger.debug.call_args_list)

        # A new stuck state (the state changed in between): warning again
        assert is_moving(stuck_since + timedelta(minutes=30)) is False
        assert mock_logger.warning.call_count == 2

    def test_is_cover_moving_without_timestamp(self, cover_automation):
        """Without a valid timestamp, a moving state is trusted."""
        state = MagicMock()
        state.state = STATE_OPENING
        state.last_changed = None

        assert cover_automation._is_cover_moving(state) is True

    @pytest.mark.parametrize(
        "supported_features",
        [CoverEntityFeature.SET_POSITION, CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE],
        ids=["position", "binary"],
    )
    @pytest.mark.parametrize(
        ("moving_duration", "expect_plan"),
        [
            (timedelta(seconds=30), False),  # Really moving: skipped
            (timedelta(hours=3), True),  # Stuck in "opening": evening closure closes it
        ],
        ids=["moving", "stuck"],
    )
    async def test_evaluate_evening_closure_with_moving_state(
        self,
        mock_resolved_config,
        basic_config,
        mock_cover_pos_history_mgr,
        mock_ha_interface,
        mock_logger,
        mock_state,
        moving_duration,
        expect_plan,
        supported_features,
    ):
        """Evening closure skips a moving cover, but not one that is stuck in a moving state.

        This applies to covers with and without position support.
        """

        mock_resolved_config.lock_mode = LockMode.UNLOCKED
        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        mock_resolved_config.evening_closure_max_closure = 10
        mock_state.state = STATE_OPENING
        mock_state.last_changed = datetime.now(timezone.utc) - moving_duration
        mock_state.attributes["supported_features"] = supported_features
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=mock_cover_pos_history_mgr,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        evening_sensor_data = make_sensor_data(
            sun_azimuth=270.0,
            sun_elevation=-5.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=True,
            post_evening_closure=False,
        )

        _cover_state, plan, _ownership_debug_snapshot = await cover_automation.evaluate(mock_state, evening_sensor_data)

        if expect_plan:
            assert plan is not None
            assert plan.decision.control_reason == MovementControlReason.EVENING_CLOSURE
            assert plan.decision.desired_position == 10
        else:
            assert plan is None


class TestGetCoverPosition:
    """Test _get_cover_position method."""

    def test_get_cover_position_with_set_position_feature(self, cover_automation):
        """Test getting position from cover that supports SET_POSITION."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: 75}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 75

    def test_get_cover_position_with_set_position_feature_zero(self, cover_automation):
        """Test getting position 0 (fully closed)."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: 0}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 0

    def test_get_cover_position_with_set_position_feature_hundred(self, cover_automation):
        """Test getting position 100 (fully open)."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: 100}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 100

    def test_get_cover_position_missing_attribute(self, cover_automation):
        """Test handling missing position attribute when feature is supported."""
        state = MagicMock()
        state.attributes = {}  # No position attribute
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100  # Default to fully open

    def test_get_cover_position_none_attribute(self, cover_automation):
        """Test handling None position attribute."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: None}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100

    def test_get_cover_position_invalid_attribute_type(self, cover_automation):
        """Test handling invalid position attribute type."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: "invalid"}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100

    def test_get_cover_position_binary_cover_open(self, cover_automation):
        """Test binary cover (no SET_POSITION) in open state."""
        state = MagicMock()
        state.state = STATE_OPEN
        features = 0  # No SET_POSITION feature

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 100

    def test_get_cover_position_binary_cover_closed(self, cover_automation):
        """Test binary cover in closed state."""
        state = MagicMock()
        state.state = STATE_CLOSED
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 0

    def test_get_cover_position_binary_cover_opening(self, cover_automation):
        """Binary cover stuck in opening state is assumed to be open.

        A moving state only reaches position detection if the cover is stuck in it.
        """
        state = MagicMock()
        state.state = STATE_OPENING
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 100

    def test_get_cover_position_binary_cover_closing(self, cover_automation):
        """Binary cover stuck in closing state is assumed to be closed.

        A moving state only reaches position detection if the cover is stuck in it.
        """
        state = MagicMock()
        state.state = STATE_CLOSING
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 0

    def test_get_cover_position_binary_cover_unknown_state(self, cover_automation):
        """Test binary cover with unknown state."""
        state = MagicMock()
        state.state = "weird_state"
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100

    def test_get_cover_position_binary_cover_none_state(self, cover_automation):
        """Test binary cover with None state."""
        state = MagicMock()
        state.state = None
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100

    def test_get_cover_position_binary_cover_case_insensitive(self, cover_automation):
        """Test binary cover state checking is case insensitive."""
        state = MagicMock()
        state.state = "OPEN"
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 100

    def test_get_cover_position_float_conversion(self, cover_automation):
        """Test that float position values are converted to int."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: 75.7}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 75

    def test_get_cover_position_edge_case_over_100(self, cover_automation):
        """Test handling position value over 100."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: 150}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 150  # Returns actual value, clamping happens elsewhere

    def test_get_cover_position_edge_case_negative(self, cover_automation):
        """Test handling negative position value."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: -10}
        features = CoverEntityFeature.SET_POSITION

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == -10  # Returns actual value, clamping happens elsewhere

    def test_get_cover_position_mixed_features(self, cover_automation):
        """Test cover with multiple features including SET_POSITION."""
        state = MagicMock()
        state.attributes = {ATTR_CURRENT_POSITION: 50}
        features = CoverEntityFeature.SET_POSITION | CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 50

    def test_get_cover_position_no_features_open_state(self, cover_automation):
        """Test cover with no features advertised but open state."""
        state = MagicMock()
        state.state = STATE_OPEN
        features = 0

        success, position = cover_automation._get_cover_position(state, features)
        assert success is True
        assert position == 100

    def test_get_cover_position_exception_handling_with_state_access(self, cover_automation):
        """Test exception handling when state access raises exception."""
        state = MagicMock()
        state.state = MagicMock(side_effect=AttributeError("No state"))
        state.attributes = {}
        features = 0  # Binary cover

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100  # Defaults to fully open

    def test_get_cover_position_exception_handling_type_error(self, cover_automation):
        """Test exception handling when state access raises TypeError."""
        state = MagicMock()
        state.state = MagicMock(side_effect=TypeError("Invalid state"))
        state.attributes = {}
        features = 0  # Binary cover

        success, position = cover_automation._get_cover_position(state, features)
        assert success is False
        assert position == 100  # Defaults to fully open


class TestCheckManualOverride:
    """Test _check_manual_override method."""

    def test_get_manual_override_remaining_active(self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config):
        """Test remaining override time when manual override is active."""
        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        remaining = cover_automation._get_manual_override_remaining(75)

        assert remaining is not None
        assert 3498 <= remaining <= 3500

    def test_check_manual_override_no_history(self, cover_automation, mock_cover_pos_history_mgr):
        """Test when there's no position history."""
        mock_cover_pos_history_mgr.get_latest_entry.return_value = None
        result = cover_automation._check_manual_override(50)
        assert result is False

    def test_check_manual_override_position_unchanged(self, cover_automation, mock_cover_pos_history_mgr):
        """Test when position hasn't changed."""
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        result = cover_automation._check_manual_override(50)
        assert result is False

    def test_check_manual_override_tilt_unchanged(self, cover_automation, mock_cover_pos_history_mgr):
        """Tilt-capable covers should not trigger override when tilt is unchanged."""

        entry = PositionEntry(
            position=50,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=100),
            cover_moved=True,
            tilt_position=25,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        result = cover_automation._check_manual_override(50, 25)

        assert result is False

    def test_check_manual_override_active(self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config):
        """Test when manual override is active."""
        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        result = cover_automation._check_manual_override(75)  # Position changed
        assert result is True

    def test_check_manual_override_active_on_tilt_change(self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config):
        """A tilt-only external change should trigger manual override."""

        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(
            position=50,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=100),
            cover_moved=True,
            tilt_position=30,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        result = cover_automation._check_manual_override(50, 70)

        assert result is True

    def test_check_manual_override_logs_exact_change_dimension(
        self,
        cover_automation,
        mock_cover_pos_history_mgr,
        mock_resolved_config,
    ):
        """Manual-override logs should describe whether tilt or both dimensions changed."""

        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(
            position=50,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=100),
            cover_moved=True,
            tilt_position=20,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        cover_automation._log_cover_msg = MagicMock()

        cover_automation._check_manual_override(50, 40)
        tilt_message = cover_automation._log_cover_msg.call_args.args[0]
        assert "tilt changed externally" in tilt_message

        cover_automation._log_cover_msg.reset_mock()
        cover_automation._check_manual_override(65, 40)
        both_message = cover_automation._log_cover_msg.call_args.args[0]
        assert "position and tilt changed externally" in both_message


class TestProcessLockMode:
    """Test _process_lock_mode behavior."""

    async def test_process_lock_mode_hold_position_blocks_automation(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface
    ):
        """Hold-position lock should set lock attrs without moving cover or tilt."""

        mock_resolved_config.lock_mode = LockMode.HOLD_POSITION
        cover_state = CoverState()

        locked = await cover_automation._process_lock_mode(
            cover_state,
            current_pos=55,
            features=CoverEntityFeature.SET_POSITION,
        )

        assert locked is True
        assert cover_state.pos_target_desired == 55
        assert cover_state.pos_target_final == 55
        mock_cover_pos_history_mgr.clear_closed_by_automation.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            55,
            cover_moved=False,
            tilt_position=None,
        )
        mock_ha_interface.set_cover_position.assert_not_called()
        mock_ha_interface.set_cover_tilt_position.assert_not_called()

    async def test_process_lock_mode_force_open_applies_open_tilt_when_supported(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface
    ):
        """Force-open lock should enforce both cover position and fully open tilt."""

        mock_resolved_config.lock_mode = LockMode.FORCE_OPEN
        cover_automation._cover_supports_tilt = True
        mock_ha_interface.set_cover_position.return_value = 100
        mock_ha_interface.set_cover_tilt_position = AsyncMock(return_value=100)
        cover_state = CoverState()

        locked = await cover_automation._process_lock_mode(
            cover_state,
            current_pos=25,
            features=CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )

        assert locked is True
        assert cover_state.pos_target_desired == 100
        assert cover_state.pos_target_final == 100
        assert cover_state.tilt_target == 100
        mock_ha_interface.set_cover_position.assert_called_once_with(
            "cover.test",
            100,
            CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )
        mock_ha_interface.set_cover_tilt_position.assert_called_once_with(
            "cover.test",
            100,
            CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            100,
            cover_moved=True,
            tilt_position=100,
        )
        recent_call = mock_cover_pos_history_mgr.set_recent_automation_action.call_args
        assert recent_call is not None
        assert recent_call.args == ("cover.test",)
        assert recent_call.kwargs["expected_position"] == 100
        assert recent_call.kwargs["allowed_position_drift"] == mock_resolved_config.covers_min_position_delta
        assert recent_call.kwargs["expected_tilt_position"] == 100
        assert recent_call.kwargs["allowed_tilt_drift"] == mock_resolved_config.tilt_drift_tolerance
        assert isinstance(recent_call.kwargs["expires_at"], datetime)

    async def test_process_lock_mode_force_open_logs_tilt_errors(
        self, cover_automation, mock_resolved_config, mock_ha_interface, mock_logger
    ):
        """Force-open lock should log tilt-service failures without aborting lock enforcement."""

        mock_resolved_config.lock_mode = LockMode.FORCE_OPEN
        cover_automation._cover_supports_tilt = True
        mock_ha_interface.set_cover_tilt_position = AsyncMock(side_effect=RuntimeError("lock open tilt boom"))
        cover_state = CoverState()

        locked = await cover_automation._process_lock_mode(
            cover_state,
            current_pos=100,
            features=CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )

        assert locked is True
        assert cover_state.pos_target_desired == 100
        assert cover_state.pos_target_final == 100
        assert cover_state.tilt_target is None
        mock_logger.error.assert_called_once_with("[cover.test] Failed to set lock tilt: lock open tilt boom")

    async def test_process_lock_mode_force_open_falls_back_to_current_tilt_when_tilt_command_fails(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger
    ):
        """Force-open lock should preserve the live tilt snapshot if the tilt command fails."""

        mock_resolved_config.lock_mode = LockMode.FORCE_OPEN
        cover_automation._cover_supports_tilt = True
        mock_ha_interface.set_cover_position.return_value = 100
        mock_ha_interface.set_cover_tilt_position = AsyncMock(side_effect=RuntimeError("lock open tilt boom"))
        cover_state = CoverState(tilt_current=35)

        locked = await cover_automation._process_lock_mode(
            cover_state,
            current_pos=25,
            features=CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )

        assert locked is True
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            100,
            cover_moved=True,
            tilt_position=35,
        )
        mock_logger.error.assert_called_once_with("[cover.test] Failed to set lock tilt: lock open tilt boom")

    async def test_process_lock_mode_force_close_logs_tilt_errors(
        self, cover_automation, mock_resolved_config, mock_ha_interface, mock_logger
    ):
        """Force-close lock should log tilt-service failures without aborting lock enforcement."""

        mock_resolved_config.lock_mode = LockMode.FORCE_CLOSE
        cover_automation._cover_supports_tilt = True
        mock_ha_interface.set_cover_tilt_position = AsyncMock(side_effect=RuntimeError("lock tilt boom"))
        cover_state = CoverState()

        locked = await cover_automation._process_lock_mode(
            cover_state,
            current_pos=0,
            features=CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )

        assert locked is True
        assert cover_state.pos_target_desired == 0
        assert cover_state.pos_target_final == 0
        assert cover_state.tilt_target is None
        mock_logger.error.assert_called_once_with("[cover.test] Failed to set lock tilt: lock tilt boom")

    async def test_process_lock_mode_force_close_falls_back_to_current_tilt_when_tilt_command_fails(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger
    ):
        """Force-close lock should preserve the live tilt snapshot if the tilt command fails."""

        mock_resolved_config.lock_mode = LockMode.FORCE_CLOSE
        cover_automation._cover_supports_tilt = True
        mock_ha_interface.set_cover_tilt_position = AsyncMock(side_effect=RuntimeError("lock tilt boom"))
        cover_state = CoverState(tilt_current=70)

        locked = await cover_automation._process_lock_mode(
            cover_state,
            current_pos=0,
            features=CoverEntityFeature.SET_POSITION | CoverEntityFeature.SET_TILT_POSITION,
        )

        assert locked is True
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            0,
            cover_moved=False,
            tilt_position=70,
        )
        mock_logger.error.assert_called_once_with("[cover.test] Failed to set lock tilt: lock tilt boom")


class TestEnforceLockedPosition:
    """Test direct locked-position enforcement branches."""

    async def test_enforce_locked_position_skips_move_when_already_at_target(
        self, cover_automation, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger
    ):
        """Lock enforcement should only log and persist state when the cover is already at target."""

        cover_automation.resolved.lock_mode = LockMode.FORCE_CLOSE
        cover_state = CoverState()

        await cover_automation._enforce_locked_position(
            cover_state,
            current_pos=0,
            target_pos=0,
            features=CoverEntityFeature.SET_POSITION,
        )

        assert cover_state.pos_target_desired == 0
        assert cover_state.pos_target_final == 0
        mock_ha_interface.set_cover_position.assert_not_called()
        mock_cover_pos_history_mgr.add.assert_not_called()
        mock_cover_pos_history_mgr.set_recent_automation_action.assert_not_called()
        mock_logger.info.assert_any_call("[cover.test] Lock active (force_close), already at target position (0%)")

    async def test_enforce_locked_position_moves_cover_and_records_recent_action(
        self, cover_automation, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger
    ):
        """Lock enforcement should move the cover, record the action, and persist moved state."""

        cover_automation.resolved.lock_mode = LockMode.FORCE_OPEN
        mock_ha_interface.set_cover_position.return_value = 100
        cover_state = CoverState()

        await cover_automation._enforce_locked_position(
            cover_state,
            current_pos=35,
            target_pos=100,
            features=CoverEntityFeature.SET_POSITION,
        )

        assert cover_state.pos_target_desired == 100
        assert cover_state.pos_target_final == 100
        mock_ha_interface.set_cover_position.assert_called_once_with("cover.test", 100, CoverEntityFeature.SET_POSITION)
        mock_cover_pos_history_mgr.set_recent_automation_action.assert_not_called()
        mock_cover_pos_history_mgr.add.assert_not_called()
        mock_logger.info.assert_any_call("[cover.test] Lock active (force_open), moving to target position (100%)")

    async def test_enforce_locked_position_logs_and_recovers_from_service_error(
        self, cover_automation, mock_cover_pos_history_mgr, mock_ha_interface, mock_logger
    ):
        """Lock enforcement should not propagate position service failures."""

        cover_automation.resolved.lock_mode = LockMode.FORCE_OPEN
        mock_ha_interface.set_cover_position.side_effect = RuntimeError("lock move boom")
        cover_state = CoverState()

        await cover_automation._enforce_locked_position(
            cover_state,
            current_pos=35,
            target_pos=100,
            features=CoverEntityFeature.SET_POSITION,
        )

        assert cover_state.pos_target_desired == 100
        assert cover_state.pos_target_final == 35
        mock_cover_pos_history_mgr.set_recent_automation_action.assert_not_called()
        mock_cover_pos_history_mgr.add.assert_not_called()
        mock_logger.error.assert_called_once_with("[cover.test] Failed to enforce lock position: lock move boom")


class TestDetermineTargetTilt:
    """Test _determine_target_tilt branch selection."""

    def test_determine_target_tilt_external_uses_global_external_value(
        self, cover_automation, basic_config, sensor_data, mock_resolved_config
    ):
        """Global EXTERNAL tilt mode should use the configured global external value."""

        mock_resolved_config.tilt_mode_day = TiltMode.EXTERNAL
        basic_config[const.NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY] = 37
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert target == 37

    def test_determine_target_tilt_external_prefers_per_cover_value_when_per_cover_mode_is_external(
        self, cover_automation, basic_config, sensor_data, mock_resolved_config
    ):
        """Per-cover EXTERNAL mode should use the per-cover external tilt value over the global one."""

        mock_resolved_config.tilt_mode_day = TiltMode.MANUAL
        basic_config[f"cover.test_{const.COVER_SFX_TILT_MODE_DAY}"] = TiltMode.EXTERNAL
        basic_config[f"cover.test_{const.COVER_SFX_TILT_EXTERNAL_VALUE_DAY}"] = 61
        basic_config[const.NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY] = 22
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert target == 61

    def test_determine_target_tilt_external_logs_and_skips_without_value(
        self, cover_automation, sensor_data, mock_resolved_config, mock_logger
    ):
        """External tilt mode should log and skip when no external value is available."""

        mock_resolved_config.tilt_mode_day = TiltMode.EXTERNAL
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert target is None
        mock_logger.debug.assert_any_call("[cover.test] External tilt mode active but no external value is set, skipping")

    def test_determine_target_tilt_external_uses_per_cover_night_value_when_night_mode_is_external(
        self, cover_automation, basic_config, sensor_data, mock_resolved_config
    ):
        """Night closure should resolve the per-cover night external tilt value when overridden."""

        mock_resolved_config.tilt_mode_night = TiltMode.MANUAL
        basic_config[f"cover.test_{const.COVER_SFX_TILT_MODE_NIGHT}"] = TiltMode.EXTERNAL
        basic_config[f"cover.test_{const.COVER_SFX_TILT_EXTERNAL_VALUE_NIGHT}"] = 13
        basic_config[const.NUMBER_KEY_TILT_EXTERNAL_VALUE_NIGHT] = 71
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE, False),
            cover_moved=False,
        )

        assert target == 13

    def test_determine_target_tilt_set_value_uses_day_and_night_config(self, cover_automation, sensor_data, mock_resolved_config):
        """Set-value tilt mode should use the configured fixed day/night tilt values."""

        mock_resolved_config.tilt_mode_day = TiltMode.SET_VALUE
        mock_resolved_config.tilt_mode_night = TiltMode.SET_VALUE
        mock_resolved_config.tilt_set_value_day = 42
        mock_resolved_config.tilt_set_value_night = 7
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        day_target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )
        night_target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE, False),
            cover_moved=False,
        )

        assert day_target == 42
        assert night_target == 7

    def test_determine_target_tilt_returns_none_for_unknown_mode(self, cover_automation, sensor_data, mock_resolved_config):
        """Unexpected tilt modes should safely return no target."""

        mock_resolved_config.tilt_mode_day = "unexpected"
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert target is None

    def test_determine_target_tilt_returns_none_when_cover_moved_to_fully_open(self, cover_automation, sensor_data, mock_resolved_config):
        """Tilt resolution should short-circuit when the effective position is fully open after movement."""

        mock_resolved_config.tilt_mode_day = TiltMode.OPEN
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, pos_target_final=100, tilt_current=10, sun_hitting=True, sun_azimuth_diff=10.0)

        target = cover_automation._determine_target_tilt(
            cover_state,
            sensor_data,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=True,
        )

        assert target is None


class TestExternalTiltValueResolution:
    """Test raw external tilt value resolution and validation."""

    def test_get_external_tilt_value_logs_and_skips_invalid_global_day_value(self, cover_automation, basic_config, mock_logger):
        """Invalid global day external tilt values should be rejected before service calls."""

        basic_config[const.NUMBER_KEY_TILT_EXTERNAL_VALUE_DAY] = "bad-value"

        target = cover_automation._get_external_tilt_value(is_night=False)

        assert target is None
        mock_logger.warning.assert_any_call("[cover.test] Invalid external tilt value for tilt_external_value_day: 'bad-value', skipping")

    def test_get_external_tilt_value_logs_and_skips_out_of_range_per_cover_night_value(self, cover_automation, basic_config, mock_logger):
        """Out-of-range per-cover night external tilt values should be rejected when night mode is overridden."""

        basic_config[f"cover.test_{const.COVER_SFX_TILT_MODE_NIGHT}"] = TiltMode.EXTERNAL
        basic_config[f"cover.test_{const.COVER_SFX_TILT_EXTERNAL_VALUE_NIGHT}"] = 101
        basic_config[const.NUMBER_KEY_TILT_EXTERNAL_VALUE_NIGHT] = 44

        target = cover_automation._get_external_tilt_value(is_night=True)

        assert target is None
        mock_logger.warning.assert_any_call(
            "[cover.test] External tilt value out of range for cover.test_cover_tilt_external_value_night: 101, skipping"
        )


class TestExternalDaytimePositionResolution:
    """Test normal-daytime external position resolution."""

    def test_get_daytime_target_uses_global_external_position(self, cover_automation, basic_config):
        """Global external daytime control should use the global number value."""

        basic_config[const.NUMBER_KEY_DAYTIME_EXTERNAL_POSITION] = 42

        assert cover_automation._get_daytime_target(const.DaytimeStrategy.EXTERNAL) == 42

    def test_get_daytime_target_prefers_per_cover_external_position(self, cover_automation, basic_config):
        """A per-cover external strategy should select its own stored target."""

        basic_config[f"cover.test_{const.COVER_SFX_DAYTIME_STRATEGY}"] = const.DaytimeStrategy.EXTERNAL.value
        basic_config[f"cover.test_{const.COVER_SFX_DAYTIME_EXTERNAL_POSITION}"] = 61
        basic_config[const.NUMBER_KEY_DAYTIME_EXTERNAL_POSITION] = 22

        assert cover_automation._get_daytime_target(const.DaytimeStrategy.EXTERNAL) == 61

    @pytest.mark.parametrize(
        ("external_position", "log_method"),
        [
            ("invalid", "debug"),
            (const.COVER_POS_FULLY_OPEN + 1, "warning"),
        ],
    )
    def test_get_daytime_target_skips_invalid_external_position(
        self, cover_automation, basic_config, mock_logger, external_position, log_method
    ):
        """Malformed external positions should be skipped before movement is considered."""

        basic_config[const.NUMBER_KEY_DAYTIME_EXTERNAL_POSITION] = external_position

        assert cover_automation._get_daytime_target(const.DaytimeStrategy.EXTERNAL) is None
        getattr(mock_logger, log_method).assert_called_once()


class TestDaytimeConfigurationResolution:
    """Test safe fallback behavior for malformed daytime configuration."""

    def test_invalid_daytime_strategy_falls_back_to_global_strategy(
        self, cover_automation, basic_config, mock_logger, mock_resolved_config
    ):
        """An invalid per-cover strategy should retain the configured global strategy."""

        basic_config[f"cover.test_{const.COVER_SFX_DAYTIME_STRATEGY}"] = "invalid"
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.PRIVACY

        assert cover_automation._get_effective_daytime_strategy() == const.DaytimeStrategy.PRIVACY
        mock_logger.warning.assert_called_once()

    def test_non_string_daytime_strategy_uses_safe_opening_default(self, cover_automation, basic_config):
        """A non-string strategy value should fall back to the safe opening strategy."""

        basic_config[f"cover.test_{const.COVER_SFX_DAYTIME_STRATEGY}"] = None

        assert cover_automation._get_effective_daytime_strategy() == const.DaytimeStrategy.LET_LIGHT_IN

    @pytest.mark.parametrize("directions", [None, "invalid"])
    def test_invalid_daytime_movement_directions_use_open_only_default(self, cover_automation, mock_resolved_config, directions):
        """Malformed direction settings should never permit an unintended closing move."""

        mock_resolved_config.daytime_movement_directions = directions

        assert cover_automation._get_daytime_movement_directions() == const.DaytimeMovementDirections.OPEN_ONLY


class TestMovementReasonHelpers:
    """Test manual-override helper behavior."""

    def test_get_manual_override_remaining_ignores_expected_recent_automation_drift(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Expected recent automation drift should not activate manual override."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.covers_min_position_delta = 5
        entry = PositionEntry(position=0, timestamp=datetime.now(timezone.utc) - timedelta(seconds=30), cover_moved=True)
        recent_automation_action = RecentAutomationAction(
            expected_position=0,
            allowed_position_drift=mock_resolved_config.covers_min_position_delta,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action

        remaining = cover_automation._get_manual_override_remaining(2)

        assert remaining is None
        mock_cover_pos_history_mgr.add.assert_called_once()
        mock_cover_pos_history_mgr.clear_recent_automation_action.assert_not_called()

    def test_get_manual_override_remaining_ignores_expected_recent_tilt_drift(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Expected recent tilt drift should not activate manual override."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.tilt_drift_tolerance = 5
        entry = PositionEntry(
            position=40,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=30),
            cover_moved=True,
            tilt_position=50,
        )
        recent_automation_action = RecentAutomationAction(
            expected_position=40,
            allowed_position_drift=mock_resolved_config.covers_min_position_delta,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
            expected_tilt_position=50,
            allowed_tilt_drift=mock_resolved_config.tilt_drift_tolerance,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action

        remaining = cover_automation._get_manual_override_remaining(40, 53)

        assert remaining is None
        mock_cover_pos_history_mgr.add.assert_called_once()
        mock_cover_pos_history_mgr.clear_recent_automation_action.assert_not_called()

    def test_get_manual_override_remaining_updates_owned_position_for_expected_recent_automation_drift(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Expected settle drift should keep the automation-owned position aligned with the live cover state."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.covers_min_position_delta = 5
        entry = PositionEntry(position=20, timestamp=datetime.now(timezone.utc) - timedelta(seconds=30), cover_moved=True)
        recent_automation_action = RecentAutomationAction(
            expected_position=20,
            allowed_position_drift=mock_resolved_config.covers_min_position_delta,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        remaining = cover_automation._get_manual_override_remaining(22)

        assert remaining is None
        mock_cover_pos_history_mgr.set_automation_owned_position.assert_called_once_with("cover.test", 22)

    def test_get_manual_override_remaining_keeps_manual_override_for_large_recent_automation_drift(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Large movement after recent automation should still count as manual override."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.covers_min_position_delta = 5
        entry = PositionEntry(position=0, timestamp=datetime.now(timezone.utc) - timedelta(seconds=30), cover_moved=True)
        recent_automation_action = RecentAutomationAction(
            expected_position=0,
            allowed_position_drift=mock_resolved_config.covers_min_position_delta,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action

        remaining = cover_automation._get_manual_override_remaining(12)

        assert remaining is not None
        mock_cover_pos_history_mgr.clear_recent_automation_action.assert_called_once_with("cover.test")

    def test_get_manual_override_remaining_keeps_manual_override_for_large_recent_tilt_drift(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Large recent tilt drift should still count as manual override."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.tilt_drift_tolerance = 5
        entry = PositionEntry(
            position=40,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=30),
            cover_moved=True,
            tilt_position=50,
        )
        recent_automation_action = RecentAutomationAction(
            expected_position=40,
            allowed_position_drift=mock_resolved_config.covers_min_position_delta,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
            expected_tilt_position=50,
            allowed_tilt_drift=mock_resolved_config.tilt_drift_tolerance,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action

        remaining = cover_automation._get_manual_override_remaining(40, 70)

        assert remaining is not None
        mock_cover_pos_history_mgr.clear_recent_automation_action.assert_called_once_with("cover.test")

    def test_get_manual_override_remaining_keeps_manual_override_when_tilt_outside_tolerance_only(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Tolerated position drift must not hide an excessive tilt change."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.covers_min_position_delta = 5
        mock_resolved_config.tilt_drift_tolerance = 5
        entry = PositionEntry(
            position=40,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=30),
            cover_moved=True,
            tilt_position=50,
        )
        recent_automation_action = RecentAutomationAction(
            expected_position=40,
            allowed_position_drift=5,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
            expected_tilt_position=50,
            allowed_tilt_drift=5,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action

        remaining = cover_automation._get_manual_override_remaining(42, 70)

        assert remaining is not None
        mock_cover_pos_history_mgr.clear_recent_automation_action.assert_called_once_with("cover.test")

    def test_get_manual_override_remaining_keeps_manual_override_when_position_outside_tolerance_only(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Tolerated tilt drift must not hide an excessive position change."""

        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.covers_min_position_delta = 5
        mock_resolved_config.tilt_drift_tolerance = 5
        entry = PositionEntry(
            position=40,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=30),
            cover_moved=True,
            tilt_position=50,
        )
        recent_automation_action = RecentAutomationAction(
            expected_position=40,
            allowed_position_drift=5,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
            expected_tilt_position=50,
            allowed_tilt_drift=5,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.get_recent_automation_action.return_value = recent_automation_action

        remaining = cover_automation._get_manual_override_remaining(60, 53)

        assert remaining is not None
        mock_cover_pos_history_mgr.clear_recent_automation_action.assert_called_once_with("cover.test")

    def test_get_manual_override_remaining_ignores_live_tilt_after_full_open_move(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """A full-open move should not treat the cover's automatic tilt report as manual movement."""

        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(
            position=100,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=30),
            cover_moved=True,
            tilt_position=None,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        remaining = cover_automation._get_manual_override_remaining(100, 100)

        assert remaining is None

    def test_check_manual_override_expired(self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config):
        """Test when manual override has expired."""
        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=3700), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        result = cover_automation._check_manual_override(75)  # Position changed but expired
        assert result is False

    def test_check_manual_override_future_timestamp(self, cover_automation, mock_cover_pos_history_mgr):
        """Test handling of future timestamp (system time change)."""
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) + timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        result = cover_automation._check_manual_override(75)
        assert result is False

    def test_should_ignore_manual_override_for_evening_closure(self, cover_automation, sensor_data, mock_resolved_config):
        """Test bypass applies to covers in the evening closure list."""
        mock_resolved_config.evening_closure_ignore_manual_override_duration = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.evening_closure = True

        result = cover_automation._should_ignore_manual_override(sensor_data)

        assert result is True

    def test_should_not_ignore_manual_override_for_other_covers(self, cover_automation, sensor_data, mock_resolved_config):
        """Test bypass does not apply to covers outside the evening closure list."""
        mock_resolved_config.evening_closure_ignore_manual_override_duration = True
        mock_resolved_config.evening_closure_cover_list = ("cover.other",)
        sensor_data.evening_closure = True

        result = cover_automation._should_ignore_manual_override(sensor_data)

        assert result is False

    def test_should_not_ignore_manual_override_during_post_evening_closure_keep_closed(
        self, cover_automation, sensor_data, mock_resolved_config
    ):
        """Test the sunset-only bypass does not extend into overnight keep-closed mode."""
        mock_resolved_config.evening_closure_ignore_manual_override_duration = True
        mock_resolved_config.evening_closure_keep_closed = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.evening_closure = False
        sensor_data.post_evening_closure = True

        result = cover_automation._should_ignore_manual_override(sensor_data)

        assert result is False

    async def test_process_keeps_automation_closed_marker_available_during_manual_override(
        self,
        cover_automation,
        mock_cover_pos_history_mgr,
        mock_state,
        sensor_data,
    ):
        """Manual override should keep passive reopening resumable after returning to the prior state."""

        entry = PositionEntry(position=0, timestamp=datetime.now(timezone.utc) - timedelta(seconds=30), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_state.attributes[ATTR_CURRENT_POSITION] = 50

        await cover_automation.process(mock_state, sensor_data)

        mock_cover_pos_history_mgr.clear_closed_by_automation.assert_not_called()

    def test_get_evening_closure_cause_for_keep_closed(self, cover_automation, sensor_data, mock_resolved_config):
        """Test overnight keep-closed maps to its dedicated evening control reason."""
        mock_resolved_config.evening_closure_keep_closed = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.post_evening_closure = True

        result = cover_automation._get_evening_closure_cause(sensor_data)

        assert result == MovementControlReason.EVENING_CLOSURE_HOLD

    def test_get_evening_closure_cause_returns_none_without_valid_external_time(self, cover_automation, sensor_data, mock_resolved_config):
        """External evening closure without a valid time should not trigger a control reason."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_mode = const.EveningClosureMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.has_valid_external_evening_closure_time = False

        result = cover_automation._get_evening_closure_cause(sensor_data)

        assert result is None


class TestCalculateSunHitting:
    """Test _calculate_sun_hitting method."""

    def test_calculate_sun_hitting_uses_per_cover_end_tolerance_override(self, cover_automation, mock_resolved_config):
        """Test that the per-cover end tolerance overrides the global tolerance."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_AZIMUTH_TOLERANCE_END}"] = 10

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=195.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 15.0

    def test_calculate_sun_hitting_uses_per_cover_start_tolerance_override(self, cover_automation, mock_resolved_config):
        """Test that the per-cover start tolerance overrides the global tolerance."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_AZIMUTH_TOLERANCE_START}"] = 10

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=165.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 15.0

    def test_calculate_sun_hitting_falls_back_when_per_cover_start_tolerance_invalid(self, cover_automation, mock_resolved_config):
        """Test that invalid per-cover start tolerance falls back to the global tolerance."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_AZIMUTH_TOLERANCE_START}"] = "invalid"

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=165.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is True
        assert diff == 15.0

    def test_calculate_sun_hitting_falls_back_to_global_end_when_only_start_is_overridden(self, cover_automation, mock_resolved_config):
        """Test that the global tolerance still applies on the end side when only start is overridden."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_AZIMUTH_TOLERANCE_START}"] = 10

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=195.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is True
        assert diff == 15.0

    def test_calculate_sun_hitting_direct_hit(self, cover_automation, mock_resolved_config):
        """Test when sun is directly hitting the window."""
        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=180.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is True
        assert diff == 0.0

    def test_calculate_sun_hitting_within_tolerance(self, cover_automation, mock_resolved_config):
        """Test when sun is within the global start/end tolerances."""
        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=200.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is True
        assert diff == 20.0

    def test_calculate_sun_hitting_outside_tolerance(self, cover_automation, mock_resolved_config):
        """Test when sun is outside azimuth tolerance."""
        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=250.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 70.0

    def test_calculate_sun_hitting_low_elevation(self, cover_automation, mock_resolved_config):
        """Test when sun elevation is below threshold."""
        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=180.0, sun_elevation=5.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 0.0

    def test_calculate_sun_hitting_above_global_max_elevation(self, cover_automation, mock_resolved_config):
        """Test when sun elevation is above the configured global maximum."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_elevation_max = 40.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=180.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 0.0

    def test_calculate_sun_hitting_uses_per_cover_min_elevation_override(self, cover_automation, mock_resolved_config):
        """Test that the per-cover minimum elevation overrides the global minimum."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_elevation_max = 90.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_ELEVATION_MIN}"] = 50

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=180.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 0.0

    def test_calculate_sun_hitting_uses_per_cover_max_elevation_override(self, cover_automation, mock_resolved_config):
        """Test that the per-cover maximum elevation overrides the global maximum."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_elevation_max = 90.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_ELEVATION_MAX}"] = 40

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=180.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is False
        assert diff == 0.0

    def test_calculate_sun_hitting_falls_back_when_per_cover_max_elevation_invalid(self, cover_automation, mock_resolved_config):
        """Test that invalid per-cover maximum elevation falls back to the global maximum."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_elevation_max = 90.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        cover_automation.config[f"{cover_automation.entity_id}_{const.COVER_SFX_SUN_ELEVATION_MAX}"] = "invalid"

        sun_hitting, diff = cover_automation._calculate_sun_hitting(sun_azimuth=180.0, sun_elevation=45.0, cover_azimuth=180.0)
        assert sun_hitting is True
        assert diff == 0.0

    def test_calculate_effective_sun_hitting_uses_pre_close_samples(self, cover_automation, mock_resolved_config):
        """Pre-close sun-path samples should count a future morning hit before the blocked range ends."""

        mock_resolved_config.sun_elevation_threshold = 10.0
        mock_resolved_config.sun_azimuth_tolerance = 30.0
        sensor_data = make_sensor_data(
            sun_azimuth=250.0,
            sun_elevation=45.0,
            temp_max=28.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
            sun_samples=((120.0, 5.0), (180.0, 20.0), (250.0, 45.0)),
            pre_closing=True,
        )

        sun_hitting, diff = cover_automation._calculate_effective_sun_hitting(sensor_data, cover_azimuth=180.0)

        assert sun_hitting is True
        assert diff == 0.0


class TestCalculateAngleDifference:
    """Test _calculate_angle_difference static method."""

    def test_calculate_angle_difference_same_angle(self):
        """Test difference between same angles."""
        diff = CoverAutomation._calculate_angle_difference(180.0, 180.0)
        assert diff == 0.0

    def test_calculate_angle_difference_standard(self):
        """Test standard angle difference."""
        diff = CoverAutomation._calculate_angle_difference(180.0, 135.0)
        assert diff == 45.0

    def test_calculate_angle_difference_wraparound(self):
        """Test angle difference with wraparound."""
        diff = CoverAutomation._calculate_angle_difference(0.0, 350.0)
        assert diff == 10.0

    def test_calculate_angle_difference_reverse_wraparound(self):
        """Test angle difference with reverse wraparound."""
        diff = CoverAutomation._calculate_angle_difference(350.0, 0.0)
        assert diff == 10.0

    def test_calculate_angle_difference_maximum(self):
        """Test maximum angle difference."""
        diff = CoverAutomation._calculate_angle_difference(0.0, 180.0)
        assert diff == 180.0

    def test_calculate_angle_difference_over_360(self):
        """Test angle difference with angles over 360."""
        diff = CoverAutomation._calculate_angle_difference(450.0, 90.0)
        assert diff == 0.0  # 450 % 360 = 90


class TestCalculateDesiredPosition:
    """Test _calculate_movement_decision method."""

    def test_calculate_movement_decision_heat_protection(self, cover_automation, mock_resolved_config):
        """Test desired position for heat protection (closing)."""
        mock_resolved_config.covers_max_closure = 0

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)
        assert decision.desired_position == 0  # Fully closed
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_heat_protection_keeps_more_closed_cover(
        self, cover_automation, mock_logger, mock_resolved_config, basic_config
    ):
        """Heat protection should not open a cover that is already more closed than the target."""

        mock_resolved_config.covers_max_closure = 30
        basic_config["cover.test_cover_max_closure"] = 30

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=0)

        assert decision.desired_position == 0
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 0%, desired position: 0%, keeping current position because it is already more closed than the heat protection position"
        )

    def test_calculate_movement_decision_heat_protection_relaxes_automation_owned_more_closed_cover(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr, basic_config
    ):
        """Heat protection may reopen toward its target when automation still owns a more-closed position."""

        mock_resolved_config.covers_max_closure = 30
        basic_config["cover.test_cover_max_closure"] = 30
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 0

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=0)

        assert decision.desired_position == 30
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_heat_protection_respects_morning_reopening_block(
        self, cover_automation, mock_logger, mock_resolved_config, mock_cover_pos_history_mgr, basic_config
    ):
        """Before the morning opening time, heat protection must not partially open an evening-closed cover."""

        mock_resolved_config.covers_max_closure = 30
        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_keep_closed = False
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        basic_config["cover.test_cover_max_closure"] = 30
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 0

        # Hot and sunny, but still before the morning opening time
        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=0)

        assert decision.desired_position == 0
        assert decision.direction == MovementDirection.HOLD
        # No heat protection reason: the cover stays owned by evening closure
        assert decision.control_reason is None
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 0%, desired position: 0%, keeping current position because morning reopening is still blocked"
        )

    def test_calculate_movement_decision_heat_protection_closes_further_during_morning_reopening_block(
        self, cover_automation, mock_resolved_config, basic_config
    ):
        """The morning reopening block only prevents opening: heat protection may still close a cover further."""

        mock_resolved_config.covers_max_closure = 30
        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        basic_config["cover.test_cover_max_closure"] = 30

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=80)

        assert decision.desired_position == 30
        assert decision.direction == MovementDirection.CLOSING
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION

    def test_calculate_movement_decision_heat_protection_keeps_user_closed_more_closed_cover(
        self, cover_automation, mock_logger, mock_resolved_config, mock_cover_pos_history_mgr, basic_config
    ):
        """Heat protection should not reopen a more-closed cover when automation no longer owns that position."""

        mock_resolved_config.covers_max_closure = 30
        basic_config["cover.test_cover_max_closure"] = 30
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 30

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=0)

        assert decision.desired_position == 0
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 0%, desired position: 0%, keeping current position because it is already more closed than the heat protection position"
        )

    def test_calculate_movement_decision_heat_protection_off_disables_closing(self, cover_automation, mock_resolved_config):
        """Heat protection off should suppress closing even when weather and sun would normally match."""

        mock_resolved_config.heat_protection_mode = HeatProtectionMode.OFF

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_heat_protection_forced_sunny_windows_keeps_azimuth_gate(
        self, cover_automation, mock_resolved_config
    ):
        """Forced sunny windows should ignore forecast booleans but still respect sun-hitting."""

        mock_resolved_config.heat_protection_mode = HeatProtectionMode.FORCED_SUNNY_WINDOWS

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=18.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)

        assert decision.desired_position == 0
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_heat_protection_forced_all_windows_ignores_azimuth(self, cover_automation, mock_resolved_config):
        """Forced all windows should ignore azimuth but still require elevation within range."""

        mock_resolved_config.heat_protection_mode = HeatProtectionMode.FORCED_ALL_WINDOWS

        sensor_data = make_sensor_data(
            sun_azimuth=90.0,
            sun_elevation=45.0,
            temp_max=18.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 0
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_let_light_in(self, cover_automation, mock_resolved_config):
        """Test desired position for letting light in (opening)."""
        mock_resolved_config.covers_min_closure = 100

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 100  # Fully open
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN

    def test_calculate_movement_decision_does_not_let_light_in_below_horizon(self, cover_automation, mock_logger, mock_resolved_config):
        """Default opening to let light in should not run when the sun is below the horizon."""

        mock_resolved_config.covers_min_closure = 100

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=-5.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 50
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 50%, desired position: 50%, keeping current position because the sun is below the horizon"
        )

    def test_calculate_movement_decision_allows_configured_pre_sunrise_morning_opening(self, cover_automation, mock_resolved_config):
        """A released morning opening may reopen an evening-closure cover before sunrise."""

        mock_resolved_config.covers_min_closure = 100
        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=-5.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
            pre_sunrise_morning_opening=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 100
        assert decision.direction == MovementDirection.OPENING
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN

    def test_calculate_movement_decision_reopens_from_logbook_fallback_without_managed_state(
        self, cover_automation, mock_cover_pos_history_mgr
    ):
        """Legacy persisted heat-protection reasons should still drive reopening when managed state is unavailable."""

        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = None
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=30)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_holds_when_weather_state_is_unknown_and_sun_hitting(
        self, cover_automation, mock_cover_pos_history_mgr
    ):
        """Weather-dependent movement should hold position when required weather state is unknown."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=None,
            temp_hot=None,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=0)

        assert decision.desired_position == 0
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_reopens_when_sun_stops_hitting_even_if_weather_unknown(
        self, cover_automation, mock_cover_pos_history_mgr
    ):
        """Sun geometry should still allow reopening when weather data is unavailable."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=None,
            temp_hot=None,
            weather_condition=None,
            weather_sunny=None,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=0)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_passive_reopens_after_automation_closure(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive mode reopens covers only when they were previously closed by automation."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=50,
            timestamp=datetime.now(timezone.utc) - timedelta(minutes=5),
            cover_moved=True,
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_passive_open_only_holds_closing_target(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr, basic_config
    ):
        """Passive daytime control should hold a target requiring a disabled closing direction."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_ONLY
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 30
        basic_config[f"cover.test_{const.COVER_SFX_MIN_CLOSURE}"] = 0

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=30)

        assert decision.desired_position == 30
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_passive_reopens_after_automation_closure_with_stale_latest_history(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive reopening should rely on automation ownership, not the mutable latest history entry."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 0
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=50,
            timestamp=datetime.now(timezone.utc) - timedelta(minutes=5),
            cover_moved=True,
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=0)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_passive_reopens_after_evening_closure_with_small_owned_position_drift(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive reopening should tolerate small overnight drift from the automation-owned evening-closure position."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.covers_min_position_delta = 5
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 20
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=20,
            automation_mode=AutomationMode.EVENING_CLOSURE,
        )
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=20,
            timestamp=datetime.now(timezone.utc) - timedelta(hours=8),
            cover_moved=True,
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=21)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_passive_does_not_reopen_below_horizon(
        self, cover_automation, mock_logger, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive reopening should not reopen covers below the horizon."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=0,
            timestamp=datetime.now(timezone.utc) - timedelta(minutes=5),
            cover_moved=True,
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=-5.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=0)

        assert decision.desired_position == 0
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 0%, desired position: 0%, keeping current position because the sun is below the horizon"
        )

    def test_calculate_movement_decision_passive_keeps_position_until_user_returns_to_automation_owned_state(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive mode should wait while the user leaves the cover away from the last automation-owned position."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=0,
            timestamp=datetime.now(timezone.utc) - timedelta(minutes=5),
            cover_moved=True,
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 50
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_passive_keeps_position_without_automation_closure(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive mode should not reopen covers that were not closed by automation."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = None

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 50
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_off_never_reopens(self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr):
        """Off mode should suppress automatic reopening even after automation closures."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.OFF
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 50
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_delays_auto_tilt_reopen_after_heat_protection(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Auto-tilt heat-protection reopening should prepare tilt first when a delay is configured."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.tilt_mode_day = TiltMode.AUTO
        mock_resolved_config.tilt_open_to_cover_open_delay = 2
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 50
        assert decision.control_reason == MovementControlReason.TILT_TO_COVER_OPEN_DELAY
        assert decision.lockout_protection_active is False
        mock_cover_pos_history_mgr.set_delayed_reopen_action.assert_called_once()

    def test_calculate_movement_decision_keeps_waiting_while_delayed_reopen_timer_active(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Auto-tilt heat-protection reopening should wait until the delayed reopen timer expires."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.tilt_mode_day = TiltMode.AUTO
        mock_resolved_config.tilt_open_to_cover_open_delay = 2
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_delayed_reopen_action.return_value = MagicMock(
            reopen_at=datetime.now(timezone.utc) + timedelta(seconds=30)
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 50
        assert decision.control_reason == MovementControlReason.TILT_TO_COVER_OPEN_DELAY
        assert decision.lockout_protection_active is False
        mock_cover_pos_history_mgr.set_delayed_reopen_action.assert_not_called()

    def test_calculate_movement_decision_reopens_after_delayed_auto_tilt_wait_elapsed(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Auto-tilt heat-protection reopening should open the cover after the delay elapsed."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.tilt_mode_day = TiltMode.AUTO
        mock_resolved_config.tilt_open_to_cover_open_delay = 2
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_delayed_reopen_action.return_value = MagicMock(
            reopen_at=datetime.now(timezone.utc) - timedelta(seconds=1)
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_does_not_delay_when_day_tilt_mode_is_not_auto(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Delayed reopening should be limited to effective day auto tilt mode."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.tilt_mode_day = TiltMode.MANUAL
        mock_resolved_config.tilt_open_to_cover_open_delay = 2
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False
        mock_cover_pos_history_mgr.set_delayed_reopen_action.assert_not_called()

    def test_calculate_movement_decision_passive_does_not_arm_or_keep_delayed_reopen_away_from_owned_state(
        self, cover_automation, mock_resolved_config, mock_cover_pos_history_mgr
    ):
        """Passive mode should cancel delayed reopen while the user leaves the cover away from the automation-owned position."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.tilt_mode_day = TiltMode.AUTO
        mock_resolved_config.tilt_open_to_cover_open_delay = 2
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=0,
            timestamp=datetime.now(timezone.utc) - timedelta(minutes=5),
            cover_moved=True,
        )
        mock_cover_pos_history_mgr.get_delayed_reopen_action.return_value = MagicMock(
            reopen_at=datetime.now(timezone.utc) + timedelta(seconds=30)
        )

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)

        assert decision.desired_position == 50
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False
        mock_cover_pos_history_mgr.set_delayed_reopen_action.assert_not_called()
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_called_once_with("cover.test")

    async def test_evaluate_records_manual_override_expiry_on_execution_plan(
        self, cover_automation, mock_cover_pos_history_mgr, mock_state
    ):
        """An expired manual override should be retained as execution context."""

        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=0,
            timestamp=datetime.now(timezone.utc) - timedelta(seconds=3700),
            cover_moved=True,
        )
        mock_cover_pos_history_mgr.was_manual_override_blocking.return_value = True
        mock_state.attributes[ATTR_CURRENT_POSITION] = 0

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        _cover_state, plan, _ownership_debug_snapshot = await cover_automation.evaluate(mock_state, sensor_data)

        assert plan is not None
        assert plan.decision == MovementDecision(100, MovementDirection.OPENING, MovementControlReason.DAYTIME_LET_LIGHT_IN, False)
        assert plan.manual_override_just_expired is True
        mock_cover_pos_history_mgr.clear_manual_override_blocked.assert_called_once_with("cover.test")

    @pytest.mark.parametrize(
        ("automation_mode", "daytime_strategy", "current_position", "owned_position", "external_target", "clears_ownership"),
        [
            (AutomationMode.HEAT_PROTECTION, const.DaytimeStrategy.LET_LIGHT_IN, 100, 0, None, True),
            (AutomationMode.EVENING_CLOSURE, const.DaytimeStrategy.EXTERNAL, 80, 0, 80, True),
            (AutomationMode.HEAT_PROTECTION, const.DaytimeStrategy.PRIVACY, 0, 0, None, False),
            (AutomationMode.HEAT_PROTECTION, const.DaytimeStrategy.EXTERNAL, 0, 0, 0, False),
        ],
    )
    async def test_evaluate_clears_ownership_only_for_matched_reopening_targets(
        self,
        mock_resolved_config,
        basic_config,
        mock_ha_interface,
        mock_logger,
        mock_state,
        automation_mode,
        daytime_strategy,
        current_position,
        owned_position,
        external_target,
        clears_ownership,
    ):
        """Matched daytime targets should clear only closing ownership that they reopen beyond."""

        history_manager = CoverPositionHistoryManager()
        history_manager.set_automation_managed_state(
            "cover.test",
            AutomationManagedState(position=owned_position, automation_mode=automation_mode),
        )
        mock_resolved_config.lock_mode = LockMode.UNLOCKED
        mock_resolved_config.daytime_strategy = daytime_strategy
        if external_target is not None:
            basic_config[const.NUMBER_KEY_DAYTIME_EXTERNAL_POSITION] = external_target
        mock_state.attributes[ATTR_CURRENT_POSITION] = current_position
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        _cover_state, plan, ownership_debug_snapshot = await cover_automation.evaluate(mock_state, sensor_data)

        assert plan is None
        assert (history_manager.get_automation_managed_state("cover.test") is None) is clears_ownership
        assert (ownership_debug_snapshot.automation_managed_mode is None) is clears_ownership
        mock_ha_interface.set_cover_position.assert_not_called()

    def test_calculate_movement_decision_reopens_after_evening_closure(self, cover_automation, mock_cover_pos_history_mgr):
        """Reopening after an evening-closure close should use the evening-closure reopening reason."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN

    def test_calculate_movement_decision_holds_opening_target_below_horizon(self, cover_automation, mock_cover_pos_history_mgr):
        """Normal daytime opening targets must hold below the horizon."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=-5.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 50
        assert decision.control_reason is None

    def test_calculate_movement_decision_pre_closing_never_opens_evening_closed_cover(
        self, cover_automation, mock_cover_pos_history_mgr, mock_logger
    ):
        """Pre-closing should never reopen or partially open a cover that is already more closed."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
            pre_closing=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=0)

        assert decision.desired_position == 0
        assert decision.control_reason is None
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 0%, desired position: 0%, keeping current position because it is already at the pre-closure position"
        )

    def test_calculate_movement_decision_pre_closing_keeps_more_closed_cover(
        self, cover_automation, mock_cover_pos_history_mgr, mock_logger, mock_resolved_config, basic_config
    ):
        """Pre-closing should keep a cover that is already more closed than the target."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_resolved_config.covers_max_closure = 30
        basic_config["cover.test_cover_max_closure"] = 30

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
            pre_closing=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=10)

        assert decision.desired_position == 10
        assert decision.control_reason is None
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 10%, desired position: 10%, keeping current position because it is already more closed than the pre-closure position"
        )

    def test_calculate_movement_decision_pre_closing_skips_reopening_when_conditions_do_not_match(
        self, cover_automation, mock_cover_pos_history_mgr, mock_logger
    ):
        """Pre-closing should hold position instead of using normal reopening behavior."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET

        sensor_data = make_sensor_data(
            sun_azimuth=90.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
            pre_closing=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=30)

        assert decision.desired_position == 30
        assert decision.control_reason is None
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 30%, desired position: 30%, keeping current position because pre-closing conditions don't apply"
        )

    def test_calculate_movement_decision_pre_closing_keeps_fully_open_cover(
        self, cover_automation, mock_cover_pos_history_mgr, mock_logger
    ):
        """Pre-closing should use the same no-op reason when a fully open cover does not need closing."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET

        sensor_data = make_sensor_data(
            sun_azimuth=90.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
            pre_closing=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=100)

        assert decision.desired_position == 100
        assert decision.control_reason is None
        mock_logger.info.assert_any_call(
            "[cover.test] Current position: 100%, desired position: 100%, keeping current position because pre-closing conditions don't apply"
        )

    def test_calculate_movement_decision_with_max_closure_limit(self, cover_automation, mock_resolved_config, basic_config):
        """Test desired position with max closure limit."""
        mock_resolved_config.covers_max_closure = 30
        basic_config["cover.test_cover_max_closure"] = 20

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)
        assert decision.desired_position == 20  # Per-cover override
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION

    def test_calculate_movement_decision_with_min_closure_limit(self, cover_automation, mock_resolved_config, basic_config):
        """Test desired position with min closure limit."""
        mock_resolved_config.covers_min_closure = 80
        basic_config["cover.test_cover_min_closure"] = 90

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 90  # Per-cover override
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN

    #
    # test_calculate_movement_decision_sunset_closing_in_list
    #
    def test_calculate_movement_decision_sunset_closing_in_list(self, cover_automation, mock_resolved_config):
        """Test evening closure takes priority when cover is in list and respects max closure limit."""

        mock_resolved_config.covers_max_closure = 0
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)

        # Sensor data with both sunset flag and heat protection conditions
        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=True,  # Sunset flag is set
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)
        assert decision.desired_position == 0  # Fully closed (max closure is 0, so no limit applied)
        assert decision.control_reason == MovementControlReason.EVENING_CLOSURE  # Sunset takes priority

    #
    # test_calculate_movement_decision_sunset_closing_not_in_list
    #
    def test_calculate_movement_decision_sunset_closing_not_in_list(self, cover_automation, mock_resolved_config):
        """Test sunset flag ignored when cover not in list."""

        mock_resolved_config.covers_max_closure = 0
        mock_resolved_config.evening_closure_cover_list = ("cover.other",)

        # Sensor data with sunset flag but cover not in list
        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=True,  # Sunset flag is set
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)
        assert decision.desired_position == 0  # Still closed
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION  # Falls back to heat protection

    #
    # test_calculate_movement_decision_sunset_closing_no_list_configured
    #
    def test_calculate_movement_decision_sunset_closing_no_list_configured(self, cover_automation, mock_resolved_config):
        """Test sunset flag ignored when no cover list configured."""

        mock_resolved_config.covers_max_closure = 0
        mock_resolved_config.evening_closure_cover_list = ()  # Empty list

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=True,  # Sunset flag is set
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)
        assert decision.desired_position == 0  # Still closed
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION  # Falls back to heat protection

    #
    # test_calculate_movement_decision_sunset_priority_over_opening
    #
    def test_calculate_movement_decision_sunset_priority_over_opening(self, cover_automation, mock_resolved_config):
        """Test evening closure prevents opening for light and respects max closure limit."""

        mock_resolved_config.covers_max_closure = 15  # Set max closure limit
        mock_resolved_config.evening_closure_max_closure = 15
        mock_resolved_config.covers_min_closure = 100
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)

        # Conditions would normally open covers (not hot, not sunny)
        sensor_data = make_sensor_data(
            sun_azimuth=90.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=True,  # But sunset flag is set
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 15  # Respects max closure limit
        assert decision.control_reason == MovementControlReason.EVENING_CLOSURE  # Sunset takes priority

    #
    # test_calculate_movement_decision_sunset_false_no_effect
    #
    def test_calculate_movement_decision_sunset_false_no_effect(self, cover_automation, mock_resolved_config):
        """Test that sunset flag False doesn't affect normal operation."""

        mock_resolved_config.covers_min_closure = 100
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)

        # Conditions for opening
        sensor_data = make_sensor_data(
            sun_azimuth=90.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,  # Sunset flag is False
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 100  # Open for light
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN  # Normal behavior

    #
    # test_calculate_movement_decision_sunset_closes_fully
    #
    def test_calculate_movement_decision_sunset_closes_fully(self, cover_automation, mock_resolved_config):
        """Test evening closure respects max closure limit (global config)."""

        mock_resolved_config.covers_max_closure = 30
        mock_resolved_config.evening_closure_max_closure = 30
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=True,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)
        assert decision.desired_position == 30  # Respects max closure limit
        assert decision.control_reason == MovementControlReason.EVENING_CLOSURE

    #
    # test_calculate_movement_decision_sunset_with_per_cover_evening_closure_limit
    #
    def test_calculate_movement_decision_sunset_with_per_cover_evening_closure_limit(
        self, cover_automation, mock_resolved_config, basic_config
    ):
        """Test evening closure respects per-cover max closure limit override."""

        mock_resolved_config.covers_max_closure = 30  # Global limit
        mock_resolved_config.evening_closure_max_closure = 30
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        basic_config[f"cover.test_{const.COVER_SFX_EVENING_CLOSURE_MAX_CLOSURE}"] = 20  # Per-cover override

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=25.0,
            temp_hot=False,
            weather_condition="clear",
            weather_sunny=False,
            evening_closure=True,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=50)
        assert decision.desired_position == 20  # Respects per-cover override
        assert decision.control_reason == MovementControlReason.EVENING_CLOSURE


class TestDaytimeMovementDecision:
    """Test normal daytime strategy decisions without legacy-reason adaptation."""

    @staticmethod
    def _normal_daytime_sensor(sun_elevation: float = 45.0) -> CoverSensorData:
        """Return sensor data that reaches normal daytime control."""

        return make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=sun_elevation,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

    @pytest.mark.parametrize(
        (
            "strategy",
            "directions",
            "external_target",
            "current_position",
            "expected_position",
            "expected_direction",
            "expected_reason",
        ),
        [
            (
                const.DaytimeStrategy.LET_LIGHT_IN,
                const.DaytimeMovementDirections.OPEN_ONLY,
                None,
                20,
                100,
                MovementDirection.OPENING,
                MovementControlReason.DAYTIME_LET_LIGHT_IN,
            ),
            (
                const.DaytimeStrategy.LET_LIGHT_IN,
                const.DaytimeMovementDirections.CLOSE_ONLY,
                None,
                20,
                20,
                MovementDirection.HOLD,
                None,
            ),
            (
                const.DaytimeStrategy.LET_LIGHT_IN,
                const.DaytimeMovementDirections.OPEN_AND_CLOSE,
                None,
                20,
                100,
                MovementDirection.OPENING,
                MovementControlReason.DAYTIME_LET_LIGHT_IN,
            ),
            (
                const.DaytimeStrategy.PRIVACY,
                const.DaytimeMovementDirections.OPEN_ONLY,
                None,
                80,
                80,
                MovementDirection.HOLD,
                None,
            ),
            (
                const.DaytimeStrategy.PRIVACY,
                const.DaytimeMovementDirections.CLOSE_ONLY,
                None,
                80,
                0,
                MovementDirection.CLOSING,
                MovementControlReason.DAYTIME_PRIVACY,
            ),
            (
                const.DaytimeStrategy.PRIVACY,
                const.DaytimeMovementDirections.OPEN_AND_CLOSE,
                None,
                80,
                0,
                MovementDirection.CLOSING,
                MovementControlReason.DAYTIME_PRIVACY,
            ),
            (
                const.DaytimeStrategy.EXTERNAL,
                const.DaytimeMovementDirections.OPEN_ONLY,
                100,
                20,
                100,
                MovementDirection.OPENING,
                MovementControlReason.DAYTIME_EXTERNAL_CONTROL,
            ),
            (
                const.DaytimeStrategy.EXTERNAL,
                const.DaytimeMovementDirections.CLOSE_ONLY,
                100,
                20,
                20,
                MovementDirection.HOLD,
                None,
            ),
            (
                const.DaytimeStrategy.EXTERNAL,
                const.DaytimeMovementDirections.OPEN_AND_CLOSE,
                0,
                80,
                0,
                MovementDirection.CLOSING,
                MovementControlReason.DAYTIME_EXTERNAL_CONTROL,
            ),
        ],
    )
    def test_daytime_strategy_respects_movement_directions(
        self,
        cover_automation,
        basic_config,
        mock_resolved_config,
        strategy,
        directions,
        external_target,
        current_position,
        expected_position,
        expected_direction,
        expected_reason,
    ):
        """Each strategy should move only in its configured allowed direction."""

        mock_resolved_config.daytime_strategy = strategy
        mock_resolved_config.daytime_movement_directions = directions
        if external_target is not None:
            basic_config[const.NUMBER_KEY_DAYTIME_EXTERNAL_POSITION] = external_target

        decision = cover_automation._calculate_movement_decision(
            self._normal_daytime_sensor(),
            sun_hitting=False,
            current_pos=current_position,
        )

        assert decision == MovementDecision(expected_position, expected_direction, expected_reason, False)

    def test_daytime_opening_holds_below_horizon_but_closing_continues(self, cover_automation, mock_resolved_config):
        """Below the horizon, normal daytime opening stops while privacy closing remains allowed."""

        mock_resolved_config.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_AND_CLOSE
        sensor_data = self._normal_daytime_sensor(sun_elevation=0.0)

        opening = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=20)
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.PRIVACY
        closing = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=80)

        assert opening == MovementDecision(20, MovementDirection.HOLD, None, False)
        assert closing == MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.DAYTIME_PRIVACY, False)

    @pytest.mark.parametrize(
        "automation_mode",
        [AutomationMode.HEAT_PROTECTION, AutomationMode.EVENING_CLOSURE, AutomationMode.LOCK],
    )
    def test_passive_daytime_control_requires_current_automation_owned_position(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config, automation_mode
    ):
        """Passive daytime control should resume only at a position owned by an eligible automation mode."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.PRIVACY
        mock_resolved_config.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_AND_CLOSE
        managed_state = AutomationManagedState(position=40, automation_mode=automation_mode)
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = managed_state
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 40

        eligible = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=40)
        ineligible = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=60)

        assert eligible == MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.DAYTIME_PRIVACY, False)
        assert ineligible == MovementDecision(60, MovementDirection.HOLD, None, False)

    def test_passive_daytime_control_recognizes_matching_target_without_ownership(
        self, cover_automation, mock_cover_pos_history_mgr, mock_logger, mock_resolved_config
    ):
        """A matching daytime target needs no ownership because it requires no movement."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = None
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = None

        decision = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=100)

        assert decision == MovementDecision(100, MovementDirection.HOLD, MovementControlReason.DAYTIME_LET_LIGHT_IN, False)
        mock_logger.info.assert_any_call("[cover.test] Current position: 100%, desired position: 100%, already at the daytime target")

    def test_passive_daytime_control_moves_from_retained_lock_ownership(
        self, basic_config, mock_ha_interface, mock_logger, mock_resolved_config
    ):
        """Passive daytime control should move a cover retained from force-close lock mode."""

        history_manager = CoverPositionHistoryManager()
        history_manager.set_automation_managed_state(
            "cover.test",
            AutomationManagedState(position=0, automation_mode=AutomationMode.LOCK),
        )
        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.LET_LIGHT_IN
        mock_resolved_config.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_ONLY
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )

        decision = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=0)

        assert decision == MovementDecision(100, MovementDirection.OPENING, MovementControlReason.DAYTIME_LET_LIGHT_IN, False)

    @pytest.mark.asyncio
    async def test_passive_daytime_control_uses_lock_ownership_after_restart_and_unlock(
        self, basic_config, mock_ha_interface, mock_logger, mock_resolved_config
    ):
        """Persisted force-close ownership should survive until passive daytime control resumes."""

        original_history_manager = CoverPositionHistoryManager()
        original_history_manager.set_automation_managed_state(
            "cover.test",
            AutomationManagedState(position=0, automation_mode=AutomationMode.LOCK),
        )
        history_manager = CoverPositionHistoryManager()
        restored = history_manager.restore_automation_managed_states(original_history_manager.export_automation_managed_states())
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )

        mock_resolved_config.lock_mode = LockMode.FORCE_CLOSE
        await cover_automation._process_lock_mode(CoverState(), current_pos=0, features=0)
        mock_resolved_config.lock_mode = LockMode.UNLOCKED
        await cover_automation._process_lock_mode(CoverState(), current_pos=0, features=0)
        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE

        decision = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=0)

        assert restored == {"cover.test"}
        assert history_manager.get_automation_managed_state("cover.test") == AutomationManagedState(
            position=0,
            automation_mode=AutomationMode.LOCK,
        )
        assert decision == MovementDecision(100, MovementDirection.OPENING, MovementControlReason.DAYTIME_LET_LIGHT_IN, False)

    def test_active_daytime_control_moves_unowned_cover(self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config):
        """Active daytime control should close an eligible cover without ownership."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.ACTIVE
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.PRIVACY
        mock_resolved_config.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_AND_CLOSE
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = None
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = None

        decision = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=100)

        assert decision == MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.DAYTIME_PRIVACY, False)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("current_position", "target_position", "control_reason"),
        [
            (20, 100, MovementControlReason.DAYTIME_LET_LIGHT_IN),
            (80, 0, MovementControlReason.DAYTIME_PRIVACY),
            (20, 75, MovementControlReason.DAYTIME_EXTERNAL_CONTROL),
        ],
    )
    @pytest.mark.parametrize(
        "automation_mode",
        [AutomationMode.HEAT_PROTECTION, AutomationMode.EVENING_CLOSURE, AutomationMode.LOCK],
    )
    async def test_successful_daytime_move_clears_existing_ownership(
        self,
        cover_automation,
        mock_cover_pos_history_mgr,
        mock_ha_interface,
        current_position,
        target_position,
        control_reason,
        automation_mode,
    ):
        """A successful daytime position move should clear existing ownership."""

        mock_ha_interface.set_cover_position.return_value = target_position
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=current_position,
            automation_mode=automation_mode,
        )
        direction = MovementDirection.OPENING if target_position > current_position else MovementDirection.CLOSING
        decision = MovementDecision(target_position, direction, control_reason, False)

        moved, actual_position, _message = await cover_automation._move_cover_if_needed(
            current_pos=current_position,
            features=CoverEntityFeature.SET_POSITION,
            decision=decision,
        )

        assert moved is True
        assert actual_position == target_position
        mock_cover_pos_history_mgr.clear_automation_managed_state.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.set_automation_managed_state.assert_not_called()

    @pytest.mark.parametrize(
        "automation_mode",
        [AutomationMode.HEAT_PROTECTION, AutomationMode.EVENING_CLOSURE, AutomationMode.LOCK],
    )
    async def test_failed_daytime_move_retains_existing_ownership(
        self, automation_mode, basic_config, mock_ha_interface, mock_logger, mock_resolved_config
    ):
        """A failed daytime command must not discard existing ownership."""

        history_manager = CoverPositionHistoryManager()
        managed_state = AutomationManagedState(position=80, automation_mode=automation_mode)
        history_manager.set_automation_managed_state("cover.test", managed_state)
        mock_ha_interface.set_cover_position.side_effect = RuntimeError("command failed")
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        decision = MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.DAYTIME_PRIVACY, False)

        moved, actual_position, _message = await cover_automation._move_cover_if_needed(
            current_pos=80,
            features=CoverEntityFeature.SET_POSITION,
            decision=decision,
        )

        assert moved is False
        assert actual_position is None
        assert history_manager.get_automation_managed_state("cover.test") == managed_state

    async def test_passive_daytime_move_does_not_authorize_later_daytime_move(
        self, basic_config, mock_ha_interface, mock_logger, mock_resolved_config
    ):
        """A daytime move must not establish ownership for a later passive daytime move."""

        history_manager = CoverPositionHistoryManager()
        history_manager.set_automation_managed_state(
            "cover.test",
            AutomationManagedState(position=80, automation_mode=AutomationMode.HEAT_PROTECTION),
        )
        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.PRIVACY
        mock_resolved_config.daytime_movement_directions = const.DaytimeMovementDirections.OPEN_AND_CLOSE
        mock_ha_interface.set_cover_position.return_value = 0
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )

        privacy_decision = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=80)
        moved, actual_position, _message = await cover_automation._move_cover_if_needed(
            current_pos=80,
            features=CoverEntityFeature.SET_POSITION,
            decision=privacy_decision,
        )

        assert moved is True
        assert actual_position == 0
        assert history_manager.get_automation_managed_state("cover.test") is None

        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.LET_LIGHT_IN
        later_decision = cover_automation._calculate_movement_decision(self._normal_daytime_sensor(), sun_hitting=False, current_pos=0)

        assert later_decision == MovementDecision(0, MovementDirection.HOLD, None, False)


class TestCalculateDesiredPositionLockout:
    """Test lockout protection logic in _calculate_movement_decision method."""

    def test_lockout_protection_heat_protection_active(self, cover_automation, mock_resolved_config, basic_config, mock_ha_interface):
        """Test lockout protection prevents closing for heat protection."""
        mock_resolved_config.covers_max_closure = 0
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON  # Window is open

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)

        # Lockout should prevent closing
        assert decision.lockout_protection_active is True
        assert decision.desired_position == 50  # Keeps current position
        assert decision.control_reason is None  # No movement reason

    def test_lockout_protection_heat_protection_inactive(self, cover_automation, mock_resolved_config, basic_config, mock_ha_interface):
        """Test heat protection closes when lockout not active."""
        mock_resolved_config.covers_max_closure = 0
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = "off"  # Window is closed

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)

        # No lockout - should close
        assert decision.lockout_protection_active is False
        assert decision.desired_position == 0  # Closes
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION

    def test_lockout_protection_sunset_closing_active(self, cover_automation, mock_resolved_config, basic_config, mock_ha_interface):
        """Test lockout protection prevents closing after sunset."""
        mock_resolved_config.covers_max_closure = 0
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON  # Window is open

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="clear",
            weather_sunny=False,
            evening_closure=True,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=75)

        # Lockout should prevent evening closure
        assert decision.lockout_protection_active is True
        assert decision.desired_position == 75  # Keeps current position
        assert decision.control_reason is None  # No movement reason

    def test_lockout_protection_sunset_closing_inactive(self, cover_automation, mock_resolved_config, basic_config, mock_ha_interface):
        """Test evening closure proceeds when lockout not active."""
        mock_resolved_config.covers_max_closure = 0
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = "off"  # Window is closed

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="clear",
            weather_sunny=False,
            evening_closure=True,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=75)

        # No lockout - should close for sunset
        assert decision.lockout_protection_active is False
        assert decision.desired_position == 0  # Closes
        assert decision.control_reason == MovementControlReason.EVENING_CLOSURE

    def test_lockout_protection_not_checked_for_opening(self, cover_automation, mock_resolved_config, basic_config, mock_ha_interface):
        """Test lockout protection is not checked when opening (let light in)."""
        mock_resolved_config.covers_min_closure = 100
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON  # Window is open

        sensor_data = make_sensor_data(
            sun_azimuth=90.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=20)

        # Lockout doesn't apply to opening
        assert decision.lockout_protection_active is False
        assert decision.desired_position == 100  # Opens
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN

    def test_lockout_protection_multiple_sensors_mixed_states(
        self, cover_automation, mock_resolved_config, basic_config, mock_ha_interface
    ):
        """Test lockout activates when any window sensor is open."""
        mock_resolved_config.covers_max_closure = 0
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1", "binary_sensor.window2", "binary_sensor.window3"]

        # Only one window is open
        def get_state(entity_id):
            return STATE_ON if entity_id == "binary_sensor.window2" else "off"

        mock_ha_interface.get_entity_state.side_effect = get_state

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=False,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=50)

        # Lockout should activate because one window is open
        assert decision.lockout_protection_active is True
        assert decision.desired_position == 50  # Keeps current position
        assert decision.control_reason is None


class TestIsOpeningBlockAfterEveningClosureActive:
    """Test _is_opening_block_after_evening_closure_active method."""

    def test_block_tracks_post_evening_closure_true(self, cover_automation, mock_resolved_config):
        """Test block when post_evening_closure is True."""

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=True,
        )

        result = cover_automation._is_opening_block_after_evening_closure_active(sensor_data)
        assert result is True

    def test_block_tracks_post_evening_closure_false(self, cover_automation, mock_resolved_config):
        """Test block when post_evening_closure is False."""

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        result = cover_automation._is_opening_block_after_evening_closure_active(sensor_data)
        assert result is False

    def test_calculate_movement_decision_block_prevents_opening(self, cover_automation, mock_resolved_config):
        """Test that opening block prevents opening but keeps current position."""

        mock_resolved_config.covers_min_closure = 100
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)

        # Conditions would normally open covers
        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=True,
        )

        # Test with current position at 30%
        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=30)
        assert decision.desired_position == 30  # Keeps current position
        assert decision.control_reason is None  # No movement reason
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_block_does_not_apply_to_other_covers(self, cover_automation, mock_resolved_config):
        """Test that morning opening only affects covers in the evening closure list."""

        mock_resolved_config.covers_min_closure = 100
        mock_resolved_config.evening_closure_cover_list = ("cover.other",)

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=True,
        )

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=30)
        assert decision.desired_position == 100
        assert decision.control_reason == MovementControlReason.DAYTIME_LET_LIGHT_IN
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_block_allows_closing(self, cover_automation, mock_resolved_config):
        """Test that opening block does NOT prevent closing operations."""

        mock_resolved_config.covers_max_closure = 0

        # Conditions for heat protection closing
        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=30.0,
            temp_hot=True,
            weather_condition="sunny",
            weather_sunny=True,
            evening_closure=False,
            post_evening_closure=True,
        )

        # Test that closing still happens despite opening block
        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=100)
        assert decision.desired_position == 0  # Closes fully
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION  # Closing still works
        assert decision.lockout_protection_active is False


class TestGetCoverClosureLimit:
    """Test _get_cover_closure_limit method."""

    def test_get_cover_closure_limit_max_global(self, cover_automation, mock_resolved_config):
        """Test getting max closure limit from global config."""
        mock_resolved_config.covers_max_closure = 25
        limit = cover_automation._get_cover_closure_limit(get_max=True)
        assert limit == 25

    def test_get_cover_closure_limit_min_global(self, cover_automation, mock_resolved_config):
        """Test getting min closure limit from global config."""
        mock_resolved_config.covers_min_closure = 75
        limit = cover_automation._get_cover_closure_limit(get_max=False)
        assert limit == 75

    def test_get_cover_closure_limit_max_per_cover(self, cover_automation, mock_resolved_config, basic_config):
        """Test getting max closure limit from per-cover override."""
        mock_resolved_config.covers_max_closure = 25
        basic_config["cover.test_cover_max_closure"] = 10
        limit = cover_automation._get_cover_closure_limit(get_max=True)
        assert limit == 10

    def test_get_cover_closure_limit_evening_max_global(self, cover_automation, mock_resolved_config):
        """Test getting the evening closure position from global config."""
        mock_resolved_config.evening_closure_max_closure = 15
        limit = cover_automation._get_cover_closure_limit(get_max=True, evening_closure=True)
        assert limit == 15

    def test_get_cover_closure_limit_evening_max_per_cover(self, cover_automation, mock_resolved_config, basic_config):
        """Test getting the evening closure position from a per-cover override."""
        mock_resolved_config.evening_closure_max_closure = 15
        basic_config[f"cover.test_{const.COVER_SFX_EVENING_CLOSURE_MAX_CLOSURE}"] = 5
        limit = cover_automation._get_cover_closure_limit(get_max=True, evening_closure=True)
        assert limit == 5

    def test_get_cover_closure_limit_evening_max_ignores_daytime_per_cover_max_without_override(
        self,
        cover_automation,
        mock_resolved_config,
        basic_config,
    ):
        """Test evening max uses the evening default when no dedicated evening override exists."""
        mock_resolved_config.evening_closure_max_closure = 15
        basic_config["cover.test_cover_max_closure"] = 10
        limit = cover_automation._get_cover_closure_limit(get_max=True, evening_closure=True)
        assert limit == 15

    def test_get_cover_closure_limit_min_per_cover(self, cover_automation, mock_resolved_config, basic_config):
        """Test getting min closure limit from per-cover override."""
        mock_resolved_config.covers_min_closure = 75
        basic_config["cover.test_cover_min_closure"] = 85
        limit = cover_automation._get_cover_closure_limit(get_max=False)
        assert limit == 85

    def test_get_cover_closure_limit_invalid_per_cover(self, cover_automation, mock_resolved_config, basic_config):
        """Test fallback to global when per-cover value is invalid."""
        mock_resolved_config.covers_max_closure = 25
        basic_config["cover.test_cover_max_closure"] = "invalid"
        limit = cover_automation._get_cover_closure_limit(get_max=True)
        assert limit == 25


class TestGetEffectiveTempHot:
    """Test _get_effective_temp_hot method."""

    def test_get_effective_temp_hot_uses_global_sensor_state(self, cover_automation, sensor_data, mock_logger):
        """Test that the global effective hot state is used when no per-cover override exists."""

        sensor_data.temp_hot = True

        result = cover_automation._get_effective_temp_hot(sensor_data)

        assert result is True
        mock_logger.debug.assert_not_called()

    def test_get_effective_temp_hot_propagates_unknown_state(self, cover_automation, sensor_data, mock_logger):
        """Test that unknown global hot state remains unknown without per-cover override."""

        sensor_data.temp_hot = None

        result = cover_automation._get_effective_temp_hot(sensor_data)

        assert result is None
        mock_logger.debug.assert_not_called()

    def test_get_effective_temp_hot_per_cover_true_overrides_global_false(self, cover_automation, basic_config, sensor_data, mock_logger):
        """Test that per-cover True overrides a global False hot state."""

        basic_config[f"cover.test_{const.COVER_SFX_WEATHER_HOT_EXTERNAL_CONTROL}"] = True
        sensor_data.temp_hot = False

        result = cover_automation._get_effective_temp_hot(sensor_data)

        assert result is True
        mock_logger.debug.assert_called_once_with("[cover.test] Per-cover weather hot external control active: hot")

    def test_get_effective_temp_hot_per_cover_false_overrides_global_true(self, cover_automation, basic_config, sensor_data, mock_logger):
        """Test that per-cover False overrides a global True hot state."""

        basic_config[f"cover.test_{const.COVER_SFX_WEATHER_HOT_EXTERNAL_CONTROL}"] = False
        sensor_data.temp_hot = True

        result = cover_automation._get_effective_temp_hot(sensor_data)

        assert result is False
        mock_logger.debug.assert_called_once_with("[cover.test] Per-cover weather hot external control active: not hot")

    def test_calculate_movement_decision_uses_per_cover_hot_override(self, cover_automation, basic_config, sensor_data):
        """Test that a per-cover hot override changes the heat-protection branch outcome."""

        basic_config[f"cover.test_{const.COVER_SFX_WEATHER_HOT_EXTERNAL_CONTROL}"] = True
        sensor_data.temp_hot = False
        sensor_data.weather_sunny = True

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=True, current_pos=100)

        assert decision.desired_position == 0
        assert decision.control_reason == MovementControlReason.HEAT_PROTECTION
        assert decision.lockout_protection_active is False

    def test_calculate_movement_decision_skips_reopening_without_valid_external_morning_time(
        self, cover_automation, sensor_data, mock_resolved_config
    ):
        """External morning opening without a valid time should suppress automatic reopening."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.morning_opening_mode = const.MorningOpeningMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        mock_resolved_config.automatic_reopening_mode = ReopeningMode.ACTIVE
        sensor_data.temp_hot = False
        sensor_data.weather_sunny = False
        sensor_data.has_valid_external_morning_opening_time = False

        decision = cover_automation._calculate_movement_decision(sensor_data, sun_hitting=False, current_pos=0)

        assert decision.desired_position == 0
        assert decision.control_reason is None
        assert decision.lockout_protection_active is False

    async def test_process_logs_cover_specific_missing_external_evening_time(
        self, cover_automation, sensor_data, mock_resolved_config, mock_state, mock_logger, mock_ha_interface
    ):
        """Missing external evening closure time should be logged with the cover entity."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_mode = const.EveningClosureMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.temp_hot = False
        sensor_data.weather_sunny = False
        sensor_data.has_valid_external_evening_closure_time = False

        await cover_automation.process(mock_state, sensor_data)

        mock_logger.debug.assert_any_call(
            "[cover.test] External evening closure mode active but no valid time is set, skipping evening closure"
        )
        mock_ha_interface.set_cover_position.assert_not_called()

    async def test_process_logs_cover_specific_missing_external_morning_time(
        self, cover_automation, sensor_data, mock_resolved_config, mock_state, mock_logger, mock_ha_interface
    ):
        """Missing external morning opening time should be logged with the cover entity."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.morning_opening_mode = const.MorningOpeningMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.temp_hot = False
        sensor_data.weather_sunny = False
        sensor_data.has_valid_external_morning_opening_time = False
        mock_state.attributes[ATTR_CURRENT_POSITION] = 0
        mock_state.state = STATE_CLOSED

        await cover_automation.process(mock_state, sensor_data)

        mock_logger.debug.assert_any_call(
            "[cover.test] External morning opening mode active but no valid time is set, skipping automatic reopening"
        )
        mock_ha_interface.set_cover_position.assert_not_called()


class TestApplyTilt:
    """Test tilt handling for weather-aware automation paths."""

    async def test_apply_tilt_skips_when_sunshine_state_unknown_and_sun_hitting(
        self,
        cover_automation,
        sensor_data,
        mock_resolved_config,
        mock_ha_interface,
    ):
        """AUTO tilt should hold when sunshine state is unknown and sun is hitting."""

        mock_resolved_config.tilt_mode_day = TiltMode.AUTO
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(
            pos_current=0,
            tilt_current=40,
            sun_hitting=True,
            sun_azimuth_diff=10.0,
        )
        sensor_data.weather_sunny = None

        await cover_automation._apply_tilt(
            cover_state,
            sensor_data,
            CoverEntityFeature.SET_TILT_POSITION,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert cover_state.tilt_target is None
        mock_ha_interface.set_cover_tilt_position.assert_not_called()

    async def test_apply_tilt_opens_when_sunshine_state_unknown_and_sun_not_hitting(
        self,
        cover_automation,
        sensor_data,
        mock_resolved_config,
        mock_ha_interface,
    ):
        """AUTO tilt should open fully when sunshine state is unknown but sun is not hitting."""

        mock_resolved_config.tilt_mode_day = TiltMode.AUTO
        mock_resolved_config.tilt_min_change_delta = 5
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(
            pos_current=0,
            tilt_current=0,
            sun_hitting=False,
            sun_azimuth_diff=90.0,
        )
        sensor_data.weather_sunny = None

        await cover_automation._apply_tilt(
            cover_state,
            sensor_data,
            CoverEntityFeature.SET_TILT_POSITION,
            MovementDecision(0, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
            cover_moved=False,
        )

        assert cover_state.tilt_target == 100
        mock_ha_interface.set_cover_tilt_position.assert_called_once_with(
            "cover.test",
            100,
            CoverEntityFeature.SET_TILT_POSITION,
        )

    async def test_apply_tilt_skips_small_change_without_cover_movement(
        self,
        cover_automation,
        sensor_data,
        mock_resolved_config,
        mock_ha_interface,
        mock_logger,
    ):
        """Tilt updates below the minimum delta should be skipped when the cover itself did not move."""

        mock_resolved_config.tilt_mode_day = TiltMode.CLOSED
        mock_resolved_config.tilt_min_change_delta = 5
        cover_automation._cover_supports_tilt = True
        cover_state = CoverState(pos_current=0, tilt_current=2, sun_hitting=True, sun_azimuth_diff=10.0)

        await cover_automation._apply_tilt(
            cover_state,
            sensor_data,
            CoverEntityFeature.SET_TILT_POSITION,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert cover_state.tilt_target == 0
        mock_ha_interface.set_cover_tilt_position.assert_not_called()
        mock_logger.debug.assert_any_call("[cover.test] Tilt change too small (2% → 0%), skipping")

    async def test_apply_tilt_logs_error_when_service_call_fails(
        self,
        cover_automation,
        sensor_data,
        mock_resolved_config,
        mock_ha_interface,
        mock_logger,
    ):
        """Tilt-service failures should be logged and should not raise out of the automation loop."""

        mock_resolved_config.tilt_mode_day = TiltMode.CLOSED
        mock_resolved_config.tilt_min_change_delta = 5
        cover_automation._cover_supports_tilt = True
        mock_ha_interface.set_cover_tilt_position.side_effect = RuntimeError("tilt boom")
        cover_state = CoverState(pos_current=0, tilt_current=100, sun_hitting=True, sun_azimuth_diff=10.0)

        await cover_automation._apply_tilt(
            cover_state,
            sensor_data,
            CoverEntityFeature.SET_TILT_POSITION,
            MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            cover_moved=False,
        )

        assert cover_state.tilt_target == 0
        mock_logger.error.assert_called_once_with("[cover.test] Failed to set tilt: tilt boom")


class TestIsLockoutActive:
    """Test _is_lockout_protection_active method."""

    def test_is_lockout_active_no_sensors_configured(self, cover_automation):
        """Test when no window sensors are configured."""
        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)
        assert result is False

    def test_is_lockout_active_all_windows_closed(self, cover_automation, basic_config, mock_ha_interface):
        """Test when all windows are closed."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1", "binary_sensor.window2"]
        mock_ha_interface.get_entity_state.return_value = "off"

        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)
        assert result is False

    def test_is_lockout_active_window_open_closing(self, cover_automation, basic_config, mock_ha_interface):
        """Test lockout when window is open and cover wants to close."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON

        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)
        assert result is True

    def test_is_lockout_active_window_open_opening(self, cover_automation, basic_config, mock_ha_interface):
        """Test no lockout when window is open but cover wants to open."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON

        result = cover_automation._is_lockout_protection_active(MovementDirection.OPENING)
        assert result is False

    def test_is_lockout_active_multiple_sensors_one_open(self, cover_automation, basic_config, mock_ha_interface):
        """Test lockout when one of multiple windows is open."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1", "binary_sensor.window2"]

        def get_state(entity_id):
            return STATE_ON if entity_id == "binary_sensor.window2" else "off"

        mock_ha_interface.get_entity_state.side_effect = get_state

        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)
        assert result is True

    def test_is_lockout_active_sunset_closing(self, cover_automation, basic_config, mock_ha_interface):
        """Test lockout applies to evening closure as well."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON

        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)
        assert result is True

    def test_is_lockout_active_keep_closed_after_evening_closure(self, cover_automation, basic_config, mock_ha_interface):
        """Test lockout also applies during the overnight keep-closed period."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON

        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)
        assert result is True

    def test_is_lockout_active_ignores_non_list_window_sensor_config(self, cover_automation, basic_config, mock_ha_interface):
        """Test malformed window sensor config does not trigger lockout or sensor lookups."""
        basic_config["cover.test_cover_window_sensors"] = "binary_sensor.window1"

        result = cover_automation._is_lockout_protection_active(MovementDirection.CLOSING)

        assert result is False
        mock_ha_interface.get_entity_state.assert_not_called()


class TestExternalTimeAvailability:
    """Test external-time availability helpers."""

    def test_has_missing_external_evening_closure_time_requires_target_cover(self, cover_automation, sensor_data, mock_resolved_config):
        """Missing external evening time should only matter for covers in the evening-closure list."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_mode = const.EveningClosureMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.other",)
        sensor_data.has_valid_external_evening_closure_time = False

        result = cover_automation._has_missing_external_evening_closure_time(sensor_data)

        assert result is False

    def test_has_missing_external_morning_opening_time_requires_external_mode(self, cover_automation, sensor_data, mock_resolved_config):
        """Missing morning time should not block reopening outside external morning mode."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.morning_opening_mode = const.MorningOpeningMode.FIXED_TIME
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.has_valid_external_morning_opening_time = False

        result = cover_automation._has_missing_external_morning_opening_time(sensor_data)

        assert result is False

    def test_has_missing_external_morning_opening_time_requires_evening_closure_enabled(
        self, cover_automation, sensor_data, mock_resolved_config
    ):
        """Missing morning time should not apply when evening closure is disabled."""

        mock_resolved_config.evening_closure_enabled = False
        mock_resolved_config.morning_opening_mode = const.MorningOpeningMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.has_valid_external_morning_opening_time = False

        result = cover_automation._has_missing_external_morning_opening_time(sensor_data)

        assert result is False

    def test_get_evening_closure_cause_returns_evening_closure(self, cover_automation, sensor_data, mock_resolved_config):
        """Evening-closure cause should resolve to the primary closing cause for configured covers."""

        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.evening_closure = True
        sensor_data.has_valid_external_evening_closure_time = True

        assert cover_automation._get_evening_closure_cause(sensor_data) == MovementControlReason.EVENING_CLOSURE

    def test_get_evening_closure_cause_returns_hold_after_evening_closure(self, cover_automation, sensor_data, mock_resolved_config):
        """Configured overnight keep-closed windows should map to the hold control reason."""

        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        mock_resolved_config.evening_closure_keep_closed = True
        sensor_data.post_evening_closure = True
        sensor_data.has_valid_external_evening_closure_time = True

        assert cover_automation._get_evening_closure_cause(sensor_data) == MovementControlReason.EVENING_CLOSURE_HOLD

    def test_get_evening_closure_cause_suppresses_missing_external_time(self, cover_automation, sensor_data, mock_resolved_config):
        """Missing external evening time should suppress the refactored cause just like the legacy reason path."""

        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_mode = const.EveningClosureMode.EXTERNAL
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.evening_closure = True
        sensor_data.has_valid_external_evening_closure_time = False

        assert cover_automation._get_evening_closure_cause(sensor_data) is None


class TestOwnershipHelpers:
    """Test small ownership and weather-input helpers directly."""

    def test_is_passive_reopening_eligible_uses_owned_position_within_delta(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Passive reopening should remain eligible while the cover stays near the owned position."""

        mock_resolved_config.covers_min_position_delta = 5
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 30

        assert cover_automation._is_passive_reopening_eligible(33) is True

    def test_is_passive_reopening_eligible_falls_back_to_latest_history_entry(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Without an owned position, passive reopening should compare against the latest recorded automation position."""

        mock_resolved_config.covers_min_position_delta = 5
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = None
        mock_cover_pos_history_mgr.get_latest_entry.return_value = PositionEntry(
            position=25,
            timestamp=datetime.now(timezone.utc),
            cover_moved=True,
        )

        assert cover_automation._is_passive_reopening_eligible(35) is False

    def test_is_current_position_automation_owned_requires_owned_position(self, cover_automation, mock_cover_pos_history_mgr) -> None:
        """A persisted automation reason alone should not imply current-position ownership."""

        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = None

        assert cover_automation._is_current_position_automation_owned(0) is False

    def test_get_effective_temp_hot_uses_per_cover_override(self, cover_automation, basic_config, sensor_data) -> None:
        """Per-cover external hot overrides should replace forecast hot-state input."""

        basic_config[f"cover.test_{const.COVER_SFX_WEATHER_HOT_EXTERNAL_CONTROL}"] = False
        sensor_data.temp_hot = True
        sensor_data.ignore_weather_external_controls = False

        assert cover_automation._get_effective_temp_hot(sensor_data) is False

    def test_get_effective_temp_hot_ignores_override_when_weather_controls_are_bypassed(
        self, cover_automation, basic_config, sensor_data
    ) -> None:
        """Explicit weather-control bypass should preserve the sensor hot-state input."""

        basic_config[f"cover.test_{const.COVER_SFX_WEATHER_HOT_EXTERNAL_CONTROL}"] = False
        sensor_data.temp_hot = True
        sensor_data.ignore_weather_external_controls = True

        assert cover_automation._get_effective_temp_hot(sensor_data) is True

    @pytest.mark.parametrize(
        ("effective_temp_hot", "weather_sunny", "sun_hitting", "expected"),
        [
            (True, True, False, False),
            (False, True, True, False),
            (True, False, True, False),
            (True, True, True, True),
            (None, True, True, None),
        ],
    )
    def test_get_heat_protection_state_matrix(
        self,
        effective_temp_hot: bool | None,
        weather_sunny: bool | None,
        sun_hitting: bool,
        expected: bool | None,
    ) -> None:
        """Heat-protection state should reflect known false, known true, and unknown weather combinations."""

        assert CoverAutomation._get_heat_protection_state(effective_temp_hot, weather_sunny, sun_hitting) is expected


class TestMaoveCoverIfNeeded:
    """Test _move_cover_if_needed method."""

    async def test_move_cover_if_needed_no_change(self, cover_automation):
        """Test when no movement is needed (same position)."""
        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=50,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(50, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
        )
        assert movement_needed is False
        assert actual_pos is None
        assert message == "No movement needed"

    async def test_move_cover_if_needed_minor_adjustment(self, cover_automation, mock_resolved_config):
        """Test when movement is below minimum delta."""
        mock_resolved_config.covers_min_position_delta = 5
        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=50,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(52, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
        )
        assert movement_needed is False
        assert actual_pos is None
        assert message == "Skipped minor adjustment"

    @pytest.mark.parametrize(
        "control_reason",
        [MovementControlReason.EVENING_CLOSURE, MovementControlReason.EVENING_CLOSURE_HOLD],
    )
    @pytest.mark.parametrize(
        ("current_position", "evening_position"),
        [
            (10, 10),  # Exactly at the evening closure position
            (10, 7),  # Within the minimum position delta
        ],
    )
    def test_claim_evening_closure_without_movement_claims_cover_already_at_position(
        self,
        cover_automation,
        mock_cover_pos_history_mgr,
        mock_resolved_config,
        current_position,
        evening_position,
        control_reason,
    ):
        """Evening closure takes ownership of a cover already at its evening closure position.

        This applies to the closing trigger and to the "keep closed" hold cycles, e.g., for a
        cover closed manually during the night. Without ownership, passive daytime control
        would not reopen the cover in the morning.
        """

        mock_resolved_config.covers_min_position_delta = 5
        decision = MovementDecision(evening_position, MovementDirection.CLOSING, control_reason, False)

        cover_automation._claim_evening_closure_without_movement(decision, current_position)

        mock_cover_pos_history_mgr.set_automation_managed_state.assert_called_once_with(
            "cover.test",
            AutomationManagedState(position=current_position, automation_mode=AutomationMode.EVENING_CLOSURE),
        )

    @pytest.mark.parametrize(
        ("current_position", "decision"),
        [
            # Heat protection doesn't claim without movement
            (0, MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False)),
            # Lockout protection holds the cover instead of closing it
            (50, MovementDecision(50, MovementDirection.HOLD, None, True)),
            # The cover is going to move; it's claimed when the movement is executed
            (50, MovementDecision(10, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE, False)),
            # A fully open cover was never closed (evening closure position of 100 %)
            (100, MovementDecision(100, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE, False)),
            # Same, with the evening closure position within the minimum position delta
            (100, MovementDecision(97, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE_HOLD, False)),
        ],
        ids=["heat_protection", "lockout", "movement_required", "fully_open", "fully_open_within_delta"],
    )
    def test_claim_evening_closure_without_movement_does_not_claim(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config, current_position, decision
    ):
        """Only evening closure claims a cover without movement, and never a fully open one."""

        mock_resolved_config.covers_min_position_delta = 5

        cover_automation._claim_evening_closure_without_movement(decision, current_position)

        mock_cover_pos_history_mgr.set_automation_managed_state.assert_not_called()

    async def test_evaluate_claims_evening_closure_before_plan_execution(
        self, basic_config, mock_ha_interface, mock_logger, mock_resolved_config, mock_state
    ):
        """Ownership is recorded during evaluation, not when the (possibly staggered) plan is executed.

        A queued plan can be canceled by the next evaluation before it runs, e.g., after the
        one-shot evening closure trigger. The cover must be owned by evening closure anyway.
        """

        mock_resolved_config.lock_mode = LockMode.UNLOCKED
        mock_resolved_config.evening_closure_enabled = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        mock_resolved_config.evening_closure_max_closure = 10
        mock_state.attributes[ATTR_CURRENT_POSITION] = 10
        history_manager = CoverPositionHistoryManager()
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )
        evening_sensor_data = make_sensor_data(
            sun_azimuth=270.0,
            sun_elevation=-5.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=True,
            post_evening_closure=False,
        )

        _cover_state, plan, ownership_debug_snapshot = await cover_automation.evaluate(mock_state, evening_sensor_data)

        # The plan is not executed, as if it were queued and canceled later
        assert plan is not None
        assert plan.decision.control_reason == MovementControlReason.EVENING_CLOSURE
        assert history_manager.get_automation_managed_state("cover.test") == AutomationManagedState(
            position=10, automation_mode=AutomationMode.EVENING_CLOSURE
        )
        assert ownership_debug_snapshot.automation_managed_mode == AutomationMode.EVENING_CLOSURE
        mock_ha_interface.set_cover_position.assert_not_called()

    async def test_cover_at_evening_closure_position_reopens_in_passive_mode(
        self, basic_config, mock_ha_interface, mock_logger, mock_resolved_config
    ):
        """A cover moved manually to its evening closure position is reopened in the morning after evening closure.

        Scenario: the user moves the cover to 10 % during the day; the evening closure position is 10 %.
        """

        mock_resolved_config.lock_mode = LockMode.UNLOCKED
        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.daytime_strategy = const.DaytimeStrategy.LET_LIGHT_IN
        history_manager = CoverPositionHistoryManager()
        cover_automation = CoverAutomation(
            entity_id="cover.test",
            resolved=mock_resolved_config,
            config=basic_config,
            cover_pos_history_mgr=history_manager,
            ha_interface=mock_ha_interface,
            logger=mock_logger,
        )

        # Evening: already at the evening closure position, so no movement
        cover_automation._claim_evening_closure_without_movement(
            MovementDecision(10, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE, False), 10
        )

        # Morning: normal daytime control reopens the cover
        morning_sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=20.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )
        decision = cover_automation._calculate_movement_decision(morning_sensor_data, sun_hitting=False, current_pos=10)

        assert decision.direction == MovementDirection.OPENING
        assert decision.desired_position == 100

    async def test_move_cover_if_needed_clears_reopen_state_when_already_open(self, cover_automation, mock_cover_pos_history_mgr):
        """Opening no-op should still clear automation-closed and delayed-reopen markers."""

        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=0, automation_mode=AutomationMode.HEAT_PROTECTION
        )
        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=100,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(100, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "No movement needed"
        mock_cover_pos_history_mgr.clear_automation_managed_state.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_called_once_with("cover.test")

    async def test_move_cover_if_needed_clears_reopen_state_for_daytime_target_without_movement(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Opening no-op to a non-100 daytime target should still clear owned-state bookkeeping."""

        mock_resolved_config.covers_min_closure = 80
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=0, automation_mode=AutomationMode.EVENING_CLOSURE
        )

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=80,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "No movement needed"
        mock_cover_pos_history_mgr.clear_automation_managed_state.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_called_once_with("cover.test")

    async def test_move_cover_if_needed_clears_reopen_state_for_minor_opening_adjustment(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Opening adjustments below the min delta should still clear reopen bookkeeping."""

        mock_resolved_config.covers_min_position_delta = 5
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=0, automation_mode=AutomationMode.EVENING_CLOSURE
        )

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=96,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(100, MovementDirection.OPENING, MovementControlReason.MORNING_OPENING, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "Skipped minor adjustment"
        mock_cover_pos_history_mgr.clear_automation_managed_state.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_called_once_with("cover.test")

    async def test_move_cover_if_needed_clears_reopen_state_for_minor_daytime_target_adjustment(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Minor reopening adjustments to a non-100 daytime target should also clear owned-state bookkeeping."""

        mock_resolved_config.covers_min_position_delta = 5
        mock_resolved_config.covers_min_closure = 80
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=0, automation_mode=AutomationMode.HEAT_PROTECTION
        )

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=78,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.DAYTIME_LET_LIGHT_IN, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "Skipped minor adjustment"
        mock_cover_pos_history_mgr.clear_automation_managed_state.assert_called_once_with("cover.test")
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_called_once_with("cover.test")

    async def test_move_cover_if_needed_retains_heat_ownership_for_minor_heat_protection_opening(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Heat-protection repositioning should not clear heat-protection ownership."""

        mock_resolved_config.covers_min_position_delta = 5
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=70, automation_mode=AutomationMode.HEAT_PROTECTION
        )

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=78,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.HEAT_PROTECTION, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "Skipped minor adjustment"
        mock_cover_pos_history_mgr.clear_automation_managed_state.assert_not_called()
        mock_cover_pos_history_mgr.clear_delayed_reopen_action.assert_not_called()

    async def test_move_cover_if_needed_closing_heat_protection(self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr):
        """Test moving cover for heat protection."""
        mock_ha_interface.set_cover_position.return_value = 20

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=100,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(20, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
            current_tilt=30,
        )

        assert movement_needed is True
        assert actual_pos == 20
        assert message == "Moved cover"
        mock_ha_interface.set_cover_position.assert_called_once_with("cover.test", 20, CoverEntityFeature.SET_POSITION)
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            20,
            cover_moved=True,
            tilt_position=30,
        )
        mock_ha_interface.add_logbook_entry.assert_called_once()

    async def test_move_cover_if_needed_opening_let_light_in(self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr):
        """Test moving cover to let light in."""
        mock_ha_interface.set_cover_position.return_value = 80

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
        )

        assert movement_needed is True
        assert actual_pos == 80
        assert message == "Moved cover"
        mock_ha_interface.add_logbook_entry.assert_called_once()

    async def test_move_cover_if_needed_opening_fully_open_omits_tilt_baseline(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr
    ):
        """A fully raised cover should not retain its pre-move tilt as an automation baseline."""

        mock_ha_interface.set_cover_position.return_value = 100

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=0,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(100, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
            current_tilt=94,
        )

        assert movement_needed is True
        assert actual_pos == 100
        assert message == "Moved cover"
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            100,
            cover_moved=True,
            tilt_position=None,
        )
        recent_call = mock_cover_pos_history_mgr.set_recent_automation_action.call_args
        assert recent_call is not None
        assert recent_call.kwargs["expected_tilt_position"] is None

    async def test_move_cover_if_needed_opening_fully_open_does_not_trigger_manual_override(self, cover_automation, mock_ha_interface):
        """A cover-reported tilt change after full opening must not block automation."""

        cover_automation._cover_pos_history_mgr = CoverPositionHistoryManager()
        mock_ha_interface.set_cover_position.return_value = 100

        await cover_automation._move_cover_if_needed(
            current_pos=0,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(100, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
            current_tilt=94,
        )

        assert cover_automation._get_manual_override_remaining(100, 100) is None

    async def test_move_cover_if_needed_opening_after_heat_protection(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr
    ):
        """Test moving cover when reopening after heat protection ends."""

        mock_ha_interface.set_cover_position.return_value = 80
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=20,
            automation_mode=AutomationMode.HEAT_PROTECTION,
        )

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
        )

        assert movement_needed is True
        assert actual_pos == 80
        assert message == "Moved cover"
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_END_HEAT_PROTECTION

    async def test_move_cover_if_needed_opening_after_evening_closure(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr
    ):
        """Test moving cover when reopening after evening closure ends."""

        mock_ha_interface.set_cover_position.return_value = 80

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.MORNING_OPENING, False),
        )

        assert movement_needed is True
        assert actual_pos == 80
        assert message == "Moved cover"
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_END_EVENING_CLOSURE

    async def test_move_cover_if_needed_opening_after_manual_override(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr
    ):
        """Test moving cover when reopening after manual override expires."""

        mock_ha_interface.set_cover_position.return_value = 80

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
            manual_override_just_expired=True,
        )

        assert movement_needed is True
        assert actual_pos == 80
        assert message == "Moved cover"
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_END_MANUAL_OVERRIDE

    async def test_move_cover_if_needed_skips_cover_movement_for_tilt_reopen_preparation(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr
    ):
        """Tilt-only reopen preparation should skip logbook handling after moving the cover."""

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(
                desired_position=80,
                direction=MovementDirection.HOLD,
                control_reason=MovementControlReason.TILT_TO_COVER_OPEN_DELAY,
                lockout_protection_active=False,
            ),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "Skipped cover movement during delayed reopen preparation"
        mock_ha_interface.set_cover_position.assert_not_called()
        mock_cover_pos_history_mgr.add.assert_not_called()
        mock_ha_interface.add_logbook_entry.assert_not_called()

    async def test_move_cover_if_needed_logs_heat_protection_reason_for_opening_decision(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr
    ):
        """Explicit opening decisions with heat-protection control reason should log the heat-protection reason."""

        mock_ha_interface.set_cover_position.return_value = 70
        mock_cover_pos_history_mgr.get_automation_managed_state.return_value = AutomationManagedState(
            position=20,
            automation_mode=AutomationMode.HEAT_PROTECTION,
        )

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(
                desired_position=70,
                direction=MovementDirection.OPENING,
                control_reason=MovementControlReason.HEAT_PROTECTION,
                lockout_protection_active=False,
            ),
        )

        assert movement_needed is True
        assert actual_pos == 70
        assert message == "Moved cover"
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["verb_key"] == const.TRANSL_LOGBOOK_VERB_OPENING
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION

    async def test_move_cover_if_needed_logs_morning_opening_reason_for_explicit_decision(self, cover_automation, mock_ha_interface):
        """Morning-opening decisions should log the end-of-evening-closure reason."""

        mock_ha_interface.set_cover_position.return_value = 90

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=0,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(
                desired_position=90,
                direction=MovementDirection.OPENING,
                control_reason=MovementControlReason.MORNING_OPENING,
                lockout_protection_active=False,
            ),
        )

        assert movement_needed is True
        assert actual_pos == 90
        assert message == "Moved cover"
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_END_EVENING_CLOSURE

    async def test_move_cover_if_needed_logs_and_recovers_from_service_error(
        self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr, mock_logger
    ):
        """Cover-position service failures should be logged and reported without mutating history."""

        mock_ha_interface.set_cover_position.side_effect = RuntimeError("move boom")

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=20,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(80, MovementDirection.OPENING, MovementControlReason.LET_LIGHT_IN, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert message == "Error: move boom"
        mock_cover_pos_history_mgr.add.assert_not_called()
        mock_cover_pos_history_mgr.mark_closed_by_automation.assert_not_called()
        mock_logger.error.assert_called_once_with("[cover.test] Failed to control cover: move boom")

    async def test_process_marks_manual_override_blocked_when_skipping(
        self, cover_automation, mock_cover_pos_history_mgr, mock_state, sensor_data
    ):
        """Manual override skips should mark the cover as blocked by manual override."""

        entry = PositionEntry(position=0, timestamp=datetime.now(timezone.utc) - timedelta(seconds=30), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_state.attributes[ATTR_CURRENT_POSITION] = 50

        await cover_automation.process(mock_state, sensor_data)

        mock_cover_pos_history_mgr.mark_manual_override_blocked.assert_called_once_with("cover.test")

    async def test_process_clears_manual_override_block_and_reopens_with_reason(
        self, cover_automation, mock_cover_pos_history_mgr, mock_state, sensor_data, mock_ha_interface
    ):
        """The first cycle after manual override expiry should use the dedicated reopening reason."""

        entry = PositionEntry(position=0, timestamp=datetime.now(timezone.utc) - timedelta(seconds=3700), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.was_manual_override_blocking.return_value = True
        mock_state.attributes[ATTR_CURRENT_POSITION] = 0
        mock_ha_interface.set_cover_position.return_value = 100

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        await cover_automation.process(mock_state, sensor_data)

        mock_cover_pos_history_mgr.clear_manual_override_blocked.assert_called_once_with("cover.test")
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_END_MANUAL_OVERRIDE

    async def test_process_passive_reopens_after_manual_override_expiry_when_cover_returned_to_owned_state(
        self, cover_automation, mock_cover_pos_history_mgr, mock_state, sensor_data, mock_resolved_config, mock_ha_interface
    ):
        """Passive mode should reopen again after manual override expiry once the user returned the cover to the automation-owned position."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        entry = PositionEntry(position=0, timestamp=datetime.now(timezone.utc) - timedelta(seconds=3700), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry
        mock_cover_pos_history_mgr.was_manual_override_blocking.return_value = True
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_HEAT_PROTECTION
        mock_state.attributes[ATTR_CURRENT_POSITION] = 0
        mock_ha_interface.set_cover_position.return_value = 100

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.pos_target_desired == 100
        assert result.pos_target_final == 100
        mock_cover_pos_history_mgr.clear_manual_override_blocked.assert_called_once_with("cover.test")
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_END_HEAT_PROTECTION

    async def test_move_cover_if_needed_closing_after_sunset(self, cover_automation, mock_ha_interface, mock_cover_pos_history_mgr):
        """Test moving cover after sunset."""
        mock_ha_interface.set_cover_position.return_value = 0

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=100,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(0, MovementDirection.CLOSING, MovementControlReason.EVENING_CLOSURE, False),
        )

        assert movement_needed is True
        assert actual_pos == 0
        assert message == "Moved cover"
        mock_ha_interface.set_cover_position.assert_called_once_with("cover.test", 0, CoverEntityFeature.SET_POSITION)
        mock_cover_pos_history_mgr.add.assert_called_once_with(
            "cover.test",
            0,
            cover_moved=True,
            tilt_position=None,
        )
        # Verify logbook entry was called with correct parameters
        mock_ha_interface.add_logbook_entry.assert_called_once()
        call_kwargs = mock_ha_interface.add_logbook_entry.call_args[1]
        assert call_kwargs["verb_key"] == const.TRANSL_LOGBOOK_VERB_CLOSING
        assert call_kwargs["reason_key"] == const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        assert call_kwargs["entity_id"] == "cover.test"
        assert call_kwargs["target_pos"] == 0

    async def test_move_cover_if_needed_error_handling(self, cover_automation, mock_ha_interface):
        """Test error handling during cover movement."""
        mock_ha_interface.set_cover_position.side_effect = Exception("Service call failed")

        movement_needed, actual_pos, message = await cover_automation._move_cover_if_needed(
            current_pos=100,
            features=CoverEntityFeature.SET_POSITION,
            decision=MovementDecision(20, MovementDirection.CLOSING, MovementControlReason.HEAT_PROTECTION, False),
        )

        assert movement_needed is False
        assert actual_pos is None
        assert "Error" in message


class TestProcessMethod:
    """Test the main process method."""

    async def test_process_missing_azimuth(self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr):
        """Test process when cover azimuth is missing."""
        cover_automation.config = {}  # No azimuth configured
        result = await cover_automation.process(mock_state, sensor_data)
        # Result should be CoverState with no fields set when azimuth is missing
        assert result.cover_azimuth is None

    async def test_process_invalid_state(self, cover_automation, sensor_data, mock_cover_pos_history_mgr):
        """Test process when cover state is invalid."""
        result = await cover_automation.process(None, sensor_data)
        assert result.cover_azimuth is not None
        assert result.state is None  # State validation failed

    async def test_process_cover_moving(self, cover_automation, sensor_data, mock_cover_pos_history_mgr):
        """Test process when cover is moving."""
        state = MagicMock()
        state.state = STATE_OPENING
        result = await cover_automation.process(state, sensor_data)
        assert result.state == STATE_OPENING

    async def test_process_manual_override_active(
        self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Test process when manual override is active."""
        mock_resolved_config.manual_override_duration = 3600
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        result = await cover_automation.process(mock_state, sensor_data)
        assert result.pos_current is not None
        # Should not have POS_TARGET_FINAL since manual override prevents movement
        assert result.pos_target_final is None

    async def test_process_manual_override_ignored_for_evening_closure(
        self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr, mock_resolved_config, mock_ha_interface
    ):
        """Test evening closure can bypass manual override when configured."""
        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.evening_closure_ignore_manual_override_duration = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.evening_closure = True
        mock_ha_interface.set_cover_position.return_value = 0
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.pos_target_desired == 0

    async def test_process_manual_override_not_ignored_for_non_evening_cover(
        self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Test evening-closure bypass does not apply outside the configured list."""
        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.evening_closure_ignore_manual_override_duration = True
        mock_resolved_config.evening_closure_cover_list = ("cover.other",)
        sensor_data.evening_closure = True
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.pos_current is not None
        assert result.pos_target_final is None

    async def test_process_recloses_cover_during_post_evening_closure_when_enabled(
        self, cover_automation, mock_state, sensor_data, mock_resolved_config, mock_ha_interface
    ):
        """Test keep-closed re-closes an evening cover during the overnight block."""
        mock_resolved_config.evening_closure_keep_closed = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.post_evening_closure = True
        sensor_data.evening_closure = False
        sensor_data.temp_hot = False
        sensor_data.weather_sunny = False
        mock_ha_interface.set_cover_position.return_value = 0
        mock_state.attributes[ATTR_CURRENT_POSITION] = 100

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.pos_target_desired == 0
        assert result.pos_target_final == 0

    async def test_process_respects_manual_override_during_post_evening_closure_keep_closed(
        self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Test keep-closed waits for manual override expiry before re-closing."""
        mock_resolved_config.manual_override_duration = 3600
        mock_resolved_config.evening_closure_keep_closed = True
        mock_resolved_config.evening_closure_cover_list = ("cover.test",)
        sensor_data.post_evening_closure = True
        sensor_data.evening_closure = False
        entry = PositionEntry(position=50, timestamp=datetime.now(timezone.utc) - timedelta(seconds=100), cover_moved=True)
        mock_cover_pos_history_mgr.get_latest_entry.return_value = entry

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.pos_current is not None
        assert result.pos_target_final is None

    async def test_process_successful_automation(
        self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr, mock_ha_interface
    ):
        """Test successful automation process."""
        mock_ha_interface.set_cover_position.return_value = 0
        mock_state.attributes[ATTR_CURRENT_POSITION] = 100

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.cover_azimuth is not None
        assert result.state is not None
        assert result.supported_features is not None
        assert result.pos_current is not None
        assert result.sun_hitting is not None
        assert result.sun_azimuth_diff is not None
        assert result.pos_target_desired is not None
        assert result.lockout_protection is not None

    async def test_process_lockout_protection_active(
        self, cover_automation, mock_state, sensor_data, mock_cover_pos_history_mgr, mock_ha_interface, basic_config
    ):
        """Test process when lockout protection is active."""
        basic_config["cover.test_cover_window_sensors"] = ["binary_sensor.window1"]
        mock_ha_interface.get_entity_state.return_value = STATE_ON
        mock_state.attributes[ATTR_CURRENT_POSITION] = 100

        result = await cover_automation.process(mock_state, sensor_data)

        assert result.lockout_protection is True
        # Should not have POS_TARGET_FINAL since lockout prevents movement
        assert result.pos_target_final is None


class TestLogCoverMsg:
    """Test _log_cover_msg method."""

    @pytest.mark.asyncio
    async def test_execute_plan_appends_ownership_debug_summary(
        self, cover_automation, mock_logger, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Per-cover debug logging should omit ownership details when the result is fully open."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 20
        cover_automation._move_cover_if_needed = AsyncMock(return_value=(True, 100, "Moved cover"))
        cover_automation._apply_tilt = AsyncMock()

        plan = CoverExecutionPlan(
            cover_state=CoverState(pos_current=21, pos_target_desired=21),
            sensor_data=make_sensor_data(
                sun_azimuth=180.0,
                sun_elevation=45.0,
                temp_max=20.0,
                temp_hot=False,
                weather_condition="cloudy",
                weather_sunny=False,
                evening_closure=False,
                post_evening_closure=False,
            ),
            features=CoverEntityFeature.SET_POSITION,
            current_pos=21,
            decision=MovementDecision(100, MovementDirection.OPENING, MovementControlReason.MORNING_OPENING, False),
            planned_tilt_target=None,
            ownership_debug_snapshot=cover_automation._capture_ownership_debug_snapshot(21),
        )

        await cover_automation.execute_plan(plan)

        mock_logger.debug.assert_called_once()
        debug_message = mock_logger.debug.call_args[0][0]
        assert "Ownership:" not in debug_message

    @pytest.mark.asyncio
    async def test_process_omits_ownership_debug_summary_when_no_plan_and_fully_open(
        self, cover_automation, mock_logger, mock_cover_pos_history_mgr, mock_resolved_config, mock_state, basic_config
    ):
        """The per-cover debug log should include effective positions but omit ownership when fully open."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_resolved_config.covers_min_closure = 90
        mock_resolved_config.covers_max_closure = 20
        mock_resolved_config.evening_closure_max_closure = 10
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 20
        mock_state.attributes[ATTR_CURRENT_POSITION] = 100
        basic_config[f"cover.test_{const.COVER_SFX_MIN_CLOSURE}"] = 95
        basic_config[f"cover.test_{const.COVER_SFX_MAX_CLOSURE}"] = 25
        basic_config[f"cover.test_{const.COVER_SFX_EVENING_CLOSURE_MAX_CLOSURE}"] = 15

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        await cover_automation.process(mock_state, sensor_data)

        mock_logger.debug.assert_called_once()
        debug_message = mock_logger.debug.call_args[0][0]
        assert "Cover result: no movement" in debug_message
        assert "'min_closure': 95" in debug_message
        assert "'max_closure': 25" in debug_message
        assert "'evening_closure_max_closure': 15" in debug_message
        assert "'daytime_strategy': <DaytimeStrategy.LET_LIGHT_IN: 'let_light_in'>" in debug_message
        assert "Ownership:" not in debug_message

    def test_capture_ownership_debug_snapshot_returns_structured_snapshot(
        self, cover_automation, mock_cover_pos_history_mgr, mock_resolved_config
    ):
        """Ownership debug capture should return structured data before formatting."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 20

        snapshot = cover_automation._capture_ownership_debug_snapshot(21)

        assert snapshot == OwnershipDebugSnapshot(
            closed_by_automation_reason=const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET,
            automation_owned_position=20,
            owned_delta=1,
            passive_reopening_eligible=True,
            passive_reopening_eligibility_source="owned_position",
        )

    @pytest.mark.asyncio
    async def test_process_logs_ownership_debug_summary_when_no_plan(
        self, cover_automation, mock_logger, mock_cover_pos_history_mgr, mock_resolved_config, mock_state
    ):
        """The per-cover debug log should include ownership details even when no plan is executed."""

        mock_resolved_config.automatic_reopening_mode = ReopeningMode.PASSIVE
        mock_cover_pos_history_mgr.get_closed_by_automation_reason.return_value = const.TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        mock_cover_pos_history_mgr.get_automation_owned_position.return_value = 20
        mock_state.attributes[ATTR_CURRENT_POSITION] = 30

        sensor_data = make_sensor_data(
            sun_azimuth=180.0,
            sun_elevation=45.0,
            temp_max=20.0,
            temp_hot=False,
            weather_condition="cloudy",
            weather_sunny=False,
            evening_closure=False,
            post_evening_closure=False,
        )

        await cover_automation.process(mock_state, sensor_data)

        mock_logger.debug.assert_called_once()
        debug_message = mock_logger.debug.call_args[0][0]
        assert "Cover result: no movement" in debug_message
        assert "Ownership:" in debug_message
        assert "closed_by_automation_reason='reason_close_after_sunset'" in debug_message
        assert "automation_owned_position=20" in debug_message
        assert "owned_delta=10" in debug_message
        assert "passive_reopening_eligible=False" in debug_message
        assert "passive_reopening_eligibility_source='owned_position'" in debug_message

    def test_log_cover_msg_debug(self, cover_automation, mock_logger):
        """Test logging debug message."""

        cover_automation._log_cover_msg("Test message", const.LogSeverity.DEBUG)
        mock_logger.debug.assert_called_once()
        assert "cover.test" in mock_logger.debug.call_args[0][0]
        assert "Test message" in mock_logger.debug.call_args[0][0]

    def test_log_cover_msg_info(self, cover_automation, mock_logger):
        """Test logging info message."""

        cover_automation._log_cover_msg("Test message", const.LogSeverity.INFO)
        mock_logger.info.assert_called_once()

    def test_log_cover_msg_warning(self, cover_automation, mock_logger):
        """Test logging warning message."""

        cover_automation._log_cover_msg("Test message", const.LogSeverity.WARNING)
        mock_logger.warning.assert_called_once()

    def test_log_cover_msg_error(self, cover_automation, mock_logger):
        """Test logging error message."""

        cover_automation._log_cover_msg("Test message", const.LogSeverity.ERROR)
        mock_logger.error.assert_called_once()
