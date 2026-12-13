"""Select the correct status handler before the first MQTT subscription."""

import asyncio

from aiomqtt import Message
from miraie_ac import Device, MirAIeBroker, MirAIeHub

from .heater import HeaterState
from .logger import LOGGER


class ApplianceBroker(MirAIeBroker):
    """Handle bad updates at the message boundary, outside the reconnect loop."""

    def on_message(self, message: Message) -> None:
        if message.topic.value not in self.status_callbacks:
            return
        try:
            super().on_message(message)
        except (KeyError, TypeError, ValueError, OverflowError) as err:
            # A retained partial status can otherwise crash every new connection.
            # Topics and payloads contain device identifiers.
            LOGGER.debug("Skipping invalid MirAIe update (%s)", type(err).__name__)


class ApplianceHub(MirAIeHub):
    """Use the library's AC parser only for ACs. Keep shared energy reporting."""

    async def get_all_device_status(self):
        statuses = await super().get_all_device_status()
        by_id = {status["deviceId"]: status for status in statuses}
        self.air_conditioners: list[Device] = []
        self.heaters: list[HeaterState] = []
        supported = []
        for device in self.home.devices:
            status = by_id[device.id]
            kind = status.get("ty") or device.details.category
            if kind == "AC":
                self.air_conditioners.append(device)
            elif kind in ("WH", "WATERHEATER"):
                heater = HeaterState(device)
                self.heaters.append(heater)
                self.broker.register_device_callback(device.status_topic, heater.update)
                self.broker.register_device_callback(
                    device.connection_status_topic, heater.update
                )
                try:
                    heater.update(status)
                except (ValueError, TypeError, OverflowError):
                    LOGGER.debug("Waiting for a valid water heater update")
            else:
                self.broker.remove_device_callback(device.status_topic)
                self.broker.remove_device_callback(device.connection_status_topic)
                continue
            supported.append(device)
        # MirAIeHub.init builds its subscriptions from this list after discovery.
        self.home.devices = supported
        return statuses

    async def close(self) -> None:
        """Stop the library's listener before closing its token renewal session."""
        tasks = tuple(self.background_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.http.close()
