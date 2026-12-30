"""Notification d'essai."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NotifConfigEntry
from .entity import RecipientEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: NotifConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    for key, recipient in entry.runtime_data.recipients.items():
        async_add_entities([TestButton(recipient, "test", "_essai")], config_subentry_id=key)


class TestButton(RecipientEntity, ButtonEntity):
    platform_name = "button"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        await self.recipient.async_test()
