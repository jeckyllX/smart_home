"""
Tests for Manual Override / Hold timer preventing automations from fighting manual changes.
"""

from __future__ import annotations

from datetime import datetime

from smarthome.app import SmartHomeApplication
from smarthome.automations.condensation import CondensationPreventionAutomation
from smarthome.automations.schedule import QuietScheduleAutomation
from smarthome.config.schema import SmartHomeConfig
from smarthome.drivers.virtual.mock_climate import VirtualClimateSensor, VirtualDehumidifier


def test_manual_override_prevents_schedule_and_condensation_changes():
    cfg = SmartHomeConfig.from_dict(
        {
            "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
            "condensation": {
                "enabled": True,
                "target_dew_point_c": 10.0,
                "manual_override_minutes": 120,
            },
            "quiet_schedule": {
                "enabled": True,
                "start_time": "23:00",
                "end_time": "07:00",
                "night_mode": "sleep",
                "day_mode": "manual",
            },
        }
    )
    app = SmartHomeApplication(cfg, refresh_on_init=False)

    dehum = VirtualDehumidifier(
        device_id="dh_bed",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    sensor = VirtualClimateSensor(
        device_id="sensor_bed",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=65.0,
    )
    app.registry.register(dehum)
    app.registry.register(sensor)

    # User manually switches dehumidifier to 'laundry' mode and target 40%
    ok1, _ = app.execute_device_command("dh_bed", "set_mode", mode="laundry")
    ok2, _ = app.execute_device_command("dh_bed", "set_target", humidity=40)
    assert ok1 is True and ok2 is True
    assert dehum.current_mode == "laundry"
    assert dehum.target_humidity_percent == 40

    is_held, rem = app.is_device_overridden("dh_bed")
    assert is_held is True
    assert rem > 3600

    # Evaluate schedule and condensation during night hours while hold is active
    night_dt = datetime.fromtimestamp(app._manual_overrides["dh_bed"] - 1800)
    for auto in app.automations:
        if isinstance(auto, (QuietScheduleAutomation, CondensationPreventionAutomation)):
            logs = auto.evaluate(app.registry, app.event_bus, current_dt=night_dt)
            assert any("MANUAL HOLD" in entry for entry in logs)

    # Mode and target RH must remain untouched by automations
    assert dehum.current_mode == "laundry"
    assert dehum.target_humidity_percent == 40

    # Clear manual override -> next evaluation applies automation rules
    ok_clear, _ = app.execute_device_command("dh_bed", "clear_override")
    assert ok_clear is True
    assert app.is_device_overridden("dh_bed")[0] is False


def test_manual_override_takes_precedence_over_exclusion_window():
    cfg = SmartHomeConfig.from_dict(
        {
            "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
            "condensation": {
                "enabled": True,
                "target_dew_point_c": 10.0,
                "manual_override_minutes": 120,
            },
            "quiet_schedule": {
                "enabled": True,
                "exclusion_windows": [
                    {
                        "label": "Night Silence",
                        "start_time": "00:00",
                        "end_time": "23:59",
                        "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                        "rooms": ["bedroom"],
                        "enabled": True,
                    }
                ],
            },
        }
    )
    app = SmartHomeApplication(cfg, refresh_on_init=False)

    dehum = VirtualDehumidifier(
        device_id="dh_bed",
        name="Bedroom Dehumidifier",
        room="bedroom",
    )
    dehum.turn_off()
    sensor = VirtualClimateSensor(
        device_id="sensor_bed",
        name="Bedroom Sensor",
        room="bedroom",
        initial_temp=20.0,
        initial_rh=65.0,
    )
    app.registry.register(dehum)
    app.registry.register(sensor)

    # User manually turns ON the dehumidifier during an active exclusion window
    ok, _ = app.execute_device_command("dh_bed", "turn_on")
    assert ok is True
    assert dehum.is_on is True

    # Both QuietScheduleAutomation and CondensationPreventionAutomation must respect the manual hold
    now_dt = datetime.fromtimestamp(app._manual_overrides["dh_bed"] - 1800)
    for auto in app.automations:
        if isinstance(auto, (QuietScheduleAutomation, CondensationPreventionAutomation)):
            logs = auto.evaluate(app.registry, app.event_bus, current_dt=now_dt)
            assert any("MANUAL HOLD" in entry for entry in logs)

    assert dehum.is_on is True


def test_update_config_preserves_cooldown_and_alert_state():
    from smarthome.automations.alerts import HealthAlertAutomation

    cfg = SmartHomeConfig.from_dict(
        {
            "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
            "condensation": {"enabled": True, "target_dew_point_c": 10.0},
            "alerts": {"enabled": True},
        }
    )
    app = SmartHomeApplication(cfg, refresh_on_init=False)

    cond_auto = next(a for a in app.automations if isinstance(a, CondensationPreventionAutomation))
    alert_auto = next(a for a in app.automations if isinstance(a, HealthAlertAutomation))
    cond_auto._last_power_change["dh_bed"] = 12345.0
    alert_auto._last_notified["tank_full:dh_bed"] = 67890.0

    app.update_config({"condensation": {"min_target_rh": 45}})

    new_cond = next(a for a in app.automations if isinstance(a, CondensationPreventionAutomation))
    new_alert = next(a for a in app.automations if isinstance(a, HealthAlertAutomation))
    assert new_cond._last_power_change.get("dh_bed") == 12345.0
    assert new_alert._last_notified.get("tank_full:dh_bed") == 67890.0


def test_runtime_overrides_and_cooldown_persist_across_restart(tmp_path):
    db_file = tmp_path / "state.db"
    cfg = SmartHomeConfig.from_dict(
        {
            "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
            "condensation": {
                "enabled": True,
                "target_dew_point_c": 10.0,
                "min_cycle_seconds": 600,
                "manual_override_minutes": 120,
            },
            "history_db_path": str(db_file),
        }
    )
    cfg.raw_path = tmp_path / "config.json"
    cfg.save()

    app1 = SmartHomeApplication(cfg, refresh_on_init=False)
    try:
        dehum1 = VirtualDehumidifier(device_id="dh_bed", name="Bedroom Dehum", room="bedroom")
        app1.registry.register(dehum1)
        ok, _ = app1.execute_device_command("dh_bed", "turn_off")
        assert ok is True
        assert app1.is_device_overridden("dh_bed")[0] is True
        assert "dh_bed" in app1._last_power_change
        recorded_ts = app1._last_power_change["dh_bed"]
    finally:
        app1.stop()

    # Restart new SmartHomeApplication pointing at same history DB
    app2 = SmartHomeApplication(cfg, refresh_on_init=False)
    try:
        is_held, rem = app2.is_device_overridden("dh_bed")
        assert is_held is True
        assert rem > 3600
        cond_auto = next(
            a for a in app2.automations if isinstance(a, CondensationPreventionAutomation)
        )
        assert cond_auto._last_power_change.get("dh_bed") == recorded_ts
    finally:
        app2.stop()


def test_filter_life_tracks_runtime_guideline_and_persists_reset(tmp_path):
    from datetime import datetime, timedelta

    db_file = tmp_path / "filter_state.db"
    cfg = SmartHomeConfig.from_dict(
        {
            "location": {"latitude": 0.0, "longitude": 0.0, "city": "Test City"},
            "condensation": {"enabled": False},
            "quiet_schedule": {"enabled": False},
            "alerts": {"enabled": False},
            "polling_interval_seconds": 60,
            "history_db_path": str(db_file),
        }
    )
    cfg.raw_path = tmp_path / "config.json"
    cfg.save()

    t0 = datetime(2026, 10, 15, 12, 0, 0)
    app1 = SmartHomeApplication(cfg, refresh_on_init=False)
    try:
        dehum = VirtualDehumidifier(device_id="dh_bed", name="Bedroom Dehum", room="bedroom")
        dehum.turn_on()
        app1.registry.register(dehum)

        # Initialize filter at t0 and accumulate 5 minutes (300s) of ON runtime
        app1.reset_filter_life("dh_bed", now_ts=t0.timestamp())
        app1.evaluate_cycle(current_dt=t0 + timedelta(minutes=5))

        status1 = app1.get_filter_status("dh_bed", now_ts=(t0 + timedelta(days=60)).timestamp())
        assert status1["runtime_hours"] == 0.1
        assert status1["days_elapsed"] == 60.0
        assert status1["limiting_factor"] == "calendar"
        assert status1["remaining_percent"] == 50.0
        assert status1["status"] == "good"

        # Simulate heavy usage (850h in 60 days) -> usage pace dominates and hits due_soon
        app1.reset_filter_life(
            "dh_bed",
            now_ts=(t0 + timedelta(days=60)).timestamp(),
            installed_ts=t0.timestamp(),
            runtime_hours=850.0,
        )
        status2 = app1.get_filter_status("dh_bed", now_ts=(t0 + timedelta(days=60)).timestamp())
        assert status2["limiting_factor"] == "usage"
        assert status2["remaining_percent"] == 15.0
        assert status2["status"] == "due_soon"
    finally:
        app1.stop()

    # Verify filter state persists across application restart
    app2 = SmartHomeApplication(cfg, refresh_on_init=False)
    try:
        restored = app2.get_filter_status("dh_bed", now_ts=(t0 + timedelta(days=60)).timestamp())
        assert restored["runtime_hours"] == 850.0
        assert restored["status"] == "due_soon"
    finally:
        app2.stop()
