"""Installation, réglages communs et réglages de chaque personne."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry, ConfigFlow, ConfigFlowResult, ConfigSubentryFlow, OptionsFlow, SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector as sel

from . import frigate
from .const import (
    CONF_CAMERAS, CONF_COOLDOWN, CONF_END, CONF_FINAL, CONF_INSIDE, CONF_LABELS, CONF_MATCH, CONF_MODES, CONF_OUTSIDE,
    CONF_PANEL, CONF_PERSONS, CONF_PHONES, CONF_PHOTO, CONF_SEVERITY, CONF_SILENCE, CONF_START, CONF_TOPIC, CONF_ZONES,
    DOMAIN, GROUP_DEFAULTS, GROUPS, LABELS, MODES, PERSON_DEFAULTS, PHOTOS, SUBENTRY_PERSON,
)

PANEL_DOMAIN = "alarm_control_panel"
NOT_PHONES = {"notify", "send_message", "persistent_notification"}


def _choice(options: list[str], key: str, multiple: bool = False) -> sel.SelectSelector:
    return sel.SelectSelector(sel.SelectSelectorConfig(options=options, multiple=multiple, translation_key=key))


def _list(options: list[Any], custom: bool = True) -> sel.SelectSelector:
    return sel.SelectSelector(sel.SelectSelectorConfig(
        options=options, multiple=True, custom_value=custom, mode=sel.SelectSelectorMode.DROPDOWN,
    ))


def _number(low: int, high: int, unit: str) -> sel.NumberSelector:
    return sel.NumberSelector(sel.NumberSelectorConfig(
        min=low, max=high, step=1, unit_of_measurement=unit, mode=sel.NumberSelectorMode.BOX,
    ))


def _suggest(key: str, value: Any) -> vol.Optional:
    return vol.Optional(key, description={"suggested_value": value or None})


def _common_schema(hass: HomeAssistant, current: dict[str, Any] | None = None) -> vol.Schema:
    if current is None:
        panels = hass.states.async_entity_ids(PANEL_DOMAIN)
        current = {CONF_PANEL: panels[0] if len(panels) == 1 else None}
    return vol.Schema({
        _suggest(CONF_PANEL, current.get(CONF_PANEL)): sel.EntitySelector(sel.EntitySelectorConfig(domain=PANEL_DOMAIN)),
        vol.Required(CONF_TOPIC, default=current.get(CONF_TOPIC) or frigate.topic_prefix(hass)): sel.TextSelector(),
    })


def _common(user_input: dict[str, Any]) -> dict[str, Any]:
    topic = user_input[CONF_TOPIC].strip().strip("/").removesuffix("/reviews")
    return {CONF_PANEL: user_input.get(CONF_PANEL, ""), CONF_TOPIC: topic or "frigate"}


def _person_schema(hass: HomeAssistant, name: str | None, current: dict[str, Any]) -> vol.Schema:
    values = {**PERSON_DEFAULTS, **current}
    phones = sorted(f"notify.{s}" for s in hass.services.async_services_for_domain("notify") if s not in NOT_PHONES)
    return vol.Schema({
        vol.Required(CONF_NAME, default=name or vol.UNDEFINED): sel.TextSelector(),
        vol.Required(CONF_PHONES, default=values[CONF_PHONES]): _list(phones),
        vol.Optional(CONF_LABELS, default=values[CONF_LABELS]): _list(
            [sel.SelectOptionDict(value=k, label=v.capitalize()) for k, v in LABELS.items()]
        ),
        vol.Required(CONF_SEVERITY, default=values[CONF_SEVERITY]): _choice(["all", "alert"], CONF_SEVERITY),
        vol.Required(CONF_PHOTO, default=values[CONF_PHOTO]): _choice(list(PHOTOS), CONF_PHOTO),
        vol.Required(CONF_FINAL, default=values[CONF_FINAL]): _choice(["clip", "gif", "photo"], CONF_FINAL),
        vol.Required(CONF_SILENCE, default=values[CONF_SILENCE]): _number(1, 1440, "min"),
        vol.Required(CONF_COOLDOWN, default=values[CONF_COOLDOWN]): _number(0, 3600, "s"),
    })


def _group_schema(hass: HomeAssistant, panel: str | None, current: dict[str, Any]) -> vol.Schema:
    values = {**GROUP_DEFAULTS, **current}
    cameras = sel.EntitySelectorConfig(
        filter=[sel.EntityFilterSelectorConfig(integration="frigate", domain="camera")], multiple=True
    )
    schema: dict[Any, Any] = {vol.Optional(CONF_CAMERAS, default=values[CONF_CAMERAS]): sel.EntitySelector(cameras)}
    if panel:
        schema[vol.Optional(CONF_MODES, default=values[CONF_MODES])] = _choice(list(MODES), CONF_MODES, multiple=True)
    schema |= {
        vol.Optional(CONF_PERSONS, default=values[CONF_PERSONS]): sel.EntitySelector(
            sel.EntitySelectorConfig(domain="person", multiple=True)
        ),
        _suggest(CONF_START, values[CONF_START]): sel.TimeSelector(),
        _suggest(CONF_END, values[CONF_END]): sel.TimeSelector(),
        vol.Required(CONF_MATCH, default=values[CONF_MATCH]): _choice(["all", "any"], CONF_MATCH),
        vol.Optional(CONF_ZONES, default=values[CONF_ZONES]): _list(frigate.zones(hass)),
    }
    return vol.Schema(schema)


def _person_errors(user_input: dict[str, Any]) -> dict[str, str]:
    if not user_input[CONF_NAME].strip():
        return {CONF_NAME: "name_required"}
    return {} if user_input[CONF_PHONES] else {CONF_PHONES: "phone_required"}


def _group_errors(group: dict[str, Any], other: dict[str, Any] | None) -> dict[str, str]:
    """`other` : l'autre groupe, quand il est déjà réglé."""
    if bool(group.get(CONF_START)) != bool(group.get(CONF_END)) or (
        group.get(CONF_START) and group.get(CONF_START) == group.get(CONF_END)
    ):
        return {"base": "hours"}
    if other is not None and not group.get(CONF_CAMERAS) and not other.get(CONF_CAMERAS):
        return {CONF_CAMERAS: "camera_required"}
    return {}


