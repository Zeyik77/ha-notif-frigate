"""Essai dans un vrai Home Assistant : installer l'intégration, s'en servir, l'enlever.

Lancé chaque semaine par GitHub avec la dernière version publiée. Ne dépend que de l'interface
publique de Home Assistant, pas de ses outils de test internes. Un faux téléphone et une fausse caméra
sont ajoutés, et les détections passent par un vrai broker MQTT.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DOMAIN = "notif_frigate"
PORT = 8129
BROKER = 1883  # un broker MQTT sans mot de passe doit tourner ici
BASE = f"http://127.0.0.1:{PORT}"
ROOT = Path(__file__).parents[1]
FAKE = '''
import json
from aiohttp import web
from homeassistant.components.http import HomeAssistantView

class Clip(HomeAssistantView):
    url = "/api/frigate/notifications/{event}/avant/clip.mp4"
    name = "faux:clip"
    requires_auth = False

    async def get(self, request, event):
        return web.Response(body=b"....ftypiso5 moov avc1 moof", content_type="video/mp4")

async def async_setup(hass, config):
    hass.http.register_view(Clip())
    path = hass.config.path("telephone.txt")

    def write(data):
        with open(path, "a") as file:
            file.write(json.dumps(data) + "\\n")

    async def send(call):
        await hass.async_add_executor_job(write, dict(call.data))

    hass.services.async_register("notify", "mobile_app_essai", send)
    hass.states.async_set("camera.avant", "recording", {"camera_name": "avant", "friendly_name": "Avant"})
    return True
'''
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
token = None


def api(method, path, data=None, form=False):
    body, headers = None, {}
    if data is not None:
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(BASE + path, body, headers, method=method)
    try:
        with opener.open(request, timeout=60) as answer:
            raw = answer.read()
            return json.loads(raw) if "json" in answer.headers.get("Content-Type", "") else raw
    except urllib.error.HTTPError as err:
        raise SystemExit(f"ÉCHEC {method} {path} : {err.code} {err.read().decode()[:500]}") from err


def wait(what, check, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if value := check():
                return value
        except (OSError, SystemExit):
            pass
        time.sleep(1)
    raise SystemExit(f"ÉCHEC : {what} après {seconds} s")


def defaults(schema):
    """Remplit un formulaire avec les valeurs qu'il propose."""
    data = {}
    for field in schema:
        if field.get("type") == "expandable":
            data[field["name"]] = defaults(field["schema"])
        elif "default" in field:
            data[field["name"]] = field["default"]
        elif (value := (field.get("description") or {}).get("suggested_value")) is not None:
            data[field["name"]] = value
    return data


def step(flow, data):
    return api("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", data)


def entry(domain=DOMAIN):
    return next(e for e in api("GET", "/api/config/config_entries/entry") if e["domain"] == domain)


