"""Tests dans un vrai cœur Home Assistant, avec un faux broker MQTT."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry, async_fire_mqtt_message, async_fire_time_changed, async_mock_service,
)

from custom_components.notif_frigate.const import VERSION

D = "notif_frigate"
TZ = ZoneInfo("Europe/Paris")
PANEL, AVANT, SALON = "alarm_control_panel.maison", "camera.avant", "camera.salon"
THOMAS = {
    "phones": ["notify.mobile_app_thomas"],
    "outside": {"cameras": [AVANT]},
    "inside": {"cameras": [SALON], "modes": ["armed_away", "armed_night"]},
}
JULIE = {"phones": ["notify.mobile_app_julie"], "outside": {"cameras": [AVANT], "persons": ["person.julie", "person.thomas"]}}


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    yield


@pytest.fixture
def expected_lingering_timers():
    return True  # minuteur du faux broker MQTT, quand l'heure est figée


@pytest.fixture
async def ha(hass, freezer, mqtt_mock):
    await hass.config.async_set_time_zone("Europe/Paris")
    freezer.move_to(datetime(2026, 12, 30, 15, 0, tzinfo=TZ))
    for name in ("avant", "salon"):
        hass.states.async_set(f"camera.{name}", "recording", {
            "camera_name": name, "client_id": "frigate", "friendly_name": name.capitalize(),
        })
    for name in ("thomas", "julie"):
        hass.states.async_set(f"person.{name}", "home", {"friendly_name": name.capitalize()})
    hass.states.async_set(PANEL, "disarmed")
    return hass


BASE = "http://127.0.0.1:8123/api/frigate/notifications"
MP4 = b"\0\0\0\x20ftypiso5 moov avc1 moof"


@pytest.fixture(autouse=True)
def frigate(hass, aioclient_mock, monkeypatch):
    """Frigate répond, sans attente entre les essais."""
    for name in ("FINAL_DELAY", "RETRY_DELAY"):
        monkeypatch.setattr(f"custom_components.notif_frigate.manager.{name}", 0)
    hass.config.api = SimpleNamespace(use_ssl=False, port=8123)
    for name in ("avant", "salon"):
        aioclient_mock.get(f"{BASE}/1.1-ev/{name}/clip.mp4", content=MP4)
    aioclient_mock.get(f"{BASE}/1.1-abc/review_preview.gif", content=b"GIF89a")
    return aioclient_mock


@pytest.fixture
def phone(ha):
    return async_mock_service(ha, "notify", "mobile_app_thomas")


@pytest.fixture
def julie(ha):
    return async_mock_service(ha, "notify", "mobile_app_julie")


async def setup(hass, *people, options=None):
    people = people or (("Thomas", THOMAS),)
    e = MockConfigEntry(domain=D, title="N", options=options or {"panel": PANEL, "topic": "frigate"}, subentries_data=[
        ConfigSubentryData(subentry_type="person", title=t, data=d, unique_id=None) for t, d in people
    ])
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


async def review(hass, kind, rid="1.1-abc", camera="avant", objects=("person",), severity="alert", topic="frigate", **kw):
    start = datetime(2026, 12, 30, 15, 0, tzinfo=TZ).timestamp()
    after = {
        "id": rid, "camera": camera, "severity": severity, "start_time": start,
        "end_time": start + kw.pop("duration", 20) if kind == "end" else None,
        "data": {"detections": kw.pop("detections", ["1.1-ev"]), "objects": list(objects), "sub_labels": [],
                 "zones": kw.pop("zones", []), "audio": []},
    }
    async_fire_mqtt_message(hass, f"{topic}/reviews", json.dumps({"type": kind, "before": after, "after": after}))
    await hass.async_block_till_done()


async def later(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def person(base=THOMAS, outside=None, **extra):
    return ("Thomas", {**base, **extra, "outside": {**base["outside"], **(outside or {})}})


def last(hass, name="thomas"):
    return hass.states.get(f"sensor.notif_frigate_{name}_derniere_detection").state


async def press(hass, action):
    hass.bus.async_fire("mobile_app_notification_action", {"action": action["action"]})
    await hass.async_block_till_done()


async def test_photo_puis_clip(ha, phone, freezer):
    await setup(ha)
    await review(ha, "new")
    data = phone[0].data
    assert data["title"] == "Personne détectée" and data["message"] == "Caméra Avant"
    assert data["data"]["attachment"] == {
        "url": "/api/frigate/notifications/1.1-ev/thumbnail.jpg", "content-type": "jpeg"}
    assert data["data"]["push"] == {} and data["data"]["notification_icon"] == "mdi:cctv"
    assert data["data"]["actions"][0]["uri"] == "/?more-info-entity-id=camera.avant"
    await review(ha, "update")
    assert len(phone) == 1
    await review(ha, "end")
    await later(ha, freezer, 6)
    final = phone[1].data
    assert final["data"]["tag"] == data["data"]["tag"]
    assert final["data"]["attachment"] == {
        "url": "/api/frigate/notifications/1.1-ev/avant/clip.mp4", "content-type": "mpeg4"}
    assert final["data"]["push"]["sound"] == "none" and final["message"] == "Caméra Avant, pendant 20 s"
    assert last(ha) == "Envoyée"


async def test_longue_detection_en_apercu(ha, phone, freezer):
    await setup(ha)
    await review(ha, "new")
    await review(ha, "end", duration=300)
    await later(ha, freezer, 6)
    assert phone[1].data["data"]["attachment"]["url"].endswith("1.1-abc/review_preview.gif")
    assert "video" not in phone[1].data["data"]
    assert phone[1].data["message"] == "Caméra Avant, pendant 5 min 00 s"


@pytest.mark.parametrize(("answer", "reason"), [
    ({"status": 404}, "pas disponible dans Frigate (404)"),
    ({"content": MP4.replace(b"avc1", b"hev1")}, "format vidéo non lu par l'iPhone (hev1)"),
    ({"content": b""}, "clip vide"),
    ({"exc": TimeoutError()}, "pas de réponse (TimeoutError)"),
])
async def test_clip_illisible_photo_gardee(ha, phone, freezer, frigate, answer, reason):
    frigate.clear_requests()
    frigate.get(f"{BASE}/1.1-ev/avant/clip.mp4", **answer)
    await setup(ha)
    await review(ha, "new")
    await review(ha, "end")
    await later(ha, freezer, 6)
    assert frigate.call_count == 2 and len(phone) == 2
    assert phone[1].data["data"]["attachment"] == phone[0].data["data"]["attachment"]
    assert phone[1].data["data"]["url"] == phone[0].data["data"]["url"]
    assert last(ha) == f"Envoyée, photo gardée : {reason}"


async def test_noms_lisibles(ha, phone):
    ha.states.async_set("camera.cote", "recording", {"camera_name": "cote", "friendly_name": "Cote"})
    ha.states.async_set("camera.porte_arriere", "recording", {"camera_name": "porte_arriere"})
    await setup(ha, person(labels=["cat", "robot_lawnmower"], outside={"cameras": ["camera.cote", "camera.porte_arriere"]}))
    await review(ha, "new", camera="cote", objects=["cat"])
    await review(ha, "new", rid="2", camera="porte_arriere", objects=["robot_lawnmower"])
    assert [(c.data["title"], c.data["message"]) for c in phone] == [
        ("Chat détecté", "Caméra Côté"), ("Robot lawnmower", "Caméra Porte arrière")]


async def test_garder_la_photo_et_nouvel_objet(ha, phone, freezer):
    await setup(ha, person(final="photo", labels=[]))
    await review(ha, "new", objects=["car"])
    await review(ha, "update", objects=["car", "person-verified"])
    assert [c.data["title"] for c in phone] == ["Voiture détectée", "Voiture, Personne"]
    assert phone[1].data["data"]["push"]["sound"] == "none"
    await review(ha, "end", objects=["car", "person"])
    await later(ha, freezer, 6)
    assert len(phone) == 2


async def test_objet_et_type(ha, phone):
    await setup(ha, person(severity="alert"))
    await review(ha, "new", objects=["car"])
    await review(ha, "end", objects=["car"])
    assert last(ha) == "Non envoyée : objet non suivi (Voiture)"
    await review(ha, "new", rid="2", severity="detection")
    assert not phone
    await review(ha, "update", rid="2", severity="alert")  # Frigate a reclassé la détection
    assert len(phone) == 1 and phone[0].data["data"]["push"] == {}


@pytest.mark.parametrize(("state", "count"), [
    ("disarmed", 0), ("armed_away", 1), ("armed_night", 1), ("armed_home", 0), ("pending", 1), ("triggered", 1),
    ("unavailable", 1), ("arming", 0),
])
async def test_alarme(ha, phone, state, count):
    await setup(ha)
    ha.states.async_set(PANEL, state)
    await review(ha, "new", camera="salon")
    assert len(phone) == count
    await review(ha, "end", camera="salon")
    if state == "disarmed":
        assert last(ha) == "Non envoyée : alarme désarmée"


async def test_reglages_separes_et_presence(ha, phone, julie):
    await setup(ha, ("Thomas", THOMAS), ("Julie", JULIE))
    await review(ha, "new")
    assert (len(phone), len(julie)) == (1, 0)
    # partir pendant la détection ne se signale pas soi-même
    ha.states.async_set("person.thomas", "not_home", {"friendly_name": "Thomas"})
    ha.states.async_set("person.julie", "not_home", {"friendly_name": "Julie"})
    await review(ha, "update")
    assert not julie
    await review(ha, "end")
    assert last(ha, "julie") == "Non envoyée : Julie et Thomas à la maison"
    await review(ha, "new", rid="2")
    assert (len(phone), len(julie)) == (3, 1)  # avec le clip de la première


@pytest.mark.parametrize(("hour", "count"), [(21, 0), (22, 1), (3, 1), (7, 0)])
async def test_plage_apres_minuit(ha, phone, freezer, hour, count):
    await setup(ha, person(outside={"start": "22:00:00", "end": "07:00:00"}))
    freezer.move_to(datetime(2026, 12, 31, hour, 0, tzinfo=TZ))
    await review(ha, "new")
    assert len(phone) == count


@pytest.mark.parametrize(("match", "count"), [("all", 0), ("any", 1)])
async def test_toutes_ou_une_seule(ha, phone, match, count):
    await setup(ha, person(outside={"match": match, "modes": ["disarmed"], "persons": ["person.thomas"]}))
    await review(ha, "new")
    assert len(phone) == count


async def test_silence_par_camera_et_redemarrage(ha, phone, freezer):
    entry = await setup(ha)
    ha.states.async_set(PANEL, "armed_away")
    await review(ha, "new")
    await press(ha, phone[0].data["data"]["actions"][1])
    assert phone[1].data["message"] == "Avant : plus de notification jusqu'à 15:30."
    assert phone[1].data["data"]["notification_icon"] == "mdi:cctv-off"
    await review(ha, "end")
    await later(ha, freezer, 6)
    assert len(phone) == 2  # pas de clip non plus
    assert await ha.config_entries.async_reload(entry.entry_id)
    await ha.async_block_till_done()
    await review(ha, "new", rid="2")
    await review(ha, "end", rid="2")
    assert len(phone) == 2 and last(ha) == "Non envoyée : caméra en silence jusqu'à 15:30"
    await review(ha, "new", rid="3", camera="salon")
    assert len(phone) == 3
    await press(ha, phone[1].data["data"]["actions"][0])
    assert phone[3].data["message"] == "clear_notification"
    await review(ha, "new", rid="4")
    assert len(phone) == 5


async def test_silence_expire(ha, phone, freezer):
    await setup(ha)
    await review(ha, "new")
    await press(ha, phone[0].data["data"]["actions"][1])
    await later(ha, freezer, 1801)
    await review(ha, "new", rid="2")
    assert len(phone) == 3


async def test_interrupteur(ha, phone):
    entry = await setup(ha)
    switch = {"entity_id": "switch.notif_frigate_thomas"}
    await ha.services.async_call("switch", "turn_off", switch, blocking=True)
    await ha.config_entries.async_reload(entry.entry_id)
    await ha.async_block_till_done()
    await review(ha, "new")
    assert not phone and ha.states.get(switch["entity_id"]).state == "off"
    await ha.services.async_call("switch", "turn_on", switch, blocking=True)
    await review(ha, "new", rid="2")
    assert len(phone) == 1


async def test_delai_minimum(ha, phone, freezer):
    await setup(ha, person(cooldown=60))
    await review(ha, "new")
    await review(ha, "new", rid="2")
    await later(ha, freezer, 61)
    await review(ha, "update", rid="2")  # refusée une fois pour toutes
    assert len(phone) == 1
    await review(ha, "new", rid="3")
    assert len(phone) == 2


async def test_zones(ha, phone):
    ha.states.async_set(PANEL, "armed_away")
    await setup(ha, person(outside={"zones": ["avant/allee"]}))
    await review(ha, "new", zones=["rue"])
    assert not phone
    await review(ha, "update", zones=["rue", "allee"])
    assert len(phone) == 1
    await review(ha, "new", rid="2", camera="salon")  # aucune zone choisie pour celle-ci
    assert len(phone) == 2


async def test_messages_inutiles(ha, phone, caplog):
    await setup(ha, options={"panel": "", "topic": "cam/frigate"})
    for bad in ("", "[]", "{}", '{"type":"new","after":null}'):
        async_fire_mqtt_message(ha, "cam/frigate/reviews", bad)
    await review(ha, "new", camera="inconnue", topic="cam/frigate")
    await review(ha, "end", topic="cam/frigate")
    await review(ha, "genai", topic="cam/frigate")
    assert not phone and "Traceback" not in caplog.text
    await review(ha, "new", camera="salon", topic="cam/frigate")  # sans alarme, ses modes ne comptent pas
    assert len(phone) == 1
    await review(ha, "new", rid="2", detections=[], topic="cam/frigate")
    assert "attachment" not in phone[1].data["data"]


async def test_entite_renommee_et_deux_serveurs(ha, phone):
    for i in "ab":
        MockConfigEntry(domain="frigate", entry_id=f"f{i}").add_to_hass(ha)
    entity = er.async_get(ha).async_get_or_create("camera", "frigate", "fa:camera:cote_jardin", suggested_object_id="cote")
    ha.states.async_set(entity.entity_id, "recording", {"client_id": "frigate2", "friendly_name": "Côté"})
    await setup(ha, person(outside={"cameras": [entity.entity_id]}))
    await review(ha, "new", camera="cote_jardin")
    assert phone[0].data["data"]["image"].startswith("/api/frigate/frigate2/notifications/")


async def test_essai(ha, phone):
    await setup(ha)
    await ha.services.async_call("button", "press", {"entity_id": "button.notif_frigate_thomas_essai"}, blocking=True)
    assert phone[0].data["data"]["image"] == "/api/camera_proxy/camera.avant"
    assert phone[0].data["data"]["notification_icon"] == "mdi:cctv"


async def test_installation_et_modification(ha, phone, julie):
    ha.data["frigate"] = {"x": {"config": {"mqtt": {"topic_prefix": "fri"}, "cameras": {"avant": {"zones": {"allee": {}}}}}}}
    flows = ha.config_entries.flow
    r = await flows.async_init(D, context={"source": "user"})
    assert r["data_schema"]({})["topic"] == "fri"
    r = await flows.async_configure(r["flow_id"], {"panel": PANEL, "topic": "fri/"})
    assert r["step_id"] == "person"
    who = {"name": " Thomas ", "phones": [], "severity": "all", "photo": "crop", "final": "clip", "silence": 30, "cooldown": 0}
    r = await flows.async_configure(r["flow_id"], who)
    assert r["errors"] == {"phones": "phone_required"}
    r = await flows.async_configure(r["flow_id"], {**who, "phones": ["notify.mobile_app_thomas"]})
    r = await flows.async_configure(r["flow_id"], {"start": "22:00:00", "match": "all"})
    assert r["errors"] == {"base": "hours"}
    r = await flows.async_configure(r["flow_id"], {"match": "all"})
    assert r["step_id"] == "inside"
    r = await flows.async_configure(r["flow_id"], {"match": "all"})
    assert r["errors"] == {"cameras": "camera_required"}
    r = await flows.async_configure(r["flow_id"], {"cameras": [SALON], "modes": ["armed_away"], "match": "all"})
    assert r["type"] == "create_entry"
    await ha.async_block_till_done()
    entry = r["result"]
    assert entry.options == {"panel": PANEL, "topic": "fri"}

    subs = ha.config_entries.subentries
    r = await subs.async_init((entry.entry_id, "person"), context={"source": "user"})
    r = await subs.async_configure(r["flow_id"], {**who, "name": "Julie", "phones": ["notify.mobile_app_julie"]})
    r = await subs.async_configure(r["flow_id"], {"cameras": [AVANT], "zones": ["avant/allee"], "match": "all"})
    r = await subs.async_configure(r["flow_id"], {"match": "all"})
    assert r["type"] == "create_entry"
    await ha.async_block_till_done()
    assert ha.states.get("switch.notif_frigate_julie").state == "on"
    await review(ha, "new", topic="fri", zones=["allee"])
    assert (len(phone), len(julie)) == (0, 1)

    sub = next(s for s in entry.subentries.values() if s.title == "Thomas")
    for page, data in (("edit_outside", {"cameras": [AVANT], "match": "all"}),
                       ("edit_person", {**who, "name": "Papa", "phones": ["notify.mobile_app_thomas"], "labels": ["cat"]})):
        r = await subs.async_init((entry.entry_id, "person"), context={"source": "reconfigure", "subentry_id": sub.subentry_id})
        assert r["type"] == "menu"
        r = await subs.async_configure(r["flow_id"], {"next_step_id": page})
        r = await subs.async_configure(r["flow_id"], data)
        assert r["reason"] == "reconfigure_successful"
        await ha.async_block_till_done()
    sub = entry.subentries[sub.subentry_id]
    assert sub.title == "Papa" and sub.data["labels"] == ["cat"]
    assert sub.data["outside"]["cameras"] == [AVANT] and sub.data["inside"]["modes"] == ["armed_away"]
    await review(ha, "new", rid="2", topic="fri", objects=["cat"])
    assert len(phone) == 1

    assert await ha.config_entries.async_remove(entry.entry_id)
    await ha.async_block_till_done()
    assert not [s for s in ha.states.async_all() if D in s.entity_id]


def test_versions_et_traductions():
    root = Path(__file__).parents[1]
    base = root / "custom_components" / D
    assert json.loads((base / "manifest.json").read_text())["version"] == VERSION
    assert f"## {VERSION}\n" in (root / "CHANGELOG.md").read_text()

    def keys(node):
        return {k: keys(v) for k, v in node.items()} if isinstance(node, dict) else None

    fr, en = (json.loads((base / "translations" / f"{x}.json").read_text()) for x in ("fr", "en"))
    assert keys(fr) == keys(en)
