"""Test position history tracking functionality in the coordinator."""

from datetime import datetime, timezone
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.smart_cover_automation.const import (
    COVER_POSITION_HISTORY_SIZE,
    TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET,
    TRANSL_LOGBOOK_REASON_HEAT_PROTECTION,
    TRANSL_LOGBOOK_REASON_KEEP_CLOSED_AFTER_EVENING_CLOSURE,
)
from custom_components.smart_cover_automation.coordinator import DataUpdateCoordinator
from custom_components.smart_cover_automation.cover_position_history import (
    CoverPositionHistory,
    CoverPositionHistoryManager,
    PositionEntry,
    RecentAutomationAction,
)
from custom_components.smart_cover_automation.movement import AutomationManagedState, AutomationMode


class TestPositionHistory:
    """Test position history tracking functionality."""

    @pytest.mark.asyncio
    async def test_position_history_initialization(self, coordinator: DataUpdateCoordinator):
        """Test that position history starts empty."""
        # Initially empty position history - check via the getter method
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.non_existent")]
        assert history == []

        # Test getting history for non-existent cover
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.non_existent")]
        assert history == []

    @pytest.mark.asyncio
    async def test_position_history_single_update(self, coordinator: DataUpdateCoordinator):
        """Test position history with a single position update."""
        # Update position once
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 50, cover_moved=True)

        # Check history - first update should be current, no previous
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [50]

        # Verify internal storage uses deque - check that it was initialized
        assert hasattr(coordinator._automation_engine._cover_pos_history_mgr, "_cover_position_history")
        assert "cover.test" in coordinator._automation_engine._cover_pos_history_mgr._cover_position_history
        assert list(coordinator._automation_engine._cover_pos_history_mgr._cover_position_history["cover.test"]) == [50]

    @pytest.mark.asyncio
    async def test_position_history_single_update_preserves_tilt_snapshot(self, coordinator: DataUpdateCoordinator):
        """Tilt snapshots should be stored alongside the position history entry."""

        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 50, cover_moved=True, tilt_position=30)

        latest = coordinator._automation_engine._cover_pos_history_mgr.get_latest_entry("cover.test")

        assert latest is not None
        assert latest.position == 50
        assert latest.tilt_position == 30

    @pytest.mark.asyncio
    async def test_position_history_two_updates(self, coordinator: DataUpdateCoordinator):
        """Test position history with two position updates."""
        # Update position twice
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 30, cover_moved=True)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 70, cover_moved=True)

        # Check history - should have current and previous
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [70, 30]

        # Verify internal storage maintains newest first order - ensure it was initialized
        assert hasattr(coordinator._automation_engine._cover_pos_history_mgr, "_cover_position_history")
        assert list(coordinator._automation_engine._cover_pos_history_mgr._cover_position_history["cover.test"]) == [70, 30]

    @pytest.mark.asyncio
    async def test_position_history_multiple_updates(self, coordinator: DataUpdateCoordinator):
        """Test position history with multiple updates (uses COVER_POSITION_HISTORY_SIZE limit)."""
        # Update position multiple times - add more than the limit to test maxlen behavior
        positions = [10, 40, 80, 100, 60]
        for pos in positions:
            coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", pos, cover_moved=True)

        # Check history - should keep last COVER_POSITION_HISTORY_SIZE positions in newest-first order
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        # Take last 3 positions: [80, 100, 60] and put in newest-first order: [60, 100, 80]
        expected_positions = [60, 100, 80]  # newest first order

        assert history == expected_positions

        # Verify internal storage - ensure it was initialized
        assert hasattr(coordinator._automation_engine._cover_pos_history_mgr, "_cover_position_history")
        assert list(coordinator._automation_engine._cover_pos_history_mgr._cover_position_history["cover.test"]) == expected_positions

        # Add one more to test maxlen behavior
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 20, cover_moved=True)
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]

        # Now we should have: [20, 60, 100] (newest first, 80 dropped)
        assert history == [20, 60, 100]

    @pytest.mark.asyncio
    async def test_position_history_multiple_covers(self, coordinator: DataUpdateCoordinator):
        """Test position history with multiple covers."""
        # Update positions for different covers
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test1", 25, cover_moved=True)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test2", 75, cover_moved=True)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test1", 50, cover_moved=True)

        # Check history for first cover
        history1 = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test1")]
        assert history1 == [50, 25]

        # Check history for second cover
        history2 = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test2")]
        assert history2 == [75]

        # Verify internal storage for each cover is independent
        assert list(coordinator._automation_engine._cover_pos_history_mgr._cover_position_history["cover.test1"]) == [50, 25]
        assert list(coordinator._automation_engine._cover_pos_history_mgr._cover_position_history["cover.test2"]) == [75]

    @pytest.mark.asyncio
    async def test_position_history_same_position_updates(self, coordinator: DataUpdateCoordinator):
        """Test position history when same position is set multiple times."""
        # Update with same position multiple times
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 60, cover_moved=False)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 60, cover_moved=False)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 60, cover_moved=False)

        # Should still track each update even if position is same
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [60, 60, 60]

        # Verify internal storage
        assert list(coordinator._automation_engine._cover_pos_history_mgr._cover_position_history["cover.test"]) == [60, 60, 60]

    @pytest.mark.asyncio
    async def test_position_history_edge_case_positions(self, coordinator: DataUpdateCoordinator):
        """Test position history with edge case position values."""
        # Update with edge case positions
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 0, cover_moved=True)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 100, cover_moved=True)

        # Check history
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [100, 0]

    @pytest.mark.asyncio
    async def test_position_history_integration_with_set_cover_position(self, coordinator: DataUpdateCoordinator):
        """Test that position history is updated when _set_cover_position is called and position is manually updated."""
        # Mock the hass and cover entity
        coordinator.hass.states.get = MagicMock()
        coordinator.hass.services.async_call = AsyncMock()

        # Mock cover state with position support
        mock_cover_state = MagicMock()
        mock_cover_state.attributes = {"supported_features": 4}  # SUPPORT_SET_POSITION
        coordinator.hass.states.get.return_value = mock_cover_state

        # Set cover position and manually update history (simulating what _async_update_data does)
        actual_pos = await coordinator._ha_interface.set_cover_position("cover.test", 35, 4)
        if actual_pos is not None:
            coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", actual_pos, cover_moved=True)

        # Verify position history was updated
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [35]

        # Set another position and update history
        actual_pos = await coordinator._ha_interface.set_cover_position("cover.test", 85, 4)
        if actual_pos is not None:
            coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", actual_pos, cover_moved=True)

        # Verify history tracks both positions
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [85, 35]

    @pytest.mark.asyncio
    async def test_position_history_with_simulation_mode(self, mock_hass):
        """Test that position history works correctly in simulation mode."""
        from typing import cast

        from custom_components.smart_cover_automation.data import IntegrationConfigEntry
        from tests.conftest import MockConfigEntry, create_temperature_config

        # Create coordinator with simulation mode
        config = create_temperature_config()
        config["simulation_mode"] = True
        config_entry = MockConfigEntry(config)
        coordinator = DataUpdateCoordinator(mock_hass, cast(IntegrationConfigEntry, config_entry))

        # Mock cover state
        mock_hass.states.get = MagicMock()
        mock_cover_state = MagicMock()
        mock_cover_state.attributes = {"supported_features": 4}  # SUPPORT_SET_POSITION
        mock_hass.states.get.return_value = mock_cover_state

        # Set cover position in simulation mode and manually update history
        actual_pos = await coordinator._ha_interface.set_cover_position("cover.test", 65, 4)
        if actual_pos is not None:
            coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", actual_pos, cover_moved=True)

        # Verify position history is still updated even in simulation mode
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        assert history == [65]

    @pytest.mark.asyncio
    async def test_position_history_five_position_limit(self, coordinator: DataUpdateCoordinator):
        """Test that position history correctly maintains exactly COVER_POSITION_HISTORY_SIZE positions."""
        # Add exactly COVER_POSITION_HISTORY_SIZE positions
        positions = list(range(10, 10 + COVER_POSITION_HISTORY_SIZE * 10, 10))  # [10, 20, 30, ...] up to the limit
        for pos in positions:
            coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", pos, cover_moved=True)

        # Verify all positions are stored in newest-first order
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]
        expected_all = list(reversed(positions))  # Newest first
        assert history == expected_all

        # Add one more position - should drop the oldest
        new_position = positions[-1] + 10
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", new_position, cover_moved=True)
        history = [entry.position for entry in coordinator._automation_engine._cover_pos_history_mgr.get_entries("cover.test")]

        expected_all_after = [new_position] + list(reversed(positions[1:]))  # Drop oldest, add newest
        assert history == expected_all_after

    @pytest.mark.asyncio
    async def test_get_newest_position_empty_history(self, coordinator: DataUpdateCoordinator):
        """Test getting newest position when no history exists."""
        # Should return None for cover that has no history
        newest_entry = coordinator._automation_engine._cover_pos_history_mgr.get_latest_entry("cover.nonexistent")
        newest = newest_entry.position if newest_entry else None
        assert newest is None

    @pytest.mark.asyncio
    async def test_get_newest_position_single_entry(self, coordinator: DataUpdateCoordinator):
        """Test getting newest position with single history entry."""
        # Add one position
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 75, cover_moved=True)

        # Should return that position
        newest_entry = coordinator._automation_engine._cover_pos_history_mgr.get_latest_entry("cover.test")
        newest = newest_entry.position if newest_entry else None
        assert newest == 75

    @pytest.mark.asyncio
    async def test_get_newest_position_multiple_entries(self, coordinator: DataUpdateCoordinator):
        """Test getting newest position with multiple history entries."""
        # Add multiple positions
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 25, cover_moved=True)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 50, cover_moved=True)
        coordinator._automation_engine._cover_pos_history_mgr.add("cover.test", 90, cover_moved=True)

        # Should return the most recent one (90)
        newest_entry = coordinator._automation_engine._cover_pos_history_mgr.get_latest_entry("cover.test")
        newest = newest_entry.position if newest_entry else None
        assert newest == 90


