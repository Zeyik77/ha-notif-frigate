"""Ce que l'intégration Frigate officielle sait des caméras. Tout est facultatif : rien ne casse si elle change."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant, split_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import ACCENTS


def camera_id(hass: HomeAssistant, entity_id: str) -> str:
    """Nom de la caméra dans Frigate, même si l'entité a été renommée ou n'est pas encore disponible."""
    entity = er.async_get(hass).async_get(entity_id)
    if entity and entity.platform == "frigate" and ":camera:" in entity.unique_id:
        return entity.unique_id.rsplit(":", 1)[-1]
    state = hass.states.get(entity_id)
    return (state and state.attributes.get("camera_name")) or split_entity_id(entity_id)[1]


def camera_label(hass: HomeAssistant, entity_id: str) -> str:
    """Nom lisible : majuscule au début, accents remis sur les mots courants."""
    state = hass.states.get(entity_id)
    name = (state and state.attributes.get("friendly_name")) or camera_id(hass, entity_id).replace("_", " ")
    words = []
    for word in name.split():
        fixed = ACCENTS.get(word.lower(), word)
        words.append(fixed[:1].upper() + fixed[1:] if word[:1].isupper() else fixed)
    text = " ".join(words)
    return text[:1].upper() + text[1:]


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


async def async_media_problem(hass: HomeAssistant, path: str) -> str | None:
    """Pourquoi l'iPhone ne pourrait pas afficher ce clip ou cet aperçu ; None s'il est prêt.

    Seul le début du fichier est lu, par l'adresse même que le téléphone va utiliser.
    """
    if not (api := hass.config.api):
        return "Home Assistant injoignable"
    url = f"{'https' if api.use_ssl else 'http'}://127.0.0.1:{api.port}{path}"
    head = b""
    try:
        async with async_get_clientsession(hass, verify_ssl=False).get(
            url, timeout=aiohttp.ClientTimeout(total=20)
        ) as response:
            if response.status != 200:
                return f"pas disponible dans Frigate ({response.status})"
            while len(head) < 65536 and b"moof" not in head and (chunk := await response.content.read(8192)):
                head += chunk
    except (aiohttp.ClientError, TimeoutError) as error:
        return f"pas de réponse ({type(error).__name__})"
    if path.endswith(".gif"):
        return None if head.startswith(b"GIF8") else "aperçu vide"
    if b"ftyp" not in head[:64]:
        return "clip vide"
    return "format vidéo non lu par l'iPhone (hev1)" if b"hev1" in head else None
