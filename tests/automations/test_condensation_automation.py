"""
Unit tests for CondensationPreventionAutomation.
"""

from smarthome.automations.condensation import CondensationPreventionAutomation
from smarthome.core.events import EventBus
from smarthome.core.registry import DeviceRegistry
from smarthome.drivers.virtual.mock_climate import VirtualClimateSensor, VirtualDehumidifier
from smarthome.physics.psychrometrics import GlazingType


def test_condensation_prevention_adjusts_dehumidifier():
    registry = DeviceRegistry()
    event_bus = EventBus()

    # Outdoor weather sensor in 'outdoor' room
    outdoor = VirtualClimateSensor(
        device_id="out_weather",
        name="Outdoor Sensor",
        room="outdoor",
        initial_temp=-5.0,  # Cold outside (-5°C)
        initial_rh=80.0,
    )
    registry.register(outdoor)

    # Living room sensor and dehumidifier
    indoor_sensor = VirtualClimateSensor(
        device_id="lr_sensor",
        name="Living Room Sensor",
        room="living_room",
        initial_temp=20.0,
        initial_rh=65.0,  # High room humidity
    )
    dehumidifier = VirtualDehumidifier(
        device_id="lr_dehumidifier",
        name="Living Room Dehumidifier",
        room="living_room",
    )
    # Default target starts at 55
    dehumidifier.set_target_humidity(55)

    registry.register(indoor_sensor)
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(
        glazing=GlazingType.DOUBLE,
        min_target_rh=40,
        max_target_rh=60,
    )

    logs = automation.evaluate(registry, event_bus)

    # Because outside is -5°C and inside is 20°C:
    # Double glazing glass surface = 20 - 0.25*(25) = 13.75°C
    # Safe dew point is 13.75 - 1.5 = 12.25°C
    # Inverted target RH is ~60%
    assert dehumidifier.target_humidity_percent is not None
    assert dehumidifier.target_humidity_percent <= 60
    assert any("Living Room Dehumidifier" in line for line in logs)


def test_tank_full_skips_adjustment():
    registry = DeviceRegistry()
    event_bus = EventBus()

    outdoor = VirtualClimateSensor(
        device_id="out_weather",
        name="Outdoor Sensor",
        room="outdoor",
        initial_temp=-5.0,
        initial_rh=80.0,
    )
    dehumidifier = VirtualDehumidifier(
        device_id="lr_dehumidifier",
        name="Living Room Dehumidifier",
        room="living_room",
    )
    dehumidifier.set_tank_full(True)

    registry.register(outdoor)
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation()
    logs = automation.evaluate(registry, event_bus)

    assert any("tank is full" in line for line in logs)


def _room_dehumidifier(target_rh: int = 60) -> VirtualDehumidifier:
    dehumidifier = VirtualDehumidifier(
        device_id="lr_dehumidifier",
        name="Living Room Dehumidifier",
        room="living_room",
    )
    dehumidifier.set_target_humidity(target_rh)
    # Count only the writes the automation makes, not this setup call.
    dehumidifier.set_target_calls = 0
    return dehumidifier


def _living_room_automation(**kwargs) -> CondensationPreventionAutomation:
    defaults = {"target_dew_point_c": 12.0, "min_target_rh": 35, "max_target_rh": 70}
    defaults.update(kwargs)
    return CondensationPreventionAutomation(**defaults)


def test_fixed_dew_point_mode_without_outdoor_sensor():
    registry = DeviceRegistry()
    event_bus = EventBus()

    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor",
            name="Living Room Sensor",
            room="living_room",
            initial_temp=20.0,
            initial_rh=65.0,
        )
    )
    dehumidifier = _room_dehumidifier(target_rh=45)
    registry.register(dehumidifier)

    # Fixed mode needs no outdoor sensor.
    automation = _living_room_automation()
    logs = automation.evaluate(registry, event_bus)

    # A 12°C dew point at 20°C is ~60.0% RH, snapped to the 5% device step.
    assert dehumidifier.target_humidity_percent == 60
    assert any("SafeDewPoint=12.0" in line for line in logs)
    assert not any("No outdoor temperature" in line for line in logs)


def test_window_mode_requires_outdoor_temperature():
    registry = DeviceRegistry()
    event_bus = EventBus()

    dehumidifier = _room_dehumidifier()
    dehumidifier.set_current_humidity(60.0)
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation()  # window mode, no target_dew_point_c
    logs = automation.evaluate(registry, event_bus)

    assert any("No outdoor temperature sensor" in line for line in logs)
    assert dehumidifier.set_target_calls == 0