class TestPositionEntryAndTimestamps:
    """Test new timestamp functionality in position history."""

    def test_position_entry_creation(self):
        """Test PositionEntry dataclass creation and properties."""
        test_time = datetime(2025, 10, 4, 12, 0, 0, tzinfo=timezone.utc)

        entry = PositionEntry(position=50, cover_moved=True, timestamp=test_time)

        assert entry.position == 50
        assert entry.cover_moved is True
        assert entry.timestamp == test_time


class TestAutomationClosedMarkers:
    """Test persistence-facing automation closed marker behavior."""

    def test_export_and_restore_closed_markers_round_trip(self) -> None:
        """Exported automation-closed markers should be restorable after restart."""

        manager = CoverPositionHistoryManager()
        manager.mark_closed_by_automation("cover.living_room", TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET)

        restored_manager = CoverPositionHistoryManager()
        restored_manager.restore_closed_by_automation_markers(manager.export_closed_by_automation_markers())

        assert restored_manager.get_closed_by_automation_reason("cover.living_room") == TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET

    def test_closed_marker_change_callback_only_runs_on_real_changes(self) -> None:
        """Persistence callback should only run when the marker set actually changes."""

        callback = MagicMock()
        manager = CoverPositionHistoryManager(on_closed_by_automation_changed=callback)

        manager.mark_closed_by_automation("cover.living_room", TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET)
        manager.mark_closed_by_automation("cover.living_room", TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET)
        manager.clear_closed_by_automation("cover.living_room")
        manager.clear_closed_by_automation("cover.living_room")

        assert callback.call_count == 2

    def test_set_automation_owned_position_ignores_unknown_cover(self) -> None:
        """Updating an owned position should be a no-op without managed state."""

        manager = CoverPositionHistoryManager()

        manager.set_automation_owned_position("cover.living_room", 25)

        assert manager.get_automation_owned_position("cover.living_room") is None

    def test_mark_closed_by_automation_preserves_owned_position(self) -> None:
        """Legacy marker updates should keep the current automation-owned position."""

        manager = CoverPositionHistoryManager()
        manager.set_automation_managed_state(
            "cover.living_room",
            AutomationManagedState(position=35, automation_mode=AutomationMode.HEAT_PROTECTION),
        )

        manager.mark_closed_by_automation("cover.living_room", TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET)

        assert manager.get_automation_managed_state("cover.living_room") == AutomationManagedState(
            position=35,
            automation_mode=AutomationMode.EVENING_CLOSURE,
        )

    def test_mark_closed_by_automation_ignores_unknown_reason(self) -> None:
        """Unknown legacy reasons should not create managed state."""

        manager = CoverPositionHistoryManager()

        manager.mark_closed_by_automation("cover.living_room", "unsupported_reason")

        assert manager.get_automation_managed_state("cover.living_room") is None

    def test_restore_closed_by_automation_markers_filters_invalid_entries(self) -> None:
        """Only supported legacy markers should restore automation-managed state."""

        manager = CoverPositionHistoryManager()

        manager.restore_closed_by_automation_markers(
            {
                "cover.living_room": TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET,
                "cover.bedroom": TRANSL_LOGBOOK_REASON_KEEP_CLOSED_AFTER_EVENING_CLOSURE,
                "cover.office": TRANSL_LOGBOOK_REASON_HEAT_PROTECTION,
                "cover.invalid": "unsupported_reason",
                cast(object, 1): TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET,
            }
        )

        assert manager.export_automation_managed_states() == {
            "cover.living_room": {"position": 0, "automation_mode": AutomationMode.EVENING_CLOSURE.value},
            "cover.bedroom": {"position": 0, "automation_mode": AutomationMode.EVENING_CLOSURE.value},
            "cover.office": {"position": 0, "automation_mode": AutomationMode.HEAT_PROTECTION.value},
        }

    def test_restore_automation_managed_states_filters_invalid_payloads(self) -> None:
        """Managed-state restore should accept legacy compatible payloads and reject malformed ones."""

        manager = CoverPositionHistoryManager()

        restored = manager.restore_automation_managed_states(
            {
                "cover.valid": {"position": 25, "automation_mode": AutomationMode.EVENING_CLOSURE.value},
                "cover.legacy": {"position": 10, "cause": TRANSL_LOGBOOK_REASON_HEAT_PROTECTION},
                "cover.invalid_mode": {"position": 20, "automation_mode": "unsupported"},
                "cover.invalid_position": {"position": "20", "automation_mode": AutomationMode.HEAT_PROTECTION.value},
                "cover.invalid_shape": ["bad"],
                cast(object, 2): {"position": 15, "automation_mode": AutomationMode.HEAT_PROTECTION.value},
            }
        )

        assert restored == {"cover.valid", "cover.legacy"}
        assert manager.export_automation_managed_states() == {
            "cover.valid": {"position": 25, "automation_mode": AutomationMode.EVENING_CLOSURE.value},
            "cover.legacy": {"position": 10, "automation_mode": AutomationMode.HEAT_PROTECTION.value},
        }

    def test_lock_ownership_round_trips_through_persistence(self) -> None:
        """LOCK ownership should survive persistence for post-unlock passive control."""

        manager = CoverPositionHistoryManager()
        state = AutomationManagedState(position=0, automation_mode=AutomationMode.LOCK)
        manager.set_automation_managed_state("cover.living_room", state)

        restored_manager = CoverPositionHistoryManager()
        restored = restored_manager.restore_automation_managed_states(manager.export_automation_managed_states())

        assert restored == {"cover.living_room"}
        assert restored_manager.get_automation_managed_state("cover.living_room") == state

    @pytest.mark.asyncio
    async def test_coordinator_runtime_state_round_trip(self, hass) -> None:
        """Persisted runtime state should survive coordinator recreation."""

        from custom_components.smart_cover_automation.data import IntegrationConfigEntry
        from tests.conftest import create_temperature_config, create_test_config_entry

        config_entry = create_test_config_entry(create_temperature_config(), entry_id="persistent_entry")
        coordinator = DataUpdateCoordinator(hass, cast(IntegrationConfigEntry, config_entry))
        coordinator._automation_engine._cover_pos_history_mgr.mark_closed_by_automation(
            "cover.test_cover",
            TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET,
        )
        coordinator._automation_engine.restore_current_day_temperature_extrema({"date": "2026-05-26", "temp_max": 29.0, "temp_min": 18.0})
        await coordinator.async_persist_runtime_state()

        restored_entry = create_test_config_entry(create_temperature_config(), entry_id="persistent_entry")
        restored_coordinator = DataUpdateCoordinator(hass, cast(IntegrationConfigEntry, restored_entry))
        await restored_coordinator.async_restore_runtime_state()

        assert (
            restored_coordinator._automation_engine._cover_pos_history_mgr.get_closed_by_automation_reason("cover.test_cover")
            == TRANSL_LOGBOOK_REASON_CLOSE_AFTER_SUNSET
        )
        assert restored_coordinator._automation_engine.export_current_day_temperature_extrema() == {
            "date": "2026-05-26",
            "temp_max": 29.0,
            "temp_min": 18.0,
        }

    def test_cover_position_history_add_with_explicit_timestamp(self):
        """Test adding positions with explicit timestamps."""
        history = CoverPositionHistory()

        time1 = datetime(2025, 10, 4, 10, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 11, 0, 0, tzinfo=timezone.utc)
        time3 = datetime(2025, 10, 4, 12, 0, 0, tzinfo=timezone.utc)

        history.add_position(30, cover_moved=True, timestamp=time1)
        history.add_position(60, cover_moved=True, timestamp=time2)
        history.add_position(90, cover_moved=True, timestamp=time3)

        entries = history.get_all_entries()
        assert len(entries) == 3
        assert entries[0] == PositionEntry(position=90, cover_moved=True, timestamp=time3)
        assert entries[1] == PositionEntry(position=60, cover_moved=True, timestamp=time2)
        assert entries[2] == PositionEntry(position=30, cover_moved=True, timestamp=time1)

    def test_cover_position_history_add_with_auto_timestamp(self):
        """Test adding positions with automatic timestamp generation."""
        history = CoverPositionHistory()

        before_time = datetime.now(timezone.utc)
        history.add_position(75, cover_moved=True)
        after_time = datetime.now(timezone.utc)

        entry = history.get_newest_entry()
        assert entry is not None
        assert entry.position == 75
        assert entry.cover_moved is True
        assert before_time <= entry.timestamp <= after_time

    def test_cover_position_history_get_newest_entry(self):
        """Test getting newest entry with timestamp."""
        history = CoverPositionHistory()

        assert history.get_newest_entry() is None

        time1 = datetime(2025, 10, 4, 10, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 11, 0, 0, tzinfo=timezone.utc)

        history.add_position(40, cover_moved=True, timestamp=time1)
        history.add_position(80, cover_moved=True, timestamp=time2)

        newest = history.get_newest_entry()
        assert newest is not None
        assert newest.position == 80
        assert newest.cover_moved is True
        assert newest.timestamp == time2

    def test_cover_position_history_get_all_entries(self):
        """Test getting all entries with timestamps."""
        history = CoverPositionHistory()

        assert history.get_all_entries() == []

        time1 = datetime(2025, 10, 4, 9, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 11, 0, 0, tzinfo=timezone.utc)

        history.add_position(25, cover_moved=True, timestamp=time1)
        history.add_position(75, cover_moved=True, timestamp=time2)

        entries = history.get_all_entries()
        assert len(entries) == 2
        assert entries[0] == PositionEntry(position=75, cover_moved=True, timestamp=time2)
        assert entries[1] == PositionEntry(position=25, cover_moved=True, timestamp=time1)

    def test_cover_position_history_backward_compatibility(self):
        """Test that existing methods still work correctly with new timestamp functionality."""
        history = CoverPositionHistory()

        time1 = datetime(2025, 10, 4, 10, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 11, 0, 0, tzinfo=timezone.utc)

        history.add_position(35, cover_moved=True, timestamp=time1)
        history.add_position(65, cover_moved=True, timestamp=time2)

        entry = history.get_newest_entry()
        assert entry is not None and entry.position == 65
        assert list(history) == [65, 35]
        assert len(history) == 2
        assert bool(history) is True

    def test_position_history_manager_update_with_timestamp(self):
        """Test manager add method with explicit timestamps."""
        manager = CoverPositionHistoryManager()

        time1 = datetime(2025, 10, 4, 14, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 15, 0, 0, tzinfo=timezone.utc)

        manager.add("cover.test", 45, cover_moved=True, timestamp=time1)
        manager.add("cover.test", 85, cover_moved=True, timestamp=time2)

        entries = manager.get_entries("cover.test")
        assert len(entries) == 2
        assert entries[0] == PositionEntry(position=85, cover_moved=True, timestamp=time2)
        assert entries[1] == PositionEntry(position=45, cover_moved=True, timestamp=time1)

    def test_position_history_manager_update_auto_timestamp(self):
        """Test manager add method with automatic timestamp generation."""
        manager = CoverPositionHistoryManager()

        before_time = datetime.now(timezone.utc)
        manager.add("cover.test", 55, cover_moved=True)
        after_time = datetime.now(timezone.utc)

        latest_entry = manager.get_latest_entry("cover.test")
        assert latest_entry is not None
        assert latest_entry.position == 55
        assert latest_entry.cover_moved is True
        assert before_time <= latest_entry.timestamp <= after_time

    def test_position_history_manager_get_entries(self):
        """Test manager get_entries method."""
        manager = CoverPositionHistoryManager()

        assert manager.get_entries("cover.nonexistent") == []

        time1 = datetime(2025, 10, 4, 16, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 17, 0, 0, tzinfo=timezone.utc)
        time3 = datetime(2025, 10, 4, 18, 0, 0, tzinfo=timezone.utc)

        manager.add("cover.test", 20, cover_moved=True, timestamp=time1)
        manager.add("cover.test", 50, cover_moved=True, timestamp=time2)
        manager.add("cover.test", 80, cover_moved=True, timestamp=time3)

        entries = manager.get_entries("cover.test")
        assert len(entries) == 3
        assert entries[0] == PositionEntry(position=80, cover_moved=True, timestamp=time3)
        assert entries[1] == PositionEntry(position=50, cover_moved=True, timestamp=time2)
        assert entries[2] == PositionEntry(position=20, cover_moved=True, timestamp=time1)

    def test_position_history_manager_get_latest_entry(self):
        """Test manager get_latest_entry method."""
        manager = CoverPositionHistoryManager()

        assert manager.get_latest_entry("cover.nonexistent") is None

        time1 = datetime(2025, 10, 4, 19, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 20, 0, 0, tzinfo=timezone.utc)

        manager.add("cover.test", 30, cover_moved=True, timestamp=time1)
        manager.add("cover.test", 70, cover_moved=True, timestamp=time2)

        latest = manager.get_latest_entry("cover.test")
        assert latest is not None
        assert latest.position == 70
        assert latest.cover_moved is True
        assert latest.timestamp == time2

    def test_position_history_manager_backward_compatibility(self):
        """Test that manager's existing methods work correctly with new functionality."""
        manager = CoverPositionHistoryManager()

        time1 = datetime(2025, 10, 4, 21, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 4, 22, 0, 0, tzinfo=timezone.utc)

        manager.add("cover.test", 40, cover_moved=True, timestamp=time1)
        manager.add("cover.test", 90, cover_moved=True, timestamp=time2)

        assert [entry.position for entry in manager.get_entries("cover.test")] == [90, 40]
        latest_entry = manager.get_latest_entry("cover.test")
        assert latest_entry is not None and latest_entry.position == 90

    def test_position_history_with_none_positions_and_timestamps(self):
        """Test handling of None positions with timestamps."""
        manager = CoverPositionHistoryManager()

        time1 = datetime(2025, 10, 4, 23, 0, 0, tzinfo=timezone.utc)
        time2 = datetime(2025, 10, 5, 0, 0, 0, tzinfo=timezone.utc)

        manager.add("cover.test", 60, cover_moved=True, timestamp=time1)
        manager.add("cover.test", 80, cover_moved=True, timestamp=time2)

        assert [entry.position for entry in manager.get_entries("cover.test")] == [80, 60]
        latest_entry = manager.get_latest_entry("cover.test")
        assert latest_entry is not None and latest_entry.position == 80

        entries = manager.get_entries("cover.test")
        assert len(entries) == 2
        assert entries[0] == PositionEntry(position=80, cover_moved=True, timestamp=time2)
        assert entries[1] == PositionEntry(position=60, cover_moved=True, timestamp=time1)

    def test_position_history_size_limit_with_timestamps(self):
        """Test that size limit works correctly with timestamped entries."""
        manager = CoverPositionHistoryManager()

        base_time = datetime(2025, 10, 4, 12, 0, 0, tzinfo=timezone.utc)

        for i in range(COVER_POSITION_HISTORY_SIZE + 3):
            timestamp = base_time.replace(minute=i)
            manager.add("cover.test", i * 10, cover_moved=True, timestamp=timestamp)

        entries = manager.get_entries("cover.test")
        assert len(entries) == COVER_POSITION_HISTORY_SIZE

        expected_newest_positions = [(COVER_POSITION_HISTORY_SIZE + 2 - i) * 10 for i in range(COVER_POSITION_HISTORY_SIZE)]
        actual_positions = [entry.position for entry in entries]
        assert actual_positions == expected_newest_positions

    def test_position_history_manager_recent_automation_action_round_trip(self):
        """Test storing and retrieving recent automation action metadata."""

        manager = CoverPositionHistoryManager()
        expires_at = datetime(2025, 10, 5, 12, 0, 0, tzinfo=timezone.utc)

        manager.set_recent_automation_action("cover.test", expected_position=0, allowed_position_drift=5, expires_at=expires_at)

        recent_automation_action = manager.get_recent_automation_action("cover.test")
        assert recent_automation_action == RecentAutomationAction(
            expected_position=0,
            allowed_position_drift=5,
            expires_at=expires_at,
        )

    def test_position_history_manager_recent_automation_action_round_trip_with_tilt(self):
        """Test storing and retrieving recent automation action tilt metadata."""

        manager = CoverPositionHistoryManager()
        expires_at = datetime(2025, 10, 5, 12, 0, 0, tzinfo=timezone.utc)

        manager.set_recent_automation_action(
            "cover.test",
            expected_position=0,
            allowed_position_drift=5,
            expires_at=expires_at,
            expected_tilt_position=75,
            allowed_tilt_drift=3,
        )

        recent_automation_action = manager.get_recent_automation_action("cover.test")
        assert recent_automation_action == RecentAutomationAction(
            expected_position=0,
            allowed_position_drift=5,
            expires_at=expires_at,
            expected_tilt_position=75,
            allowed_tilt_drift=3,
        )

    def test_position_history_manager_clear_recent_automation_action(self):
        """Test clearing recent automation action metadata."""

        manager = CoverPositionHistoryManager()
        expires_at = datetime(2025, 10, 5, 12, 0, 0, tzinfo=timezone.utc)
        manager.set_recent_automation_action("cover.test", expected_position=100, allowed_position_drift=5, expires_at=expires_at)

        manager.clear_recent_automation_action("cover.test")

        assert manager.get_recent_automation_action("cover.test") is None

    def test_register_stuck_moving_state_once_per_stuck_state(self):
        """A stuck moving state is newly registered once per cover and last_changed timestamp."""

        manager = CoverPositionHistoryManager()
        stuck_since = datetime(2026, 12, 21, 9, 0, 0, tzinfo=timezone.utc)
        later_stuck_since = datetime(2026, 12, 21, 11, 0, 0, tzinfo=timezone.utc)

        assert manager.register_stuck_moving_state("cover.test", stuck_since) is True
        assert manager.register_stuck_moving_state("cover.test", stuck_since) is False
        # Independent per cover
        assert manager.register_stuck_moving_state("cover.other", stuck_since) is True
        # A new stuck state of the same cover
        assert manager.register_stuck_moving_state("cover.test", later_stuck_since) is True
        assert manager.register_stuck_moving_state("cover.test", later_stuck_since) is False