class _NewPerson:
    """Les trois étapes pour ajouter une personne, à l'installation comme ensuite."""

    hass: HomeAssistant
    _name: str
    _data: dict[str, Any]

    def _panel(self) -> str | None:
        raise NotImplementedError

    def _finish(self) -> Any:
        raise NotImplementedError

    async def async_step_person(self, user_input: dict[str, Any] | None = None) -> Any:
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _person_errors(user_input)):
            self._name = user_input.pop(CONF_NAME).strip()
            self._data = user_input
            return await self.async_step_outside()
        shown = dict(user_input or {})
        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="person", data_schema=_person_schema(self.hass, shown.pop(CONF_NAME, None), shown), errors=errors
        )

    async def async_step_outside(self, user_input: dict[str, Any] | None = None) -> Any:
        return await self._group(CONF_OUTSIDE, user_input, None)

    async def async_step_inside(self, user_input: dict[str, Any] | None = None) -> Any:
        return await self._group(CONF_INSIDE, user_input, self._data.get(CONF_OUTSIDE))

    async def _group(self, key: str, user_input: dict[str, Any] | None, other: dict[str, Any] | None) -> Any:
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _group_errors(user_input, other)):
            self._data[key] = user_input
            return self._finish() if key == CONF_INSIDE else await self.async_step_inside()
        # à l'intérieur, on part de « seulement quand l'alarme est armée »
        shown = user_input or ({CONF_MODES: ["armed_away", "armed_night"]} if key == CONF_INSIDE else {})
        return self.async_show_form(  # type: ignore[attr-defined]
            step_id=key, data_schema=_group_schema(self.hass, self._panel(), shown), errors=errors
        )


class NotifConfigFlow(_NewPerson, ConfigFlow, domain=DOMAIN):
    VERSION = 1
    _options: dict[str, Any]

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if not self.hass.config_entries.async_loaded_entries("mqtt"):
            return self.async_abort(reason="no_mqtt")
        if user_input is not None:
            self._options = _common(user_input)
            return await self.async_step_person()
        return self.async_show_form(step_id="user", data_schema=_common_schema(self.hass))

    def _panel(self) -> str | None:
        return self._options[CONF_PANEL]

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(title="Notifications Frigate", data={}, options=self._options, subentries=[
            {"subentry_type": SUBENTRY_PERSON, "title": self._name, "data": self._data, "unique_id": None},
        ])

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return NotifOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_PERSON: PersonFlow}


class NotifOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_common(user_input))
        return self.async_show_form(
            step_id="init", data_schema=_common_schema(self.hass, dict(self.config_entry.options))
        )


class PersonFlow(_NewPerson, ConfigSubentryFlow):
    def _panel(self) -> str | None:
        return self._get_entry().options.get(CONF_PANEL)

    def _finish(self) -> SubentryFlowResult:
        return self.async_create_entry(title=self._name, data=self._data)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self.async_step_person()

    # --- modifier une personne : un menu, chaque page s'enregistre seule ---

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self.async_show_menu(step_id="reconfigure", menu_options=["edit_person", "edit_outside", "edit_inside"])

    async def async_step_edit_person(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _person_errors(user_input)):
            title = user_input.pop(CONF_NAME).strip()
            groups = {key: subentry.data[key] for key in GROUPS if key in subentry.data}
            return self.async_update_and_abort(
                self._get_entry(), subentry, title=title, data={CONF_LABELS: [], **user_input, **groups}
            )
        shown = dict(user_input or {CONF_NAME: subentry.title, **subentry.data})
        return self.async_show_form(
            step_id="edit_person", data_schema=_person_schema(self.hass, shown.pop(CONF_NAME), shown), errors=errors
        )

    async def async_step_edit_outside(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self._edit_group(CONF_OUTSIDE, CONF_INSIDE, user_input)

    async def async_step_edit_inside(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self._edit_group(CONF_INSIDE, CONF_OUTSIDE, user_input)

    def _edit_group(self, key: str, other: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None and not (errors := _group_errors(user_input, subentry.data.get(other, {}))):
            return self.async_update_and_abort(self._get_entry(), subentry, data={**subentry.data, key: user_input})
        return self.async_show_form(
            step_id=f"edit_{key}", errors=errors,
            data_schema=_group_schema(self.hass, self._panel(), user_input or subentry.data.get(key, {})),
        )
