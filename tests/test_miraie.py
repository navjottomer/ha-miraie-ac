"""Mixed-appliance regression tests using real miraie-ac handlers and HA entities."""

import asyncio
import json
from datetime import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from aiomqtt import Message
from homeassistant.components.water_heater import WaterHeaterEntityFeature
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from miraie_ac import Device, MirAIeBroker
from miraie_ac.home import Home

from custom_components import miraie
from custom_components.miraie import (
    binary_sensor,
    climate,
    number,
    select,
    sensor,
    switch,
    timers,
    water_heater,
)
from custom_components.miraie.hub import ApplianceBroker, ApplianceHub
from custom_components.miraie.time import TimerTime

AC = {
    "ty": "AC",
    "onlineStatus": "true",
    "ps": "on",
    "actmp": "23.0",
    "rmtmp": "25",
    "acfs": "auto",
    "acvs": 0,
    "achs": 0,
    "acdc": "on",
    "acmd": "cool",
    "acpm": "off",
    "acem": "off",
    "acec": "off",
}
WH = {
    "ty": "WH",
    "onlineStatus": "true",
    "ps": "off",
    "watmp": 29,
    "whtmp": 45,
    "whmd": "qheat",
    "hstate": "preserve",
    "whtm": [
        {
            "tid": 1,
            "tstate": "programmed",
            "hh": 8,
            "mm": 15,
            "whtmp": 45,
            "whmd": "qheat",
        },
        {"tid": 2, "tstate": "off", "hh": 19, "mm": 0, "whtmp": 42, "whmd": "qheat"},
    ],
    "whflt": [],
    "rssi": -53,
    "ts": "1700000000",
}


def message(topic, data):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return Message(topic, raw, qos=0, retain=True, mid=1, properties=None)


def device(broker, name, category):
    item = Device(
        name,
        name,
        name,
        f"{name}/control",
        f"{name}/status",
        f"{name}/connectionStatus",
        broker,
    )
    item.details = SimpleNamespace(
        category=category, model_number="test", brand="Panasonic", firmware_version="1"
    )
    return item