def test_deadband_blocks_move_within_band():
    registry = DeviceRegistry()
    event_bus = EventBus()
    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor",
            name="Living Room Sensor",
            room="living_room",
            initial_temp=20.0,
            initial_rh=65.0,
        )
    )
    # Raw safe RH is 60.0%; the current target of 55% is inside the 6% deadband.
    dehumidifier = _room_dehumidifier(target_rh=55)
    registry.register(dehumidifier)

    automation = _living_room_automation(rh_deadband=6)
    logs = automation.evaluate(registry, event_bus)

    assert dehumidifier.set_target_calls == 0
    assert dehumidifier.target_humidity_percent == 55
    assert any("within deadband" in line for line in logs)


def test_deadband_allows_move_beyond_band():
    registry = DeviceRegistry()
    event_bus = EventBus()
    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor",
            name="Living Room Sensor",
            room="living_room",
            initial_temp=20.0,
            initial_rh=65.0,
        )
    )
    dehumidifier = _room_dehumidifier(target_rh=55)
    registry.register(dehumidifier)

    # 60.0% - 55% = 5.0% is at the 5% deadband edge, so the write goes through.
    automation = _living_room_automation(rh_deadband=5)
    automation.evaluate(registry, event_bus)

    assert dehumidifier.set_target_calls == 1
    assert dehumidifier.target_humidity_percent == 60


def test_target_clamped_to_config_and_device_overlap():
    registry = DeviceRegistry()
    event_bus = EventBus()
    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor",
            name="Living Room Sensor",
            room="living_room",
            initial_temp=20.0,
            initial_rh=65.0,
        )
    )
    dehumidifier = _room_dehumidifier(target_rh=45)
    registry.register(dehumidifier)

    # Raw target is ~60%, capped by max_target_rh to the device step below it.
    automation = _living_room_automation(min_target_rh=40, max_target_rh=50)
    automation.evaluate(registry, event_bus)

    assert dehumidifier.target_humidity_percent == 50


def test_non_overlapping_bounds_are_logged_and_skipped():
    registry = DeviceRegistry()
    event_bus = EventBus()
    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor",
            name="Living Room Sensor",
            room="living_room",
            initial_temp=20.0,
            initial_rh=65.0,
        )
    )
    dehumidifier = _room_dehumidifier()
    registry.register(dehumidifier)

    # Config min 75% is above the device max of 70%.
    automation = _living_room_automation(min_target_rh=75, max_target_rh=80)
    logs = automation.evaluate(registry, event_bus)

    assert any("do not overlap the device range" in line for line in logs)
    assert dehumidifier.set_target_calls == 0


def test_assumed_temp_and_builtin_sensor_are_logged():
    registry = DeviceRegistry()
    event_bus = EventBus()

    # Dehumidifier only: no separate temperature sensor, so the default is used
    # and the built-in humidity sensor is the fallback.
    dehumidifier = _room_dehumidifier(target_rh=55)
    dehumidifier.set_current_humidity(60.0)
    registry.register(dehumidifier)

    automation = _living_room_automation(target_dew_point_c=14.0)
    logs = automation.evaluate(registry, event_bus)

    assert any("indoor temp assumed" in line for line in logs)
    assert any("built-in sensor" in line for line in logs)


def test_multiple_sensors_in_room_picks_worst_case():
    registry = DeviceRegistry()
    event_bus = EventBus()

    # Sensor 1: warmer, lower humidity
    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor_1",
            name="Living Room Sensor 1",
            room="living_room",
            initial_temp=22.0,
            initial_rh=50.0,
        )
    )
    # Sensor 2: cooler, higher humidity (worst-case for condensation)
    registry.register(
        VirtualClimateSensor(
            device_id="lr_sensor_2",
            name="Living Room Sensor 2",
            room="living_room",
            initial_temp=18.0,
            initial_rh=68.0,
        )
    )
    dehumidifier = _room_dehumidifier(target_rh=45)
    registry.register(dehumidifier)

    automation = _living_room_automation(target_dew_point_c=10.0)
    logs = automation.evaluate(registry, event_bus)

    # Room climate should aggregate to 18.0 C (min) and 68.0% (max)
    assert any("In=18.0°C/68%RH" in line for line in logs)


