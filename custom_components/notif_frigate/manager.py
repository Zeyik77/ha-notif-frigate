"""Reçoit les détections de Frigate et décide, pour chaque personne, s'il faut la prévenir."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
import json
import logging
from typing import Any

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import frigate
from .const import (
    ACTION_RESUME, ACTION_SILENCE, CLIP_MAX, CONF_CAMERAS, CONF_COOLDOWN, CONF_END, CONF_FINAL, CONF_LABELS,
    CONF_MATCH, CONF_MODES, CONF_PANEL, CONF_PERSONS, CONF_PHONES, CONF_PHOTO, CONF_SEVERITY, CONF_SILENCE,
    CONF_START, CONF_TOPIC, CONF_ZONES, DOMAIN, FEMININE, FINAL_DELAY, FORGET, GROUP_DEFAULTS, GROUPS, HISTORY, LABELS, MODES,
    PERSON_DEFAULTS, PHOTOS, RETRY_DELAY, SUBENTRY_PERSON,
)

_LOGGER = logging.getLogger(__name__)
EVENT_ACTION = "mobile_app_notification_action"


@dataclass
class Review:
    """Une détection en cours, vue par une personne."""

    seen: datetime
    refusal: str | None  # conditions vérifiées une fois, au début : partir de chez soi ne se signale pas soi-même
    sent: bool = False
    labels: list[str] = field(default_factory=list)
    reason: str = ""


class Recipient:
    """Une personne à prévenir."""

    def __init__(self, manager: NotifManager, subentry: ConfigSubentry) -> None:
        self.manager = manager
        self.hass = manager.hass
        self.id = subentry.subentry_id
        self.name = subentry.title
        self.options: dict[str, Any] = {**PERSON_DEFAULTS, **subentry.data}
        self.groups = [{**GROUP_DEFAULTS, **self.options.get(key, {})} for key in GROUPS]
        self.enabled = True
        self.silenced: dict[str, datetime] = {}
        self.reviews: dict[str, Review] = {}
        self.last_sent: dict[str, datetime] = {}
        self.history: list[dict[str, str]] = []

    # --- décision -----------------------------------------------------------------------------------------------

    def _groups_of(self, camera: str) -> list[tuple[dict[str, Any], str]]:
        """Groupes qui contiennent cette caméra, avec son entité."""
        return [
            (group, entity_id) for group in self.groups for entity_id in group[CONF_CAMERAS]
            if frigate.camera_id(self.hass, entity_id) == camera
        ]

    def entity_of(self, camera: str) -> str | None:
        return next((entity_id for _, entity_id in self._groups_of(camera)), None)

    def _refusal(self, group: dict[str, Any]) -> str | None:
        """Pourquoi les conditions du groupe ne sont pas réunies ; None si elles le sont."""
        checks: list[str | None] = []
        panel = self.manager.entry.options.get(CONF_PANEL)
        if panel and (modes := group[CONF_MODES]):
            state = self.hass.states.get(panel)
            value = state.state if state else "unavailable"
            if value == "triggered":
                return None  # l'alarme sonne : toujours prévenir
            if value in ("unavailable", "unknown"):
                ok = True  # dans le doute, prévenir
            elif value in MODES:
                ok = value in modes
            elif value in ("arming", "disarming"):
                ok = "disarmed" in modes
            else:  # délai d'entrée, armement partiel : l'alarme est armée
                ok = any(mode != "disarmed" for mode in modes)
            checks.append(None if ok else f"alarme {MODES.get(value, value)}")
        if group[CONF_PERSONS]:
            states = [s for p in group[CONF_PERSONS] if (s := self.hass.states.get(p)) and s.state == "home"]
            checks.append(f"{' et '.join(s.name for s in states)} à la maison" if states else None)
        if group[CONF_START] and group[CONF_END]:
            start, end = time.fromisoformat(group[CONF_START]), time.fromisoformat(group[CONF_END])
            now = dt_util.now().time()
            ok = start <= now < end if start <= end else now >= start or now < end
            checks.append(None if ok else f"hors de la plage {start:%H:%M} - {end:%H:%M}")
        refusals = [c for c in checks if c]
        if not refusals or (group[CONF_MATCH] == "any" and len(refusals) < len(checks)):
            return None
        return ", ".join(refusals)

    def _start(self, camera: str) -> Review:
        refusals = [self._refusal(group) for group, _ in self._groups_of(camera)]
        return Review(dt_util.utcnow(), None if None in refusals else " ; ".join(r for r in refusals if r))

    def _wanted(self, camera: str, after: dict[str, Any]) -> tuple[list[str], str]:
        """Objets à signaler, ou la raison de ne rien signaler."""
        data = after.get("data") or {}
        found = list(dict.fromkeys(
            str(o).removesuffix("-verified") for o in [*(data.get("objects") or []), *(data.get("audio") or [])]
        ))
        wanted = [o for o in found if not self.options[CONF_LABELS] or o in self.options[CONF_LABELS]]
        if not wanted:
            return [], f"objet non suivi ({names(found) or 'inconnu'})"
        if self.options[CONF_SEVERITY] == "alert" and after.get("severity") != "alert":
            return [], "simple détection, pas une alerte"
        zones = {
            zone.partition("/")[2] for group, _ in self._groups_of(camera) for zone in group[CONF_ZONES]
            if zone.partition("/")[0] == camera
        }
        if zones and not zones & set(data.get("zones") or []):
            return [], "hors des zones choisies"
        return wanted, ""

    def _muted(self, camera: str) -> str | None:
        if not self.enabled:
            return "notifications coupées"
        if until := self.silence_until(camera):
            return f"caméra en silence jusqu'à {dt_util.as_local(until):%H:%M}"
        return None

    @callback
    def handle(self, kind: str, after: dict[str, Any]) -> None:
        camera, review_id = after["camera"], after["id"]
        if not (entity_id := self.entity_of(camera)):
            return
        now = dt_util.utcnow()
        for old in [k for k, r in self.reviews.items() if (now - r.seen).total_seconds() > FORGET]:
            del self.reviews[old]
        if review_id not in self.reviews:
            if kind == "end":
                return  # commencée avant le démarrage de Home Assistant
            self.reviews[review_id] = self._start(camera)
        review = self.reviews[review_id]
        wanted, reason = self._wanted(camera, after)
        muted = self._muted(camera)

        if review.sent:
            if not muted and wanted and kind != "end" and set(wanted) != set(review.labels):
                review.labels = wanted
                self._send_detection(entity_id, after, wanted)
        elif not review.reason or review.refusal is None:
            if not (muted or reason):
                review.refusal = review.refusal or self._too_soon(camera)
            review.reason = review.refusal or muted or reason
            if not review.reason:
                review.sent, review.labels = True, wanted
                self.last_sent[camera] = now
                self._send_detection(entity_id, after, wanted, first=True)
                self._record(camera, wanted, "Envoyée")

        if kind == "end":
            del self.reviews[review_id]
            if not review.sent:
                found = (after.get("data") or {}).get("objects") or []
                self._record(camera, found, f"Non envoyée : {review.reason}")
            elif self.options[CONF_FINAL] != "photo":
                self.manager.run(self._async_send_final(entity_id, after, review.labels))

    def _too_soon(self, camera: str) -> str | None:
        last = self.last_sent.get(camera)
        if last and (dt_util.utcnow() - last).total_seconds() < self.options[CONF_COOLDOWN]:
            return "trop proche de la précédente"
        return None

    # --- silence ------------------------------------------------------------------------------------------------

    def silence_until(self, camera: str) -> datetime | None:
        until = self.silenced.get(camera)
        return until if until and until > dt_util.utcnow() else None

    @callback
    def silence(self, camera: str) -> None:
        if not (entity_id := self.entity_of(camera)):
            return
        until = dt_util.utcnow() + timedelta(minutes=self.options[CONF_SILENCE])
        self.silenced[camera] = until
        self.manager.changed()
        self._send(
            "Caméra en silence",
            f"{frigate.camera_label(self.hass, entity_id)} : plus de notification jusqu'à {dt_util.as_local(until):%H:%M}.",
            {"tag": f"{DOMAIN}_silence_{camera}", "push": QUIET, "notification_icon": "mdi:cctv-off",
             "color": "#607D8B", "actions": [
                {"action": f"{ACTION_RESUME}|{self.id}|{camera}", "title": "Réactiver maintenant"},
            ]},
        )

    @callback
    def resume(self, camera: str | None = None) -> None:
        """Lève le silence d'une caméra, ou de toutes."""
        for name in [camera] if camera else list(self.silenced):
            if self.silenced.pop(name, None):
                self._send(None, "clear_notification", {"tag": f"{DOMAIN}_silence_{name}"})
        self.manager.changed()

    @callback
    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if enabled:
            self.resume()
        else:
            self.manager.changed()

    # --- envoi --------------------------------------------------------------------------------------------------

    def _photo(self, entity_id: str, after: dict[str, Any]) -> dict[str, Any]:
        """La photo, avec la caméra en direct quand on touche la notification."""
        extra: dict[str, Any] = {"url": live(entity_id), "clickAction": live(entity_id)}
        if detections := (after.get("data") or {}).get("detections"):
            photo = f"{frigate.base_path(self.hass, entity_id)}/{detections[0]}/{PHOTOS[self.options[CONF_PHOTO]]}"
            extra |= {"image": photo, "attachment": {"url": photo, "content-type": "jpeg"}}
        return extra

    @callback
    def _send_detection(self, entity_id: str, after: dict[str, Any], labels: list[str], first: bool = False) -> None:
        extra = {**self._photo(entity_id, after), "push": {} if first else QUIET}
        self._send_review(entity_id, after, labels, "", extra)

    async def _async_send_final(self, entity_id: str, after: dict[str, Any], labels: list[str]) -> None:
        """Remplace la photo par le clip, sans son. Si le clip n'est pas lisible, la photo reste."""
        await asyncio.sleep(FINAL_DELAY)
        detections = (after.get("data") or {}).get("detections")
        if not detections:
            return
        base = frigate.base_path(self.hass, entity_id)
        clip = f"{base}/{detections[0]}/{after['camera']}/clip.mp4"
        seconds = duration(after)
        if self.options[CONF_FINAL] == "clip" and (seconds is None or seconds <= CLIP_MAX):
            media, kind, key = clip, "mpeg4", "video"
        else:
            media, kind, key = f"{base}/{after['id']}/review_preview.gif", "gif", "image"
        if problem := await frigate.async_media_problem(self.hass, media):
            await asyncio.sleep(RETRY_DELAY)
            problem = await frigate.async_media_problem(self.hass, media)
        if self._muted(after["camera"]):
            return
        if problem:
            self._record(after["camera"], labels, f"Envoyée, photo gardée : {problem}")
            extra = self._photo(entity_id, after)
        else:
            extra = {"url": clip, "clickAction": clip, key: media, "attachment": {"url": media, "content-type": kind}}
        self._send_review(
            entity_id, after, labels, f", pendant {spoken(seconds)}" if seconds else "", {**extra, "push": QUIET}
        )

    def _send_review(
        self, entity_id: str, after: dict[str, Any], labels: list[str], detail: str, extra: dict[str, Any]
    ) -> None:
        camera = after["camera"]
        self._send(headline(labels), f"Caméra {frigate.camera_label(self.hass, entity_id)}{detail}", {
            "tag": f"{DOMAIN}_{after['id']}", "group": f"{DOMAIN}_{camera}", **extra,
            "actions": [
                {"action": "URI", "title": "Voir en direct", "uri": live(entity_id)},
                {
                    "action": f"{ACTION_SILENCE}|{self.id}|{camera}",
                    "title": f"Silence {int(self.options[CONF_SILENCE])} min",
                },
            ],
        })

    @callback
    def _send(self, title: str | None, message: str, data: dict[str, Any]) -> None:
        payload = {"message": message, "data": {"ttl": 0, "priority": "high", **data}}
        if title:
            payload["title"] = title
            payload["data"] = {**ICON, **payload["data"]}
        for target in self.options[CONF_PHONES]:
            service = target.removeprefix("notify.")
            if self.hass.services.has_service("notify", service):
                self.hass.async_create_task(self._async_send(service, payload))
            else:
                _LOGGER.warning("Service notify.%s introuvable, notification non envoyée", service)

    async def _async_send(self, service: str, payload: dict[str, Any]) -> None:
        try:
            await self.hass.services.async_call("notify", service, payload, blocking=True)
        except Exception:  # noqa: BLE001 - un téléphone injoignable ne doit pas bloquer les autres
            _LOGGER.exception("Échec de la notification via notify.%s", service)

    async def async_test(self) -> None:
        """Envoie l'image actuelle de la première caméra, sans tenir compte des conditions."""
        services = [target.removeprefix("notify.") for target in self.options[CONF_PHONES]]
        if missing := [s for s in services if not self.hass.services.has_service("notify", s)]:
            raise ServiceValidationError(f"Téléphone introuvable : {', '.join(missing)}")
        entity_id = next(entity_id for group in self.groups for entity_id in group[CONF_CAMERAS])
        photo = f"/api/camera_proxy/{entity_id}"
        payload = {
            "title": "Essai réussi", "message": f"Caméra {frigate.camera_label(self.hass, entity_id)}",
            "data": {
                **ICON, "tag": f"{DOMAIN}_essai", "ttl": 0, "priority": "high", "url": live(entity_id),
                "clickAction": live(entity_id), "image": photo, "attachment": {"url": photo, "content-type": "jpeg"},
                "actions": [{"action": "URI", "title": "Voir en direct", "uri": live(entity_id)}],
            },
        }
        for service in services:
            await self.hass.services.async_call("notify", service, payload, blocking=True)

    # --- suivi --------------------------------------------------------------------------------------------------

    def _record(self, camera: str, labels: list[str], result: str) -> None:
        entity_id = self.entity_of(camera)
        self.history = [{
            "heure": dt_util.now().isoformat(timespec="seconds"),
            "camera": frigate.camera_label(self.hass, entity_id) if entity_id else camera,
            "objets": names(labels), "resultat": result,
        }, *self.history][:HISTORY]
        self.manager.async_update()


class NotifManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.recipients = {
            s.subentry_id: Recipient(self, s) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PERSON
        }
        self._listeners: set[Callable[[], None]] = set()
        self._stops: list[CALLBACK_TYPE] = []

    async def async_load(self) -> None:
        saved = await self.store.async_load() or {}
        for key, recipient in self.recipients.items():
            data = saved.get(key, {})
            recipient.enabled = data.get("enabled", True)
            recipient.silenced = {
                camera: until for camera, value in data.get("silenced", {}).items()
                if (until := dt_util.parse_datetime(value))
            }

    def _data(self) -> dict[str, Any]:
        return {
            key: {
                "enabled": r.enabled,
                "silenced": {c: until.isoformat() for c in r.silenced if (until := r.silence_until(c))},
            }
            for key, r in self.recipients.items()
        }

    async def async_start(self) -> None:
        topic = f"{self.entry.options.get(CONF_TOPIC) or 'frigate'}/reviews"
        self._stops = [
            self.hass.bus.async_listen(EVENT_ACTION, self._on_action),
            await mqtt.async_subscribe(self.hass, topic, self._on_message),
        ]

    @callback
    def async_stop(self) -> None:
        for stop in self._stops:
            stop()
        self._stops = []

    async def async_save(self) -> None:
        await self.store.async_save(self._data())

    @callback
    def run(self, job: Coroutine[Any, Any, None]) -> None:
        """Tâche annulée si l'intégration est rechargée."""
        self.entry.async_create_background_task(self.hass, job, f"{DOMAIN} clip")

    @callback
    def _on_message(self, message: mqtt.ReceiveMessage) -> None:
        try:
            payload = json.loads(message.payload)
            kind, after = payload["type"], payload["after"]
            after["id"], after["camera"]  # noqa: B018 - indispensables
        except (ValueError, KeyError, TypeError):
            _LOGGER.debug("Message ignoré sur %s", message.topic)
            return
        if kind in ("new", "update", "end"):
            for recipient in self.recipients.values():
                recipient.handle(kind, after)

    @callback
    def _on_action(self, event: Event) -> None:
        action, _, rest = str(event.data.get("action", "")).partition("|")
        key, _, camera = rest.partition("|")
        if recipient := self.recipients.get(key):
            if action == ACTION_SILENCE:
                recipient.silence(camera)
            elif action == ACTION_RESUME:
                recipient.resume(camera)

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def async_update(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def changed(self) -> None:
        """À retenir après un redémarrage."""
        self.store.async_delay_save(self._data, 1)
        self.async_update()


ICON = {"notification_icon": "mdi:cctv", "color": "#2196F3"}  # à la place du logo de Home Assistant
QUIET = {"sound": "none", "interruption-level": "passive"}


def names(labels: list[str]) -> str:
    return ", ".join(LABELS.get(label, str(label).replace("_", " ").capitalize()) for label in labels)


def headline(labels: list[str]) -> str:
    """« Chat détecté », « Personne détectée », ou la liste s'il y a plusieurs objets."""
    if len(labels) == 1 and labels[0] in LABELS:
        return f"{names(labels)} détecté{'e' if labels[0] in FEMININE else ''}"
    return names(labels)


def duration(after: dict[str, Any]) -> int | None:
    start, end = after.get("start_time"), after.get("end_time")
    return max(1, round(end - start)) if start and end else None


def spoken(seconds: int) -> str:
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60:02} s"


def live(entity_id: str) -> str:
    return f"/?more-info-entity-id={entity_id}"
