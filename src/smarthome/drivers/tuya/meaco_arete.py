"""
Tuya LAN Driver for Meaco Arete Two dehumidifier.
Maps raw Tuya data points (DPs) to DehumidifierDevice traits.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import tinytuya

from smarthome.core.events import (
    CommandDispatchedEvent,
    DeviceStateChangedEvent,
    Event,
    EventBus,
    TelemetryEvent,
)
from smarthome.core.registry import DeviceRegistry
from smarthome.devices.climate import DehumidifierDevice
from smarthome.drivers.base import Driver
from smarthome.physics.psychrometrics import quantize_rh

logger = logging.getLogger("TuyaMeacoDriver")

# DP 19 is a status bitmap, one flag per bit.
STATUS_FLAG_NAMES: dict[int, str] = {
    1: "tankfull",
    2: "defrost",
    4: "E1",
    8: "E2",
    16: "L2",
    32: "L3",
    64: "L4",
    128: "wet",
}


def decode_status_flags(code: int) -> tuple[str, ...]:
    """Names of the status flags set in the DP 19 bitmap, lowest bit first."""
    return tuple(name for bit, name in STATUS_FLAG_NAMES.items() if code & bit)


class MeacoAreteTuyaDevice(DehumidifierDevice):
    """
    Concrete implementation of DehumidifierDevice for Meaco Arete Two.
    """

    DP_POWER = "1"
    DP_TARGET_HUMIDITY = "2"
    DP_MODE = "4"
    DP_CHILD_LOCK = "14"
    DP_CURRENT_HUMIDITY = "16"
    DP_OFF_TIMER = "17"
    DP_STATUS_FLAGS = "19"
    DP_ON_TIMER = "101"

    MODES = ["manual", "sleep", "laundry", "purify"]

    # Target humidity data point: min 35%, max 70%, step 5%.
    HUMIDITY_RANGE = (35, 70)
    HUMIDITY_STEP = 5

    def __init__(
        self,
        device_id: str,
        name: str,
        ip: str,
        local_key: str,
        room: str = "living_room",
        version: float = 3.5,
        event_bus: EventBus | None = None,
    ):
        super().__init__(
            device_id=device_id,
            name=name,
            room=room,
            manufacturer="Meaco",
            model="Arete Two",
        )
        self.ip = ip
        self.local_key = local_key
        self.version = version
        self.event_bus = event_bus

        self._lock = threading.RLock()
        self._is_online = False
        self._cached_dps: dict[str, Any] = {}

        self._client = tinytuya.OutletDevice(
            dev_id=device_id,
            address=ip,
            local_key=local_key,
            version=version,
        )
        self._client.set_version(version)
        self._client.set_socketPersistent(False)
        self._client.set_socketTimeout(5.0)

    # --- Device Lifecycle ---

    @property
    def is_online(self) -> bool:
        with self._lock:
            return self._is_online

    def refresh(self) -> bool:
        events: list[Event] = []
        ok = False
        with self._lock:
            try:
                status = self._client.status()
                if isinstance(status, dict) and "dps" in status:
                    new_dps = dict(status["dps"])
                    self._is_online = True
                    events = self._collect_changes(self._cached_dps, new_dps)
                    self._cached_dps = new_dps
                    ok = True
                else:
                    self._is_online = False
                    logger.warning(
                        "Device '%s' returned invalid status payload: %s", self.name, status
                    )
            except Exception as e:
                self._is_online = False
                logger.error("Error refreshing device '%s': %s", self.name, e)

        if self.event_bus:
            for ev in events:
                self.event_bus.publish(ev)
        return ok

    @property
    def raw_dps(self) -> dict[str, Any]:
        """Copy of the last raw data points read from the device."""
        with self._lock:
            return dict(self._cached_dps)

    def _collect_changes(self, old_dps: dict[str, Any], new_dps: dict[str, Any]) -> list[Event]:
        events: list[Event] = []
        if not self.event_bus:
            return events

        if old_dps:
            # Power change
            if old_dps.get(self.DP_POWER) != new_dps.get(self.DP_POWER):
                events.append(
                    DeviceStateChangedEvent(
                        device_id=self.id,
                        trait_name="OnOffTrait",
                        property_name="is_on",
                        old_value=old_dps.get(self.DP_POWER),
                        new_value=new_dps.get(self.DP_POWER),
                    )
                )

            # Mode change
            if old_dps.get(self.DP_MODE) != new_dps.get(self.DP_MODE):
                events.append(
                    DeviceStateChangedEvent(
                        device_id=self.id,
                        trait_name="ModeControlTrait",
                        property_name="current_mode",
                        old_value=old_dps.get(self.DP_MODE),
                        new_value=new_dps.get(self.DP_MODE),
                    )
                )

        # Humidity Telemetry
        cur_rh = new_dps.get(self.DP_CURRENT_HUMIDITY)
        if cur_rh is not None and cur_rh != old_dps.get(self.DP_CURRENT_HUMIDITY):
            events.append(
                TelemetryEvent(
                    device_id=self.id,
                    metric="relative_humidity",
                    value=float(cur_rh),
                    unit="%",
                )
            )
        return events

    def _dispatch_changes(self, old_dps: dict[str, Any], new_dps: dict[str, Any]) -> None:
        if not self.event_bus:
            return
        for ev in self._collect_changes(old_dps, new_dps):
            self.event_bus.publish(ev)

    # --- OnOffTrait ---

    @property
    def is_on(self) -> bool:
        with self._lock:
            return bool(self._cached_dps.get(self.DP_POWER, False))

    def turn_on(self) -> bool:
        # Meaco Arete Two firmware can fail to start the compressor when powered ON
        # directly while DP 4 is already 'sleep'. Exit sleep to 'manual' first.
        if self.current_mode == "sleep":
            if not self.set_mode("manual"):
                logger.warning(
                    "Device '%s' failed to exit sleep before turn_on; attempting power ON.",
                    self.name,
                )
            else:
                time.sleep(0.5)
        return self._send_command(self.DP_POWER, True, "turn_on")

    def turn_off(self) -> bool:
        return self._send_command(self.DP_POWER, False, "turn_off")

    # --- HumiditySensorTrait ---

    @property
    def humidity_percent(self) -> float | None:
        with self._lock:
            val = self._cached_dps.get(self.DP_CURRENT_HUMIDITY)
            return float(val) if val is not None else None

    # --- HumidityControlTrait ---

    @property
    def target_humidity_percent(self) -> int | None:
        with self._lock:
            val = self._cached_dps.get(self.DP_TARGET_HUMIDITY)
            return int(val) if val is not None else None

    @property
    def humidity_range(self) -> tuple[int, int]:
        return self.HUMIDITY_RANGE

    @property
    def humidity_step(self) -> int:
        return self.HUMIDITY_STEP

    def set_target_humidity(self, target_percent: int) -> bool:
        low, high = self.HUMIDITY_RANGE
        target = quantize_rh(int(target_percent), self.HUMIDITY_STEP, low, high)
        return self._send_command(self.DP_TARGET_HUMIDITY, target, "set_target_humidity")

    # --- ModeControlTrait ---

    @property
    def current_mode(self) -> str:
        with self._lock:
            return str(self._cached_dps.get(self.DP_MODE, "manual"))

    @property
    def supported_modes(self) -> list[str]:
        return list(self.MODES)

    def set_mode(self, mode: str) -> bool:
        mode_str = mode.lower()
        if mode_str not in self.MODES:
            raise ValueError(f"Mode '{mode}' not supported. Options: {self.MODES}")

        events: list[Event] = []
        with self._lock:
            # The Meaco Arete firmware requires a night mode exit toggle before accepting
            # a transition to another operational mode (physical double-press requirement).
            if self.current_mode == "sleep" and mode_str != "sleep":
                _, wake_ev = self._send_command_locked(self.DP_MODE, "sleep", "exit_sleep_wake")
                if wake_ev is not None:
                    events.append(wake_ev)
                time.sleep(0.5)

            success, mode_ev = self._send_command_locked(self.DP_MODE, mode_str, "set_mode")
            if mode_ev is not None:
                events.append(mode_ev)

        if self.event_bus:
            for ev in events:
                self.event_bus.publish(ev)
        return success

    # --- TankLevelTrait & StatusFlagsTrait ---

    @property
    def status_flags(self) -> tuple[str, ...]:
        """
        Names of the active DP 19 status flags.

        'wet' is set by the built-in humidity sensor reading above 70%. That
        sensor reads high on this unit and the flag is also set while the device
        is off, so 'wet' is informational only. 'defrost' is normal operation.
        """
        with self._lock:
            code = self._cached_dps.get(self.DP_STATUS_FLAGS, 0)
        try:
            return decode_status_flags(int(code or 0))
        except (TypeError, ValueError):
            return ()

    @property
    def is_tank_full(self) -> bool:
        return "tankfull" in self.status_flags

    # --- Socket Command Helper ---

    def _send_command_locked(self, dp: str, value: Any, cmd_name: str) -> tuple[bool, Event | None]:
        try:
            res = self._client.set_value(dp, value)
            success = res is not None and "Error" not in res
            if success:
                self._cached_dps[dp] = value
            ev: Event | None = None
            if self.event_bus:
                ev = CommandDispatchedEvent(
                    device_id=self.id,
                    command=cmd_name,
                    arguments={"dp": dp, "value": value},
                    success=success,
                )
            return success, ev
        except Exception as e:
            logger.error("Failed to send command %s to device '%s': %s", cmd_name, self.name, e)
            return False, None

    def _send_command(self, dp: str, value: Any, cmd_name: str) -> bool:
        with self._lock:
            success, ev = self._send_command_locked(dp, value, cmd_name)
        if self.event_bus and ev is not None:
            self.event_bus.publish(ev)
        return success


class TuyaDriver(Driver):
    """
    Driver managing discovery and lifecycle of Tuya LAN devices.
    """

    def __init__(self, devices_config: list[dict[str, Any]], refresh_on_setup: bool = True):
        super().__init__(name="TuyaLANDriver")
        self._configs = devices_config
        self._refresh_on_setup = refresh_on_setup
        self._devices: list[MeacoAreteTuyaDevice] = []

    def setup(self, registry: DeviceRegistry, event_bus: EventBus) -> bool:
        for cfg in self._configs:
            dev = MeacoAreteTuyaDevice(
                device_id=cfg["dev_id"],
                name=cfg.get("name", "Meaco Arete Two"),
                ip=cfg["ip"],
                local_key=cfg["local_key"],
                room=cfg.get("room", "living_room"),
                version=float(cfg.get("version", 3.5)),
                event_bus=event_bus,
            )
            if self._refresh_on_setup:
                dev.refresh()
            self._devices.append(dev)
            registry.register(dev)
        return True

    def teardown(self) -> None:
        self._devices.clear()