def test_predictive_lookahead_uses_forecast_minimum():
    registry = DeviceRegistry()
    event_bus = EventBus()

    # Outdoor sensor has current temp 12.0°C, but overnight forecast plunges to 0.0°C
    outdoor = VirtualClimateSensor(
        device_id="out_weather",
        name="Outdoor Sensor",
        room="outdoor",
        initial_temp=12.0,
        initial_rh=70.0,
        initial_forecast_temps=(11.0, 10.0, 8.0, 6.0, 4.0, 2.0, 0.0, 1.0, 3.0),
    )
    registry.register(outdoor)

    indoor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=55.0,
    )
    registry.register(indoor)

    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehumidifier.set_target_humidity(60)
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(
        lookahead_hours=12,
        glazing=GlazingType.DOUBLE,
        min_target_rh=40,
        max_target_rh=60,
    )
    logs = automation.evaluate(registry, event_bus)

    # Effective outdoor temp is 0.0°C instead of 12.0°C
    # Double glazing at 20°C in, 0°C out gives glass temp = 20 - 0.3*(20) = 14.0°C
    # Safe dew point = 14.0 - 1.5 = 12.5°C -> Safe RH is ~62.0% -> Target 60%
    assert any("12hMin=0.0°C" in line for line in logs)
    assert any("window Out=12.0°C" in line for line in logs)


def test_predictive_lookahead_disabled_uses_current_only():
    registry = DeviceRegistry()
    event_bus = EventBus()

    outdoor = VirtualClimateSensor(
        device_id="out_weather",
        name="Outdoor Sensor",
        room="outdoor",
        initial_temp=12.0,
        initial_rh=70.0,
        initial_forecast_temps=(0.0, 0.0, 0.0),
    )
    registry.register(outdoor)

    indoor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=55.0,
    )
    registry.register(indoor)

    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehumidifier.set_target_humidity(60)
    registry.register(dehumidifier)

    # Disable lookahead (lookahead_hours=0)
    automation = CondensationPreventionAutomation(
        lookahead_hours=0,
        glazing=GlazingType.DOUBLE,
    )
    logs = automation.evaluate(registry, event_bus)

    # Should use current 12.0°C and NOT mention forecast minimum
    assert any("window Out=12.0°C" in line for line in logs)
    assert not any("hMin=" in line for line in logs)


def test_predictive_lookahead_warmer_forecast_keeps_current():
    registry = DeviceRegistry()

    # Current temp is already cold (2.0°C), forecast warms up (5.0°C, 8.0°C)
    outdoor = VirtualClimateSensor(
        device_id="out_weather",
        name="Outdoor Sensor",
        room="outdoor",
        initial_temp=2.0,
        initial_rh=70.0,
        initial_forecast_temps=(5.0, 8.0, 10.0),
    )
    registry.register(outdoor)

    indoor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=55.0,
    )
    registry.register(indoor)

    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(lookahead_hours=12)
    effective_temp, current_temp, forecast_min = automation._resolve_outdoor_temperature(registry)

    # Effective temp is min(2.0, 5.0) = 2.0
    assert current_temp == 2.0
    assert forecast_min == 5.0
    assert effective_temp == 2.0


def test_auto_power_turns_on_when_rh_above_threshold():
    from datetime import datetime

    registry = DeviceRegistry()
    event_bus = EventBus()

    # Room sensor: 20°C, 65% RH
    sensor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=65.0,
    )
    registry.register(sensor)

    # Dehumidifier initially OFF, target 55
    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehumidifier.turn_off()
    assert dehumidifier.is_on is False
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(
        target_dew_point_c=10.0,  # Safe target ~55% RH
        auto_power=True,
        turn_on_offset_rh=2.0,  # Threshold = 55 + 2 = 57%
        min_cycle_seconds=300,
    )

    t1 = datetime(2026, 10, 23, 10, 0, 0)
    logs = automation.evaluate(registry, event_bus, current_dt=t1)

    # 65% RH >= 57% threshold -> turns ON
    assert dehumidifier.is_on is True
    assert any("Auto Turned ON" in line for line in logs)


