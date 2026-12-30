"""Base commune des entités : un appareil par personne."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import slugify

from .const import DOMAIN, VERSION
from .manager import Recipient


class RecipientEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    platform_name: str

    def __init__(self, recipient: Recipient, key: str, suffix: str) -> None:
        self.recipient = recipient
        self.entity_id = f"{self.platform_name}.notif_frigate_{slugify(recipient.name)}{suffix}"
        self._attr_translation_key = key
        self._attr_unique_id = f"{recipient.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, recipient.id)}, name=f"Notifications Frigate {recipient.name}",
            entry_type=DeviceEntryType.SERVICE, sw_version=VERSION,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.recipient.manager.async_listen(self.async_write_ha_state))
