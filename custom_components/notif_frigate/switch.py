"""Coupe ou rétablit les notifications d'une personne."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import NotifConfigEntry
from .entity import RecipientEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: NotifConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    for key, recipient in entry.runtime_data.recipients.items():
        async_add_entities([EnabledSwitch(recipient, "enabled", "")], config_subentry_id=key)


class EnabledSwitch(RecipientEntity, SwitchEntity):
    platform_name = "switch"

    @property
    def is_on(self) -> bool:
        return self.recipient.enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"silences": {
            camera: dt_util.as_local(until).isoformat(timespec="seconds")
            for camera in self.recipient.silenced if (until := self.recipient.silence_until(camera))
        }}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.recipient.set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.recipient.set_enabled(False)