def test_auto_power_turns_off_when_rh_below_threshold():
    from datetime import datetime

    registry = DeviceRegistry()
    event_bus = EventBus()

    # Room sensor: 20°C, 48% RH (dry room)
    sensor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=48.0,
    )
    registry.register(sensor)

    # Dehumidifier initially ON
    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehumidifier.turn_on()
    assert dehumidifier.is_on is True
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(
        target_dew_point_c=10.0,  # Safe target ~55% RH
        auto_power=True,
        turn_off_offset_rh=2.0,  # Threshold = 55 - 2 = 53%
        min_cycle_seconds=300,
    )

    t1 = datetime(2026, 10, 23, 10, 0, 0)
    logs = automation.evaluate(registry, event_bus, current_dt=t1)

    # 48% RH <= 53% threshold -> turns OFF
    assert dehumidifier.is_on is False
    assert any("Auto Turned OFF" in line for line in logs)


def test_auto_power_respects_min_cycle_cooldown():
    from datetime import datetime

    registry = DeviceRegistry()
    event_bus = EventBus()

    sensor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=65.0,
    )
    registry.register(sensor)

    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehumidifier.turn_off()
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(
        target_dew_point_c=10.0,
        auto_power=True,
        turn_on_offset_rh=2.0,
        turn_off_offset_rh=2.0,
        min_cycle_seconds=600,  # 10 minutes
    )

    t1 = datetime(2026, 10, 23, 10, 0, 0)
    automation.evaluate(registry, event_bus, current_dt=t1)
    assert dehumidifier.is_on is True

    # Room suddenly drops below off-threshold 1 minute later
    sensor.set_environment(temp_c=20.0, rh_pct=45.0)
    t2 = datetime(2026, 10, 23, 10, 1, 0)  # Only 60s elapsed (< 600s)
    logs2 = automation.evaluate(registry, event_bus, current_dt=t2)

    # Cooldown blocks turn-off
    assert dehumidifier.is_on is True
    assert any("turn-off pending: cooldown" in line for line in logs2)


def test_auto_power_skips_turn_on_when_room_excluded():
    from datetime import datetime

    registry = DeviceRegistry()
    event_bus = EventBus()

    sensor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=75.0,  # Very high humidity
    )
    registry.register(sensor)

    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehumidifier",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehumidifier.turn_off()
    registry.register(dehumidifier)

    # Dummy object with label attribute
    class DummyWindow:
        label = "Night Exclusion"

    def mock_exclusion_checker(room: str, dt: datetime | None):
        return True, DummyWindow()

    automation = CondensationPreventionAutomation(
        target_dew_point_c=10.0,
        auto_power=True,
        exclusion_checker=mock_exclusion_checker,
    )

    t1 = datetime(2026, 10, 23, 3, 0, 0)
    logs = automation.evaluate(registry, event_bus, current_dt=t1)

    # Dehumidifier must stay OFF despite 75% RH because room is excluded
    assert dehumidifier.is_on is False
    assert any("EXCLUDED: 'Night Exclusion' - power blocked" in line for line in logs)


def test_compute_room_status_without_dehumidifier():
    registry = DeviceRegistry()

    # Living room with only climate sensor (no dehumidifier)
    living_sensor = VirtualClimateSensor(
        device_id="living_sensor",
        name="Living Room Sensor",
        room="living_room",
        initial_temp=21.0,
        initial_rh=55.0,
    )
    registry.register(living_sensor)

    outdoor = VirtualClimateSensor(
        device_id="outdoor_sensor",
        name="Outdoor Sensor",
        room="outdoor",
        initial_temp=5.0,
        initial_rh=80.0,
    )
    registry.register(outdoor)

    automation = CondensationPreventionAutomation(glazing="double")
    status = automation.compute_room_status(registry, "living_room", dehum_dev=None)

    assert status["indoor_temp_c"] == 21.0
    assert status["indoor_rh_percent"] == 55.0
    assert status["temp_assumed"] is False
    assert status["dew_point_c"] is not None
    assert round(status["dew_point_c"], 1) == 11.6
    assert status["safe_dew_point_c"] is not None
    assert status["safe_target_rh"] is not None
    assert status["cooldown_remaining_seconds"] == 0.0
    assert status["is_overridden"] is False


