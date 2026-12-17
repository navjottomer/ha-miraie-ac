"""State shared by the MirAIe water heater and its push sensors."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from math import isfinite

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from miraie_ac import Device

from .const import DOMAIN

ENABLED = ("programmed", "heating", "ready")


def _temperature(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError("Invalid temperature")
    temperature = float(value)
    if not isfinite(temperature):
        raise ValueError("Invalid temperature")
    return temperature


def _timers(items: list) -> dict[int, dict]:
    result = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        slot, hour, minute = item.get("tid"), item.get("hh"), item.get("mm")
        if not all(type(v) is int for v in (slot, hour, minute)):
            continue
        if not 0 <= hour < 24 or not 0 <= minute < 60:
            continue
        result[slot] = {
            "time": f"{hour:02d}:{minute:02d}",
            "state": item.get("tstate"),
            "target_celsius": item.get("whtmp"),
            "mode": item.get("whmd"),
        }
    return result


@dataclass
class HeaterState:
    """WH reports water and set temperatures separately, including partial updates."""

    device: Device
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    online: bool = False
    power: str | None = None
    current: float | None = None
    target: float | None = None
    mode: str | None = None
    heating_state: str | None = None
    faults: list | None = None
    timers: dict[int, dict] = field(default_factory=dict)
    drafts: dict[str, dict] = field(default_factory=dict)
    on_draft_change: Callable[[], None] | None = None
    signal: int | None = None
    last_report: datetime | None = None
    last_command: str | None = None
    off_time: int | None = None

    def save_draft(self, slot: int, settings: dict) -> None:
        if self.drafts.get(str(slot)) == settings:
            return
        self.drafts[str(slot)] = settings
        if self.on_draft_change:
            self.on_draft_change()

    def update(self, data: dict) -> None:
        if not isinstance(data, dict) or data.get("ty", "WH") != "WH":
            return
        current = _temperature(data["watmp"]) if "watmp" in data else self.current
        target = _temperature(data["whtmp"]) if "whtmp" in data else self.target
        self.current, self.target = current, target
        if data.get("ps") in ("on", "off"):
            self.power = data["ps"]
        online = str(data.get("onlineStatus")).lower()
        if online in ("true", "false"):
            self.online = online == "true"
        if isinstance(data.get("whmd"), str):
            self.mode = data["whmd"]
        if isinstance(data.get("hstate"), str):
            self.heating_state = data["hstate"]
        if isinstance(data.get("whflt"), list):
            self.faults = data["whflt"]
        if isinstance(data.get("whtm"), list):
            for slot, reported in _timers(data["whtm"]).items():
                self.timers[slot] = reported
                if slot in (1, 2) and reported["state"] in ENABLED:
                    # Preserve the last active schedule even if disabling clears it.
                    self.save_draft(
                        slot, {k: v for k, v in reported.items() if k != "state"}
                    )
        if type(data.get("rssi")) is int:
            self.signal = data["rssi"]
        if type(data.get("offtime")) is int:
            self.off_time = data["offtime"]
        if isinstance(data.get("lcmd"), str):
            self.last_command = data["lcmd"]
        if str(data.get("ts", "")).isdigit() and len(str(data["ts"])) == 10:
            self.last_report = datetime.fromtimestamp(int(data["ts"]), UTC)
        self.device.refresh()


class HeaterEntity(Entity):
    """Associate all heater entities with the same device and push callback."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, heater: HeaterState, key: str = "") -> None:
        self.heater = heater
        device = heater.device
        self._attr_unique_id = f"{device.id}_{key}" if key else device.id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.id)},
            name=device.friendly_name,
            manufacturer=device.details.brand,
            model=device.details.model_number,
            sw_version=device.details.firmware_version,
        )

    @property
    def available(self) -> bool:
        return self.heater.online

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        device = self.heater.device
        device.register_callback(self.async_write_ha_state)
        self.async_on_remove(lambda: device.remove_callback(self.async_write_ha_state))
