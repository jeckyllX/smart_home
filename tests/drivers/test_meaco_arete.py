"""
Unit tests for the Meaco Arete Two Tuya driver.

These exercise the pure status-flag decoding and the reported humidity range and
step; they do not connect to a device.
"""

from smarthome.drivers.tuya.meaco_arete import MeacoAreteTuyaDevice, decode_status_flags


def _device() -> MeacoAreteTuyaDevice:
    return MeacoAreteTuyaDevice(
        device_id="dev_1",
        name="Test Unit",
        ip="192.0.2.1",
        local_key="1234567890123456",
    )


def test_decode_status_flags_bit_map():
    assert decode_status_flags(0) == ()
    assert decode_status_flags(1) == ("tankfull",)
    assert decode_status_flags(2) == ("defrost",)
    assert decode_status_flags(128) == ("wet",)
    assert decode_status_flags(3) == ("tankfull", "defrost")
    assert decode_status_flags(1 | 4) == ("tankfull", "E1")


def test_wet_flag_is_not_tank_full():
    # DP 19 = 128 reports 'wet', which is the built-in sensor reading above 70%.
    dev = _device()
    dev._cached_dps["19"] = 128
    assert dev.status_flags == ("wet",)
    assert dev.is_tank_full is False

    dev._cached_dps["19"] = 1
    assert dev.status_flags == ("tankfull",)
    assert dev.is_tank_full is True


def test_humidity_range_and_step():
    dev = _device()
    assert dev.humidity_range == (35, 70)
    assert dev.humidity_step == 5


def test_missing_status_dp_is_empty():
    dev = _device()
    assert dev.status_flags == ()


def test_initial_refresh_does_not_emit_state_changed_events():
    from smarthome.core.events import DeviceStateChangedEvent, EventBus

    bus = EventBus()
    state_events: list[DeviceStateChangedEvent] = []
    bus.subscribe(DeviceStateChangedEvent, state_events.append)

    dev = MeacoAreteTuyaDevice(
        device_id="dev_1",
        name="Test Unit",
        ip="192.0.2.1",
        local_key="1234567890123456",
        event_bus=bus,
    )

    # Initial population from empty cache should not emit state-change events
    dev._dispatch_changes({}, {"1": False, "4": "manual", "16": 55})
    assert len(state_events) == 0

    # Subsequent change from populated cache emits DeviceStateChangedEvent
    dev._dispatch_changes({"1": False, "4": "manual"}, {"1": True, "4": "manual"})
    assert len(state_events) == 1
    assert state_events[0].property_name == "is_on"
    assert state_events[0].new_value is True


def test_set_mode_exiting_sleep_and_events_outside_lock():
    from unittest.mock import MagicMock, patch

    from smarthome.core.events import CommandDispatchedEvent, EventBus

    dev = MeacoAreteTuyaDevice(
        device_id="dev_1",
        name="Test Unit",
        ip="192.0.2.1",
        local_key="1234567890123456",
    )
    dev._cached_dps = {"1": True, "4": "sleep"}
    dev._client.set_value = MagicMock(return_value={"Payload": "ok"})

    received: list[str] = []

    def on_event(ev: CommandDispatchedEvent) -> None:
        assert dev._lock._is_owned() is False
        received.append(ev.command)

    bus = EventBus()
    bus.subscribe(CommandDispatchedEvent, on_event)
    dev.event_bus = bus

    with patch("time.sleep"):
        assert dev.set_mode("manual") is True

    assert received == ["exit_sleep_wake", "set_mode"]
    assert dev.current_mode == "manual"


def test_turn_on_exits_sleep_before_power_on():
    from unittest.mock import MagicMock, patch

    from smarthome.core.events import CommandDispatchedEvent, EventBus

    dev = MeacoAreteTuyaDevice(
        device_id="dev_1",
        name="Test Unit",
        ip="192.0.2.1",
        local_key="1234567890123456",
    )
    dev._cached_dps = {"1": False, "4": "sleep"}
    dev._client.set_value = MagicMock(return_value={"Payload": "ok"})

    received: list[str] = []
    bus = EventBus()
    bus.subscribe(CommandDispatchedEvent, lambda ev: received.append(ev.command))
    dev.event_bus = bus

    with patch("time.sleep"):
        assert dev.turn_on() is True

    assert received == ["exit_sleep_wake", "set_mode", "turn_on"]
    assert dev.current_mode == "manual"
    assert dev.is_on is True