def test_offline_sensor_ignored_and_offline_dehumidifier_skipped():
    registry = DeviceRegistry()
    event_bus = EventBus()

    offline_sensor = VirtualClimateSensor(
        device_id="bed_offline",
        name="Offline Sensor",
        room="bedroom",
        initial_temp=10.0,
        initial_rh=90.0,
    )
    offline_sensor._online = False
    online_sensor = VirtualClimateSensor(
        device_id="bed_online",
        name="Online Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=55.0,
    )
    dehumidifier = _room_dehumidifier(target_rh=55)
    dehumidifier.room = "bedroom"
    registry.register(offline_sensor)
    registry.register(online_sensor)
    registry.register(dehumidifier)

    automation = _living_room_automation(target_dew_point_c=10.0)
    logs = automation.evaluate(registry, event_bus)

    # Should use online sensor (20.0C / 55%), NOT offline sensor (10.0C / 90%)
    assert any("In=20.0°C/55%RH" in line for line in logs)

    # Offline dehumidifier is skipped
    class _OfflineDehum(VirtualDehumidifier):
        @property
        def is_online(self) -> bool:
            return False

    reg2 = DeviceRegistry()
    reg2.register(_OfflineDehum(device_id="dh_off", name="Offline Dehum", room="bedroom"))
    logs2 = automation.evaluate(reg2, event_bus)
    assert any("is offline. Skipping adjustment." in line for line in logs2)


def test_skips_target_humidity_in_sleep_mode():
    registry = DeviceRegistry()
    event_bus = EventBus()

    outdoor = VirtualClimateSensor(
        device_id="out_weather",
        name="Outdoor",
        room="outdoor",
        initial_temp=8.0,
        initial_rh=80.0,
    )
    indoor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=19.0,
        initial_rh=70.0,
    )
    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehum",
        name="Bedroom Dehum",
        room="bedroom",
    )
    dehumidifier.set_target_humidity(55)
    dehumidifier.set_mode("sleep")
    registry.register(outdoor)
    registry.register(indoor)
    registry.register(dehumidifier)

    automation = CondensationPreventionAutomation(
        glazing=GlazingType.DOUBLE,
        safety_margin_c=3.5,
        rh_deadband=2,
        auto_power=True,
    )
    logs = automation.evaluate(registry, event_bus)

    # Target remains unchanged at 55% (not updated while in sleep mode), but auto_power turns ON
    assert dehumidifier.target_humidity_percent == 55
    assert dehumidifier.is_on is True
    assert any("[target locked in sleep mode]" in line for line in logs)


def test_condensation_risk_logged_during_hold_and_exclusion_and_null_status():
    registry = DeviceRegistry()
    event_bus = EventBus()

    indoor = VirtualClimateSensor(
        device_id="bed_sensor",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=19.0,
        initial_rh=78.0,
    )
    dehumidifier = VirtualDehumidifier(
        device_id="bed_dehum",
        name="Bedroom Dehum",
        room="bedroom",
    )
    registry.register(indoor)
    registry.register(dehumidifier)

    # Without outdoor sensor or fixed target, thresholds should be None (not faked at 55)
    window_auto = CondensationPreventionAutomation(glazing=GlazingType.DOUBLE)
    status = window_auto.compute_room_status(registry, "bedroom", dehumidifier)
    assert status["safe_target_rh"] is None
    assert status["turn_on_threshold_rh"] is None
    assert status["turn_off_threshold_rh"] is None

    # Held device still logs CONDENSATION RISK ACTIVE when indoor_rh > raw_safe_rh
    power_events: list[tuple[str, float]] = []
    held_auto = CondensationPreventionAutomation(
        target_dew_point_c=10.0,
        override_checker=lambda dev_id, ts: (True, 300),
        on_power_change=lambda dev_id, ts: power_events.append((dev_id, ts)),
    )
    logs_held = held_auto.evaluate(registry, event_bus)
    assert any(
        "[MANUAL HOLD: 5m remaining] [CONDENSATION RISK ACTIVE]" in line for line in logs_held
    )

    # Excluded device still logs CONDENSATION RISK ACTIVE
    excl_auto = CondensationPreventionAutomation(
        target_dew_point_c=10.0,
        exclusion_checker=lambda room, dt: (True, {"label": "Peak"}),
    )
    logs_excl = excl_auto.evaluate(registry, event_bus)
    assert any("[CONDENSATION RISK ACTIVE]" in line for line in logs_excl)

    # Auto power triggers on_power_change callback
    dehumidifier.turn_off()
    dehumidifier.set_target_humidity(55)
    active_auto = CondensationPreventionAutomation(
        target_dew_point_c=10.0,
        auto_power=True,
        on_power_change=lambda dev_id, ts: power_events.append((dev_id, ts)),
    )
    active_auto.evaluate(registry, event_bus)
    assert len(power_events) == 1
    assert power_events[0][0] == "bed_dehum"