class TestMixedHome(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.broker = ApplianceBroker()
        self.hub = ApplianceHub()
        self.addAsyncCleanup(self.hub.close)
        self.hub._broker = self.broker
        self.hub.home = Home(
            "test",
            [
                device(self.broker, "tank", "WATERHEATER"),
                device(self.broker, "air", "AC"),
                device(self.broker, "other", "UNKNOWN"),
            ],
        )
        statuses = {"tank": WH, "air": AC, "other": {"ty": "UNKNOWN"}}

        async def read_status(name):
            return dict(statuses[name], deviceId=name)

        self.hub._get_device_status = read_status
        await self.hub.get_all_device_status()
        self.entry = SimpleNamespace(entry_id="test", async_on_unload=Mock())
        self.hass = SimpleNamespace(data={"miraie": {"test": self.hub}})
        self.heater = water_heater.MirAIeWaterHeater(self.hub.heaters[0])
        self.ac = climate.MirAIeClimate(self.hub.air_conditioners[0])

    async def test_original_crash(self):
        broker = MirAIeBroker()
        tank = device(broker, "tank", "WATERHEATER")
        tank.status = SimpleNamespace(is_online=True)
        with self.assertRaisesRegex(KeyError, "actmp"):
            broker.on_message(message("tank/status", WH))

    async def test_routing_and_energy(self):
        self.assertEqual(
            set(self.hub.get_device_topics()),
            {
                "air/status",
                "air/connectionStatus",
                "tank/status",
                "tank/connectionStatus",
            },
        )
        for platform, ids in (
            (climate, ["air"]),
            (switch, ["air", "tank_timer_1_enabled", "tank_timer_2_enabled"]),
            (water_heater, ["tank"]),
            (select, ["tank_control_mode", "tank_heating_mode"]),
        ):
            entities = []
            await platform.async_setup_entry(self.hass, self.entry, entities.extend)
            self.assertEqual([e.unique_id for e in entities], ids)
        add = Mock()
        with patch.object(sensor, "async_track_time_interval") as track:
            await sensor.async_setup_entry(self.hass, self.entry, add)
        self.entry.async_on_unload.assert_called_once_with(track.return_value)
        sensors = add.call_args.args[0]
        self.assertCountEqual([s.device.id for s in sensors], ["air", "tank"] * 3)
        self.assertEqual(len({s.unique_id for s in sensors}), 6)

    async def test_retained_heater_first_then_ac(self):
        send = self.broker.on_message
        send(message("tank/connectionStatus", {"onlineStatus": "true"}))
        send(message("tank/status", dict(WH, watmp=31, ps="on")))
        send(message("air/connectionStatus", {"onlineStatus": "true"}))
        send(message("air/status", dict(AC, actmp="24")))
        self.assertTrue(self.heater.available)
        self.assertEqual(self.heater.state, "electric")
        self.assertEqual(self.heater.current_temperature, 31)
        self.assertEqual(self.heater.target_temperature, 45)
        self.assertEqual(self.heater.extra_state_attributes["mode"], "qheat")
        self.assertEqual(self.ac.target_temperature, 24)
        self.assertEqual(self.ac.hvac_mode, "cool")
        send(message("tank/connectionStatus", {"onlineStatus": False}))
        self.assertFalse(self.heater.available)
        self.assertTrue(self.ac.available)

    async def test_bad_updates_then_valid_update(self):
        for payload in (b"broken", b"\xff", {}, None, [], WH, dict(AC, cnv=999)):
            self.broker.on_message(message("air/status", payload))
        self.broker.on_message(message("unknown/status", {}))
        self.assertEqual(self.ac.target_temperature, 23)
        self.broker.on_message(message("air/status", dict(AC, actmp="26")))
        self.assertEqual(self.ac.target_temperature, 26)

    async def test_partial_updates_preserve_last_valid_state(self):
        for bad in (None, "nan", "inf", True, [], {}):
            self.broker.on_message(message("tank/status", {"watmp": 99, "whtmp": bad}))
        self.broker.on_message(message("tank/status", AC))
        self.assertEqual(self.heater.current_temperature, 29)
        self.broker.on_message(message("tank/status", {"watmp": "32.5"}))
        self.assertEqual(self.heater.current_temperature, 32.5)
        self.assertEqual(self.heater.target_temperature, 45)
        self.assertEqual(self.heater.state, "off")

    async def test_power_targets_only_heater_and_waits_for_confirmation(self):
        self.broker.client = AsyncMock()
        self.assertEqual(
            self.heater.supported_features,
            WaterHeaterEntityFeature.ON_OFF
            | WaterHeaterEntityFeature.TARGET_TEMPERATURE,
        )
        await self.heater.async_turn_on()
        self.assertEqual(self.heater.state, "off")
        await self.heater.async_turn_off()
        calls = self.broker.client.publish.await_args_list
        self.assertEqual([c.args[0] for c in calls], ["tank/control"] * 2)
        self.assertEqual([json.loads(c.args[1])["ps"] for c in calls], ["on", "off"])

    async def test_energy_timeout_keeps_value(self):
        energy = sensor.MirAIeDailyEnergySensor(self.hub, self.heater.heater.device)
        energy._attr_native_value = 2
        energy.get_energy_consumption = AsyncMock(side_effect=TimeoutError)
        await energy.async_update()
        self.assertEqual(energy.native_value, 2)

    async def test_unload_stops_listener(self):
        task = asyncio.create_task(asyncio.sleep(100))
        self.hub.background_tasks.add(task)
        self.hass.config_entries = AsyncMock()
        self.hass.config_entries.async_unload_platforms.return_value = True
        self.assertTrue(await miraie.async_unload_entry(self.hass, self.entry))
        self.assertTrue(task.cancelled())
        self.assertTrue(self.hub.http.closed)
        self.assertNotIn("test", self.hass.data["miraie"])

    async def test_failed_setup_closes_session(self):
        self.entry.data = {"username": "test", "password": "test"}
        self.hass.data.clear()
        with patch.object(miraie, "ApplianceHub", return_value=self.hub):
            self.hub.init = AsyncMock(side_effect=TimeoutError)
            with self.assertRaises(ConfigEntryNotReady):
                await miraie.async_setup_entry(self.hass, self.entry)
        self.assertTrue(self.hub.http.closed)

    def use_confirming_broker(self):
        schedules = [dict(t) for t in WH["whtm"]]

        async def publish(topic, raw):
            self.assertEqual(topic, "tank/control")
            data = json.loads(raw)
            self.assertEqual(set(data), {"ki", "cnt", "sid", "whtm"})
            (timer,) = data["whtm"]
            schedules[timer["tid"] - 1] = timer
            self.broker.on_message(message("tank/status", {"whtm": schedules}))

        self.broker.client = AsyncMock()
        self.broker.client.publish.side_effect = publish
        return schedules

    async def test_timer_edits_are_scoped_and_serialized(self):
        schedules = self.use_confirming_broker()
        heater = self.heater.heater
        target = number.TimerTarget(heater, 1, "target")
        clock = TimerTime(heater, 1, "time")
        await asyncio.gather(
            target.async_set_native_value(41), clock.async_set_value(time(9, 5))
        )
        self.assertEqual(target.native_value, 41)
        self.assertEqual(clock.native_value, time(9, 5))
        self.assertEqual(schedules[1], WH["whtm"][1])
        self.assertEqual(schedules[0]["whmd"], "qheat")
        self.assertEqual(schedules[0]["tstate"], "programmed")
        await target.async_set_native_value(43.0)
        self.assertEqual(target.native_value, 43)
        # Changing the schedule does not fake a new current target.
        self.assertEqual(self.heater.target_temperature, 45)

    async def test_enable_and_disable_pm_timer(self):
        schedules = self.use_confirming_broker()
        pm = switch.TimerSwitch(self.heater.heater, 2, "enabled")
        self.assertFalse(pm.is_on)
        await pm.async_turn_on()
        self.assertTrue(pm.is_on)
        self.broker.on_message(
            message(
                "tank/status",
                {"whtm": [schedules[0], dict(schedules[1], tstate="heating")]},
            )
        )
        self.assertTrue(pm.is_on)
        await pm.async_turn_off()
        self.assertFalse(pm.is_on)
        self.assertEqual(schedules, WH["whtm"])

    async def test_invalid_setpoints_and_times_never_publish(self):
        self.broker.client = AsyncMock()
        for value in (-1, 29, 43.5, 76, float("nan"), True):
            with self.assertRaises(ServiceValidationError):
                await self.heater.async_set_temperature(temperature=value)
        for slot, value in [(1, time(12)), (2, time(11, 59)), (2, time(20, 0, 30))]:
            with self.assertRaises(ServiceValidationError):
                await timers.set_timer(self.heater.heater, slot, at=value)
        self.broker.client.publish.assert_not_awaited()

    async def test_missing_confirmation(self):
        self.broker.client = AsyncMock()
        heater = self.heater.heater
        timeout = asyncio.timeout(0.01)
        with (
            patch.object(timers.asyncio, "timeout", return_value=timeout),
            self.assertRaisesRegex(HomeAssistantError, "did not confirm"),
        ):
            await timers.set_timer(heater, 1, target=46)
        self.assertEqual(heater.timers[1]["target_celsius"], 45)
        self.assertFalse(heater.device._callbacks)

    async def test_heating_faults_and_timer_readings(self):
        tank = self.heater.heater
        heat = binary_sensor.Heating(tank, "heating")
        fault = binary_sensor.Fault(tank, "fault")
        self.assertFalse(fault.is_on)
        self.assertFalse(heat.is_on)
        self.broker.on_message(
            message("tank/status", {"hstate": "heating", "ps": "on", "whflt": ["F1"]})
        )
        self.assertTrue(heat.is_on)
        self.assertTrue(fault.is_on)
        self.assertEqual(fault.extra_state_attributes["faults"], ["F1"])
        sensors = {s.unique_id: s for s in sensor.heater_sensors(tank)}
        self.assertEqual(sensors["tank_signal"].native_value, -53)
        self.assertEqual(sensors["tank_timer_1"].native_value, "programmed")
        self.assertEqual(
            sensors["tank_timer_2"].extra_state_attributes["time"], "19:00"
        )
        self.assertEqual(
            sensors["tank_last_report"].native_value.timestamp(), 1700000000
        )

    async def test_single_slot_report_preserves_other_timer(self):
        tank = self.heater.heater
        before = tank.timers[2].copy()
        tank.update({"whtm": [dict(WH["whtm"][0], whtmp=38)]})
        self.assertEqual(tank.timers[1]["target_celsius"], 38)
        self.assertEqual(tank.timers[2], before)

    async def test_direct_temperature_independent_of_both_schedules(self):
        tank = self.heater.heater
        self.broker.client = AsyncMock()

        async def publish(topic, raw):
            self.assertEqual(topic, "tank/control")
            payload = json.loads(raw)
            self.assertEqual(set(payload), {"ki", "cnt", "sid", "whtmp"})
            self.broker.on_message(message("tank/status", {"whtmp": payload["whtmp"]}))

        self.broker.client.publish.side_effect = publish
        for requested in (42, 43, 44):
            tank.update({"whtm": [dict(t, tstate="off") for t in WH["whtm"]]})
            before = tank.timers.copy()
            await self.heater.async_set_temperature(temperature=float(requested))
            self.assertEqual(self.heater.target_temperature, requested)
            self.assertEqual(tank.timers, before)
            self.assertFalse(tank.device._callbacks)
        await self.heater.async_set_temperature(temperature=44)
        self.assertEqual(self.broker.client.publish.await_count, 3)
        self.assertEqual(self.heater.state, "off")

    async def test_wrong_reports_cannot_confirm_direct_temperature(self):
        self.broker.client = AsyncMock()
        tank = self.heater.heater

        tank.update({"whtm": [dict(WH["whtm"][0], tstate="off")]})

        async def unrelated(*args):
            tank.update({"watmp": 42, "whtm": [dict(WH["whtm"][0], whtmp=42)]})

        self.broker.client.publish.side_effect = unrelated
        with (
            patch.object(timers.asyncio, "timeout", return_value=asyncio.timeout(0.02)),
            self.assertRaisesRegex(HomeAssistantError, "confirm the temperature"),
        ):
            await self.heater.async_set_temperature(temperature=42)
        self.assertEqual(tank.target, 45)
        self.assertFalse(tank.device._callbacks)
        self.broker.client.publish.assert_awaited_once()

    async def test_offline_and_fault_block_direct_writes(self):
        self.broker.client = AsyncMock()
        for report in ({"whflt": ["F1"]}, {"whflt": [], "onlineStatus": False}):
            self.heater.heater.update(report)
            with self.assertRaises(HomeAssistantError):
                await self.heater.async_set_temperature(temperature=39)
        self.broker.client.publish.assert_not_awaited()

    async def test_cleared_timer_can_be_rebuilt_safely(self):
        tank = self.heater.heater
        tank.drafts.clear()
        empty = dict(WH["whtm"][0], hh=0, mm=0, whtmp=0, tstate="off")
        tank.update({"whtm": [empty]})
        clock = TimerTime(tank, 1, "time")
        target = number.TimerTarget(tank, 1, "target")
        am = switch.TimerSwitch(tank, 1, "enabled")
        self.assertIsNone(clock.native_value)
        self.assertIsNone(target.native_value)
        schedules = self.use_confirming_broker()
        await target.async_set_native_value(45)
        self.assertTrue(target.extra_state_attributes["saved_locally"])
        with self.assertRaises(ServiceValidationError):
            await am.async_turn_on()
        await clock.async_set_value(time(9, 35))
        tank.update({"whtm": [empty]})
        self.assertEqual(clock.native_value, time(9, 35))
        self.assertEqual(target.native_value, 45)
        self.assertFalse(am.is_on)
        self.broker.client.publish.assert_not_awaited()
        await am.async_turn_on()
        self.assertEqual(schedules[0], dict(WH["whtm"][0], hh=9, mm=35))
        self.assertTrue(am.is_on)
        self.assertFalse(target.extra_state_attributes["saved_locally"])

    async def test_disable_accepts_zero_reply_preserving_last_schedule(self):
        tank = self.heater.heater
        self.broker.client = AsyncMock()

        async def zero(topic, raw):
            self.assertEqual(json.loads(raw)["whtm"][0]["tstate"], "off")
            tank.update(
                {"whtm": [dict(WH["whtm"][0], tstate="off", whtmp=0, hh=0, mm=0)]}
            )

        self.broker.client.publish.side_effect = zero
        await timers.set_timer(tank, 1, enabled=False)
        self.assertEqual(tank.timers[1]["target_celsius"], 0)
        self.assertEqual(timers.timer_settings(tank, 1)["target_celsius"], 45)
        self.assertEqual(timers.timer_settings(tank, 1)["time"], "08:15")
        await timers.set_timer(tank, 1, target=40)
        self.assertEqual(timers.timer_settings(tank, 1)["target_celsius"], 40)
        self.broker.client.publish.assert_awaited_once()

    async def test_disabled_pm_edit_does_not_send_or_touch_am(self):
        tank = self.heater.heater
        self.broker.client = AsyncMock()
        before = tank.timers.copy()
        await timers.set_timer(tank, 2, target=41)
        await timers.set_timer(tank, 2, at=time(20, 5))
        self.assertEqual(tank.timers, before)
        self.assertEqual(
            timers.timer_settings(tank, 2),
            dict(before[2], time="20:05", target_celsius=41),
        )
        self.broker.client.publish.assert_not_awaited()

    async def test_manual_disables_active_timer_preserves_draft_and_restores_only_am(
        self,
    ):
        tank = self.heater.heater
        am = dict(WH["whtm"][0], tstate="ready", hh=9, mm=35)
        pm = dict(WH["whtm"][1], whtmp=75)
        tank.update({"ps": "on", "whtm": [am, pm]})
        control = select.ControlMode(tank, "control_mode")
        mode = select.HeatingMode(tank, "heating_mode")
        self.assertEqual(control.current_option, "Scheduled AM")
        self.assertEqual(mode.current_option, "Quick Heat")
        self.broker.client = AsyncMock()
        commands = []

        async def publish(topic, raw):
            self.assertEqual(topic, "tank/control")
            fields = json.loads(raw)
            for key in ("ki", "cnt", "sid"):
                fields.pop(key)
            commands.append(fields)
            if "whtm" in fields and fields["whtm"][0]["tstate"] == "off":
                tank.update({"whtm": [dict(am, tstate="off", hh=0, mm=0, whtmp=0)]})
            else:
                tank.update(fields)

        self.broker.client.publish.side_effect = publish
        await control.async_select_option("Manual")
        self.assertEqual(control.current_option, "Manual")
        self.assertEqual(timers.timer_settings(tank, 1)["time"], "09:35")
        await self.heater.async_set_temperature(temperature=49)
        for option in ("Eco", "Regular", "Quick Heat"):
            await mode.async_select_option(option)
            self.assertEqual(mode.current_option, option)
        await mode.async_select_option("Quick Heat")
        await control.async_select_option("Scheduled AM")
        self.assertEqual(control.current_option, "Scheduled AM")
        self.assertEqual(
            commands,
            [
                {"whtm": [dict(am, tstate="off")]},
                {"whtmp": 49},
                {"whmd": "eco"},
                {"whmd": "regular"},
                {"whmd": "qheat"},
                {"whtm": [dict(am, tstate="programmed")]},
            ],
        )
        self.assertEqual(tank.timers[2]["state"], "off")
        self.assertEqual(tank.timers[2]["target_celsius"], 75)

    async def test_schedule_selection_changes_only_requested_slots(self):
        tank = self.heater.heater
        control = select.ControlMode(tank, "control_mode")
        schedules = self.use_confirming_broker()
        for label, flags in [
            ("Scheduled AM + PM", [True, True]),
            ("Manual", [False, False]),
            ("Scheduled PM", [False, True]),
            ("Scheduled AM", [True, False]),
        ]:
            await asyncio.wait_for(control.async_select_option(label), 1)
            self.assertEqual([t["tstate"] == "programmed" for t in schedules], flags)
            self.assertEqual(control.current_option, label)
        self.assertEqual(schedules, WH["whtm"])
        await control.async_select_option("Scheduled AM")
        self.assertEqual(self.broker.client.publish.await_count, 6)

    async def test_active_timer_prompts_manual_without_device_write(self):
        self.broker.client = AsyncMock()
        tank = self.heater.heater
        for status in ("heating", "ready", "programmed"):
            tank.update({"whtm": [dict(WH["whtm"][0], tstate=status)]})
            with self.assertRaisesRegex(ServiceValidationError, "Select Manual"):
                await self.heater.async_set_temperature(temperature=49)
            with self.assertRaisesRegex(ServiceValidationError, "Select Manual"):
                await timers.set_heating_mode(tank, "Eco")
        self.broker.client.publish.assert_not_awaited()

    async def test_invalid_or_missing_schedule_never_switches_off_working_slot(self):
        self.broker.client = AsyncMock()
        tank = self.heater.heater
        tank.update({"whtm": [dict(WH["whtm"][1], hh=0, whtmp=0)]})
        with self.assertRaises(ServiceValidationError):
            await timers.set_schedule(tank, (2,))
        del tank.timers[2]
        self.assertIsNone(select.ControlMode(tank, "control_mode").current_option)
        with self.assertRaises(HomeAssistantError):
            await timers.set_schedule(tank, ())
        with self.assertRaises(HomeAssistantError):
            await timers.set_heating_mode(tank, "Regular")
        with self.assertRaises(ServiceValidationError):
            await timers.set_heating_mode(tank, "Power")
        self.broker.client.publish.assert_not_awaited()

    async def test_manual_timeout_stops_before_other_commands(self):
        self.broker.client = AsyncMock()
        tank = self.heater.heater
        with (
            patch.object(timers.asyncio, "timeout", return_value=asyncio.timeout(0.02)),
            self.assertRaisesRegex(HomeAssistantError, "confirm the timer"),
        ):
            await timers.set_schedule(tank, (2,))
        self.assertEqual(timers.enabled_slots(tank), (1,))
        self.broker.client.publish.assert_awaited_once()
        self.assertFalse(tank.device._callbacks)

    async def test_mode_requires_confirmation(self):
        tank = self.heater.heater
        tank.update({"whtm": [dict(WH["whtm"][0], tstate="off")]})
        self.broker.client = AsyncMock()

        async def ack(topic, raw):
            tank.update({"lcmd": "whmd", "whmd": "qheat"})

        self.broker.client.publish.side_effect = ack
        with (
            patch.object(timers.asyncio, "timeout", return_value=asyncio.timeout(0.02)),
            self.assertRaisesRegex(HomeAssistantError, "confirm the heating mode"),
        ):
            await timers.set_heating_mode(tank, "Eco")
        self.assertEqual(tank.mode, "qheat")
        self.assertFalse(tank.device._callbacks)
