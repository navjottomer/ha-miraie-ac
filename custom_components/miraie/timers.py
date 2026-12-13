"""WH-101 timer controls. Send only the selected timer, preserving its other fields."""

import asyncio
import json
from datetime import time

from aiomqtt import MqttError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .heater import HeaterEntity, HeaterState

MIN_TEMP = 30
MAX_TEMP = 75
SLOTS = {1: "AM", 2: "PM"}
ACTIVE = ("heating", "ready")
ENABLED = ("programmed", *ACTIVE)


def selected_timer(heater: HeaterState) -> int:
    """A general target change must never guess between two schedules."""
    active = [t for t in SLOTS if heater.timers.get(t, {}).get("state") in ACTIVE]
    if not active:
        active = [
            t for t in SLOTS if heater.timers.get(t, {}).get("state") == "programmed"
        ]
    if len(active) != 1:
        raise ServiceValidationError("Select the AM or PM timer target explicitly")
    return active[0]


async def set_timer(
    heater: HeaterState, slot: int, *, target=None, at=None, enabled=None
):
    """Serialize edits and wait for a matching device report before allowing another."""
    async with heater.write_lock:
        existing = heater.timers.get(slot)
        if not heater.online or not existing or slot not in SLOTS:
            raise HomeAssistantError("Water heater timer is unavailable")
        if existing["state"] not in (*ENABLED, "off"):
            raise ServiceValidationError("Unknown timer state")
        if enabled is None:
            enabled = existing["state"] in ENABLED
        if at is None:
            at = time.fromisoformat(existing["time"])
        if at.second or at.microsecond or (at.hour < 12) != (slot == 1):
            raise ServiceValidationError(
                "Choose a whole minute in the selected AM or PM period"
            )
        if target is None:
            target = existing["target_celsius"]
        if (
            isinstance(target, bool)
            or not isinstance(target, (float, int))
            or not (MIN_TEMP <= target <= MAX_TEMP and target == int(target))
        ):
            raise ServiceValidationError(
                f"Choose a whole temperature from {MIN_TEMP} to {MAX_TEMP} °C"
            )
        if not isinstance(existing["mode"], str) or not existing["mode"]:
            raise ServiceValidationError("Timer mode has not been reported")
        timer = {
            "tid": slot,
            "tstate": "programmed" if enabled else "off",
            "hh": at.hour,
            "mm": at.minute,
            "whtmp": int(target),
            "whmd": existing["mode"],
        }

        def confirmed():
            current = heater.timers.get(slot, {})
            return (
                current.get("time") == at.strftime("%H:%M")
                and current.get("target_celsius") == target
                and current.get("mode") == timer["whmd"]
                and current.get("state") in (ENABLED if enabled else ("off",))
            )

        if confirmed():
            return
        device = heater.device
        broker = device.broker
        payload = broker.build_base_payload()
        payload["whtm"] = [timer]
        received = asyncio.Event()

        def on_report():
            if confirmed():
                received.set()

        device.register_callback(on_report)
        try:
            async with asyncio.timeout(15):
                await broker.client.publish(device.control_topic, json.dumps(payload))
                await received.wait()
        except TimeoutError as exc:
            raise HomeAssistantError(
                "The water heater did not confirm the timer change"
            ) from exc
        except (MqttError, AttributeError) as exc:
            raise HomeAssistantError("MirAIe is disconnected") from exc
        finally:
            device.remove_callback(on_report)


class TimerEntity(HeaterEntity):
    """Common naming and availability for timer settings."""

    def __init__(self, heater, slot, key):
        super().__init__(heater, f"timer_{slot}_{key}")
        self.slot = slot
        self._attr_name = f"{SLOTS[slot]} timer {key}"

    @property
    def timer(self):
        return self.heater.timers.get(self.slot, {})

    @property
    def available(self):
        return super().available and self.timer.get("state") in (*ENABLED, "off")