def test_schedule_and_exclusion_lifecycle_updates_target_at_boundaries():
    from datetime import datetime

    from smarthome.app import SmartHomeApplication
    from smarthome.automations.schedule import QuietScheduleAutomation
    from smarthome.config.schema import SmartHomeConfig

    class _TracingDehumidifier(VirtualDehumidifier):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.call_order: list[str] = []

        def turn_on(self) -> bool:
            self.call_order.append("turn_on")
            return super().turn_on()

        def set_target_humidity(self, target_percent: int) -> bool:
            self.call_order.append(f"set_target:{target_percent}")
            return super().set_target_humidity(target_percent)

        def set_mode(self, mode: str) -> bool:
            self.call_order.append(f"set_mode:{mode}")
            return super().set_mode(mode)

    cfg = SmartHomeConfig.from_dict(
        {
            "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
            "condensation": {
                "enabled": True,
                "glazing": "double",
                "safety_margin_c": 3.5,
                "rh_deadband": 2,
                "lookahead_hours": 0,
                "auto_power": True,
                "turn_on_offset_rh": 1.0,
                "turn_off_offset_rh": 2.0,
                "min_target_rh": 45,
                "max_target_rh": 60,
                "min_cycle_seconds": 600,
            },
            "quiet_schedule": {
                "enabled": True,
                "start_time": "23:00",
                "end_time": "08:00",
                "night_mode": "sleep",
                "day_mode": "manual",
                "rooms": ["bedroom"],
                "exclusion_windows": [
                    {
                        "label": "Daytime",
                        "start_time": "08:00",
                        "end_time": "23:00",
                        "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                        "rooms": ["bedroom"],
                        "enabled": True,
                    }
                ],
            },
        }
    )

    app = SmartHomeApplication(cfg, refresh_on_init=False)
    try:
        outdoor = VirtualClimateSensor(
            device_id="weather_outdoor",
            name="Outdoor",
            room="outdoor",
            initial_temp=-2.0,
            initial_rh=80.0,
        )
        indoor = VirtualClimateSensor(
            device_id="bed_sensor",
            name="Bedroom Sensor",
            room="bedroom",
            initial_temp=18.5,
            initial_rh=62.0,
        )
        dehum = _TracingDehumidifier(
            device_id="bed_dehum",
            name="Bedroom Dehum",
            room="bedroom",
        )
        dehum.turn_off()
        dehum.set_mode("manual")
        dehum.set_target_humidity(60)
        dehum.set_target_calls = 0
        dehum.call_order.clear()

        app.registry.register(outdoor)
        app.registry.register(indoor)
        app.registry.register(dehum)

        # 1. During 08:00-23:00 exclusion: no power or target writes occur
        app.evaluate_cycle(current_dt=datetime(2026, 11, 26, 14, 0, 0))
        assert dehum.is_on is False
        assert dehum.target_humidity_percent == 60
        assert dehum.set_target_calls == 0
        assert dehum.call_order == []

        # 2. At 23:00 (exclusion ends, sleep begins): turns ON -> sets target 55% -> enters sleep
        app.evaluate_cycle(current_dt=datetime(2026, 11, 26, 23, 0, 0))
        assert dehum.is_on is True
        assert dehum.target_humidity_percent == 55
        assert dehum.current_mode == "sleep"
        assert dehum.call_order == ["turn_on", "set_target:55", "set_mode:sleep"]

        # 3. At 02:00 with colder outdoor (-10.0°C -> 50%): target stays locked in sleep mode
        outdoor.set_environment(temp_c=-10.0, rh_pct=80.0)
        dehum.call_order.clear()
        logs_0200 = app.evaluate_cycle(current_dt=datetime(2026, 11, 27, 2, 0, 0))
        assert dehum.target_humidity_percent == 55
        assert any("[target locked in sleep mode]" in line for line in logs_0200)
        assert dehum.call_order == []

        # 4. At 08:00 (if exclusion not blocking): exits sleep -> updates target to 50% in one cycle
        sched_auto = next(a for a in app.automations if isinstance(a, QuietScheduleAutomation))
        sched_auto.exclusion_windows[0].enabled = False
        app.evaluate_cycle(current_dt=datetime(2026, 11, 27, 8, 0, 0))
        assert dehum.current_mode == "manual"
        assert dehum.target_humidity_percent == 50
        assert dehum.call_order == ["set_mode:manual", "set_target:50"]
    finally:
        app.stop()
