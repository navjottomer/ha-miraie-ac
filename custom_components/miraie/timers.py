"""Independent WH-101 setpoint and schedule controls."""

import asyncio
import json
from datetime import time

from aiomqtt import MqttError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .heater import ENABLED, HeaterEntity, HeaterState

MIN_TEMP = 30
MAX_TEMP = 75
SLOTS = {1: "AM", 2: "PM"}
HEATING_MODES = {"Eco": "eco", "Regular": "regular", "Quick Heat": "qheat"}


def valid_target(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (float, int))
        and MIN_TEMP <= value <= MAX_TEMP
        and value == int(value)
    )


def validate_target(value):
    if not valid_target(value):
        raise ServiceValidationError(
            f"Choose a whole temperature from {MIN_TEMP} to {MAX_TEMP} °C"
        )
    return int(value)


def validate_time(slot, at):
    if (
        not isinstance(at, time)
        or at.second
        or at.microsecond
        or (at.hour < 12) != (slot == 1)
    ):
        raise ServiceValidationError(
            "Choose a whole minute in the selected AM or PM period"
        )
    return at.strftime("%H:%M")


async def _send(heater, fields, confirmed, label):
    """Only a matching device report completes a write. Caller holds write_lock."""
    device = heater.device
    broker = device.broker
    payload = broker.build_base_payload()
    payload.update(fields)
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
            f"The water heater did not confirm the {label} change"
        ) from exc
    except (MqttError, AttributeError) as exc:
        raise HomeAssistantError("MirAIe is disconnected") from exc
    finally:
        device.remove_callback(on_report)


def enabled_slots(heater):
    """Unknown or missing reports must not be interpreted as Manual."""
    states = {slot: heater.timers.get(slot, {}).get("state") for slot in SLOTS}
    if any(state not in (*ENABLED, "off") for state in states.values()):
        return None
    return tuple(slot for slot, state in states.items() if state in ENABLED)


def _check_manual(heater):
    if not heater.online:
        raise HomeAssistantError("Water heater is offline")
    if heater.faults:
        raise HomeAssistantError("Water heater reports a fault")
    slots = enabled_slots(heater)
    if slots is None:
        raise HomeAssistantError("Waiting for both water heater timers to report")
    if slots:
        names = " and ".join(SLOTS[slot] for slot in slots)
        raise ServiceValidationError(
            f"{names} schedule enabled. Select Manual under Control mode first. "
            "The saved timer settings will be kept."
        )


async def set_temperature(heater: HeaterState, value):
    """Change the live setpoint without modifying the schedule or power."""
    target = validate_target(value)
    async with heater.write_lock:
        if heater.target == target and heater.online:
            return
        _check_manual(heater)
        await _send(
            heater, {"whtmp": target}, lambda: heater.target == target, "temperature"
        )


async def set_heating_mode(heater: HeaterState, option: str):
    if option not in HEATING_MODES:
        raise ServiceValidationError("Choose Eco, Regular or Quick Heat")
    mode = HEATING_MODES[option]
    async with heater.write_lock:
        if heater.mode == mode and heater.online:
            return
        _check_manual(heater)
        await _send(heater, {"whmd": mode}, lambda: heater.mode == mode, "heating mode")


def timer_settings(heater, slot):
    """Overlay saved settings only while off. Keep raw reports for confirmation."""
    reported = heater.timers.get(slot, {})
    if reported.get("state") != "off":
        return reported
    result = dict(reported)
    if not valid_target(result.get("target_celsius")):
        # WH-101 may return midnight and zero when it clears a slot.
        result.update(time=None, target_celsius=None)
    result.update(heater.drafts.get(str(slot), {}))
    return result


async def set_timer(
    heater: HeaterState, slot: int, *, target=None, at=None, enabled=None
):
    """Stage edits to disabled timers locally until explicitly enabled."""
    async with heater.write_lock:
        await _set_timer_locked(heater, slot, target=target, at=at, enabled=enabled)


def _validated_settings(slot, settings):
    if settings["time"] is None or settings["target_celsius"] is None:
        raise ServiceValidationError(
            "Set both the timer time and temperature before enabling it"
        )
    at = time.fromisoformat(settings["time"])
    validate_time(slot, at)
    target = validate_target(settings["target_celsius"])
    if not isinstance(settings["mode"], str) or not settings["mode"]:
        raise ServiceValidationError("Timer mode has not been reported")
    return at, target


async def set_schedule(heater: HeaterState, desired: tuple[int, ...]):
    """Preflight every change, then confirm each slot before continuing."""
    async with heater.write_lock:
        current = enabled_slots(heater)
        if not heater.online or current is None:
            raise HomeAssistantError("Waiting for both water heater timers to report")
        if any(slot not in SLOTS for slot in desired):
            raise ServiceValidationError("Invalid water heater timer")
        disable = [slot for slot in current if slot not in desired]
        enable = [slot for slot in desired if slot not in current]
        if enable and heater.faults:
            raise HomeAssistantError("Water heater reports a fault")
        for slot in disable + enable:
            _validated_settings(slot, timer_settings(heater, slot))
        for slot in disable + enable:
            await _set_timer_locked(heater, slot, enabled=slot in desired)
        if enabled_slots(heater) != desired:
            raise HomeAssistantError(
                "Timer states changed during the request. Check both timers."
            )


async def _set_timer_locked(heater, slot, *, target=None, at=None, enabled=None):
    """Caller holds write_lock across all steps of a schedule change."""
    existing = timer_settings(heater, slot)
    if not heater.online or not existing or slot not in SLOTS:
        raise HomeAssistantError("Water heater timer is unavailable")
    state = existing["state"]
    if state not in (*ENABLED, "off"):
        raise ServiceValidationError("Unknown timer state")
    settings = {key: existing.get(key) for key in ("time", "target_celsius", "mode")}
    if at is not None:
        settings["time"] = validate_time(slot, at)
    if target is not None:
        settings["target_celsius"] = validate_target(target)

    if state == "off" and enabled is not True:
        if enabled is not False:
            heater.save_draft(slot, settings)
            heater.device.refresh()
        return

    turning_off = enabled is False
    if heater.faults and not turning_off:
        raise HomeAssistantError("Water heater reports a fault")
    at, target = _validated_settings(slot, settings)

    def confirmed():
        current = heater.timers.get(slot, {})
        if turning_off:
            # Some firmware zeros the time and temperature on disable.
            return current.get("state") == "off"
        return current.get("state") in ENABLED and all(
            current.get(k) == v for k, v in settings.items()
        )

    if confirmed():
        return
    timer = {
        "tid": slot,
        "tstate": "off" if turning_off else "programmed",
        "hh": at.hour,
        "mm": at.minute,
        "whtmp": target,
        "whmd": settings["mode"],
    }
    await _send(heater, {"whtm": [timer]}, confirmed, "timer")


class TimerEntity(HeaterEntity):
    """Common naming and availability for timer settings."""

    def __init__(self, heater, slot, key):
        super().__init__(heater, f"timer_{slot}_{key}")
        self.slot = slot
        self._attr_name = f"{SLOTS[slot]} timer {key}"

    @property
    def timer(self):
        return timer_settings(self.heater, self.slot)

    @property
    def extra_state_attributes(self):
        return {
            "saved_locally": self.timer.get("state") == "off"
            and str(self.slot) in self.heater.drafts
        }

    @property
    def available(self):
        return super().available and self.timer.get("state") in (*ENABLED, "off")