def scenario(process, phone):
    global token

    def started():
        if process.poll() is not None:
            raise RuntimeError("Home Assistant s'est arrêté au démarrage")
        return api("GET", "/api/onboarding")

    wait("Home Assistant ne démarre pas", started, 420)
    client = BASE + "/"
    user = api("POST", "/api/onboarding/users", {
        "client_id": client, "name": "Essai", "username": "essai", "password": secrets.token_hex(12), "language": "fr",
    })
    token = api("POST", "/auth/token", {
        "grant_type": "authorization_code", "code": user["auth_code"], "client_id": client,
    }, form=True)["access_token"]
    wait("démarrage incomplet", lambda: api("GET", "/api/config")["state"] == "RUNNING", 180)
    print("Home Assistant", api("GET", "/api/config")["version"])

    flow = api("POST", "/api/config/config_entries/flow", {"handler": "mqtt"})
    if flow["type"] == "menu":
        flow = step(flow, {"next_step_id": "broker"})
    data = {**defaults(flow["data_schema"]), "broker": "127.0.0.1", "port": BROKER}
    if "other_settings" in data:
        data["other_settings"] |= {"set_client_cert": False, "set_ca_cert": "off"}
    if protocol := os.environ.get("MQTT_PROTOCOL"):  # broker ancien
        data["protocol"] = protocol
    done = step(flow, data)
    assert done["type"] == "create_entry", done
    wait("MQTT non connecté", lambda: entry("mqtt")["state"] == "loaded", 60)

    flow = api("POST", "/api/config/config_entries/flow", {"handler": DOMAIN})
    for name, extra in (
        ("user", {}), ("person", {"name": "Essai", "phones": ["notify.mobile_app_essai"]}),
        ("outside", {"cameras": ["camera.avant"]}), ("inside", {}),
    ):
        assert flow["type"] == "form" and flow["step_id"] == name and not flow["errors"], flow
        flow = step(flow, {**defaults(flow["data_schema"]), **extra})
    assert flow["type"] == "create_entry", flow
    wait("intégration non chargée", lambda: entry()["state"] == "loaded", 60)
    print("Installée et chargée")

    def state(entity_id):
        return next((s for s in api("GET", "/api/states") if s["entity_id"] == entity_id), None)

    def publish(kind, review):
        data = {"objects": ["person"], "detections": [f"{review}-ev"], "zones": []}
        now = time.time()
        after = {"id": review, "camera": "avant", "severity": "alert", "start_time": now - 9, "end_time": now, "data": data}
        api("POST", "/api/services/mqtt/publish", {
            "topic": "frigate/reviews", "payload": json.dumps({"type": kind, "before": after, "after": after}),
        })

    def received(count):
        lines = phone.read_text().splitlines() if phone.exists() else []
        return [json.loads(line) for line in lines] if len(lines) >= count else None

    time.sleep(3)  # Home Assistant regroupe ses abonnements MQTT
    publish("new", "r1")
    publish("end", "r1")
    photo, clip = wait("photo puis clip non reçus", lambda: received(2), 30)
    assert photo["data"]["attachment"]["url"].endswith("/r1-ev/thumbnail.jpg"), photo
    assert clip["data"]["attachment"]["url"].endswith("/r1-ev/avant/clip.mp4"), clip
    assert clip["data"]["attachment"]["content-type"] == "mpeg4", clip
    assert clip["data"]["tag"] == photo["data"]["tag"]
    assert state("sensor.notif_frigate_essai_derniere_detection")["state"] == "Envoyée"
    print("Photo puis clip")
    api("POST", "/api/events/mobile_app_notification_action", {"action": photo["data"]["actions"][1]["action"]})
    wait("silence non confirmé", lambda: received(3), 30)
    publish("new", "r2")
    publish("end", "r2")
    sensor = "sensor.notif_frigate_essai_derniere_detection"
    wait("silence ignoré", lambda: "en silence" in state(sensor)["state"], 30)
    print("Silence")
    api("POST", "/api/services/button/press", {"entity_id": "button.notif_frigate_essai_essai"})
    assert len(received(4)) == 4
    options = api("POST", "/api/config/config_entries/options/flow", {"handler": entry()["entry_id"]})
    assert options["type"] == "form", options
    api("POST", f"/api/config/config_entries/entry/{entry()['entry_id']}/reload", {})
    wait("rechargement", lambda: entry()["state"] == "loaded" and state(sensor), 60)
    api("DELETE", f"/api/config/config_entries/entry/{entry()['entry_id']}")
    assert state(sensor) is None, "entités restantes"
    print("Rechargée puis supprimée")


def check_log(log):
    """Erreurs de l'intégration, et fonctions que Home Assistant annonce vouloir supprimer."""
    entries = re.split(r"\n(?=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", re.sub(r"\x1b\[[0-9;]*m", "", log))
    ours = [e for e in entries if DOMAIN in e]
    bad = [e for e in ours if " ERROR " in e or " CRITICAL " in e]
    old = [e for e in ours if re.search(r"deprecat|stop working|will be removed|custom integration '", e, re.I)]
    for title, found in (("ERREUR", bad), ("BIENTÔT SUPPRIMÉ", old)):
        for text in found:
            print(f"--- {title}\n{text[:2500]}")
    if bad or old:
        raise SystemExit("ÉCHEC : voir les messages ci-dessus")
    print("Aucune erreur, rien de bientôt supprimé")


def run():
    config = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "custom_components", config / "custom_components")
    (config / "configuration.yaml").write_text(
        "homeassistant:\n  name: Essai\n  language: fr\n  country: FR\n  time_zone: Europe/Paris\n"
        "  unit_system: metric\n"
        f"http:\n  server_port: {PORT}\napi:\nconfig:\nfrontend:\nlovelace:\nlogger:\n  default: warning\nfaux_tel:\n"
    )
    fake = config / "custom_components" / "faux_tel"
    fake.mkdir()
    (fake / "manifest.json").write_text('{"domain": "faux_tel", "name": "Faux", "version": "1.0.0", "dependencies": ["http"]}')
    (fake / "__init__.py").write_text(FAKE)
    out = config / "sortie.txt"
    with out.open("w") as stream:
        process = subprocess.Popen(
            [sys.executable, "-m", "homeassistant", "-c", str(config), *sys.argv[1:]],
            stdout=stream, stderr=subprocess.STDOUT, cwd=config,
        )
        try:
            scenario(process, config / "telephone.txt")
        except BaseException:
            print("--- Fin du journal de Home Assistant\n" + out.read_text()[-4000:])
            raise
        finally:
            process.terminate()
            try:
                process.wait(90)
            except subprocess.TimeoutExpired:
                process.kill()
    check_log(out.read_text())


if __name__ == "__main__":
    run()
