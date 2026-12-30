"""Dernière détection : envoyée, ou pourquoi elle ne l'a pas été."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NotifConfigEntry
from .entity import RecipientEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: NotifConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    for key, recipient in entry.runtime_data.recipients.items():
        async_add_entities([LastSensor(recipient, "last", "_derniere_detection")], config_subentry_id=key)


class LastSensor(RecipientEntity, SensorEntity):
    platform_name = "sensor"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _unrecorded_attributes = frozenset({"historique"})

    @property
    def native_value(self) -> str | None:
        return self.recipient.history[0]["resultat"][:255] if self.recipient.history else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"historique": self.recipient.history}
