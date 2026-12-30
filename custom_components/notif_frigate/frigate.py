"""Ce que l'intégration Frigate officielle sait des caméras. Tout est facultatif : rien ne casse si elle change."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from homeassistant.core import HomeAssistant, split_entity_id
from homeassistant.helpers import entity_registry as er


def camera_id(hass: HomeAssistant, entity_id: str) -> str:
    """Nom de la caméra dans Frigate, même si l'entité a été renommée ou n'est pas encore disponible."""
    entity = er.async_get(hass).async_get(entity_id)
    if entity and entity.platform == "frigate" and ":camera:" in entity.unique_id:
        return entity.unique_id.rsplit(":", 1)[-1]
    state = hass.states.get(entity_id)
    return (state and state.attributes.get("camera_name")) or split_entity_id(entity_id)[1]


def camera_label(hass: HomeAssistant, entity_id: str) -> str:
    if (state := hass.states.get(entity_id)) and (name := state.attributes.get("friendly_name")):
        return name
    return camera_id(hass, entity_id).replace("_", " ").capitalize()


def base_path(hass: HomeAssistant, entity_id: str) -> str:
    """Début des adresses de Frigate. L'identifiant sert quand il y a plusieurs serveurs Frigate."""
    state = hass.states.get(entity_id)
    client = state and state.attributes.get("client_id")
    several = len(hass.config_entries.async_entries("frigate")) > 1
    return f"/api/frigate/{client}/notifications" if client and several else "/api/frigate/notifications"


def _configs(hass: HomeAssistant) -> Iterator[dict[str, Any]]:
    data = hass.data.get("frigate")
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, dict) and isinstance(config := value.get("config"), dict):
                yield config


def topic_prefix(hass: HomeAssistant) -> str:
    for config in _configs(hass):
        if prefix := (config.get("mqtt") or {}).get("topic_prefix"):
            return prefix
    return "frigate"


def zones(hass: HomeAssistant) -> list[str]:
    """Zones connues, sous la forme « caméra/zone »."""
    return sorted(
        f"{name}/{zone}"
        for config in _configs(hass)
        for name, camera in (config.get("cameras") or {}).items()
        for zone in ((camera or {}).get("zones") or {})
    )
