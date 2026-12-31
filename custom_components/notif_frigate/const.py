"""Constantes de l'intégration Notifications Frigate."""

from homeassistant.const import Platform

DOMAIN = "notif_frigate"
VERSION = "1.0.0"
PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]
SUBENTRY_PERSON = "person"

# réglages communs
CONF_PANEL = "panel"
CONF_TOPIC = "topic"

# réglages d'une personne
CONF_PHONES = "phones"
CONF_LABELS = "labels"
CONF_SEVERITY = "severity"
CONF_FINAL = "final"
CONF_PHOTO = "photo"
CONF_SILENCE = "silence"  # minutes
CONF_COOLDOWN = "cooldown"  # secondes
CONF_OUTSIDE = "outside"
CONF_INSIDE = "inside"
GROUPS = (CONF_OUTSIDE, CONF_INSIDE)

# réglages d'un groupe de caméras
CONF_CAMERAS = "cameras"
CONF_MODES = "modes"
CONF_PERSONS = "persons"
CONF_START = "start"
CONF_END = "end"
CONF_MATCH = "match"
CONF_ZONES = "zones"  # « caméra/zone »

PERSON_DEFAULTS = {
    CONF_PHONES: [], CONF_LABELS: ["person"], CONF_SEVERITY: "all", CONF_FINAL: "clip", CONF_PHOTO: "thumbnail",
    CONF_SILENCE: 30, CONF_COOLDOWN: 0,
}
GROUP_DEFAULTS = {
    CONF_CAMERAS: [], CONF_MODES: [], CONF_PERSONS: [], CONF_START: "", CONF_END: "", CONF_MATCH: "all", CONF_ZONES: [],
}

MODES = {
    "disarmed": "désarmée", "armed_away": "en mode Absent", "armed_night": "en mode Nuit",
    "armed_home": "en mode Présent", "armed_vacation": "en mode Vacances",
}
PHOTOS = {
    "thumbnail": "thumbnail.jpg", "snapshot": "snapshot.jpg", "crop": "snapshot.jpg?crop=1",
    "box": "snapshot.jpg?bbox=1",
}
LABELS = {
    "person": "Personne", "car": "Voiture", "dog": "Chien", "cat": "Chat", "bicycle": "Vélo", "motorcycle": "Moto",
    "package": "Colis", "bird": "Oiseau", "truck": "Camion", "bus": "Bus", "license_plate": "Plaque",
}
FEMININE = {"person", "car", "motorcycle", "license_plate"}
# Frigate n'accepte pas les accents dans les noms de caméras
ACCENTS = {
    "cote": "côté", "arriere": "arrière", "entree": "entrée", "allee": "allée", "derriere": "derrière",
    "etage": "étage", "exterieur": "extérieur", "exterieure": "extérieure",
    "interieur": "intérieur", "interieure": "intérieure", "cloture": "clôture", "veranda": "véranda",
    "bebe": "bébé",
}

ACTION_SILENCE = "NOTIF_FRIGATE_SILENCE"
ACTION_RESUME = "NOTIF_FRIGATE_REACTIVER"
FINAL_DELAY = 5  # secondes laissées à Frigate pour écrire le clip
RETRY_DELAY = 10  # secondes avant un second et dernier essai si le clip n'est pas prêt
CLIP_MAX = 45  # secondes ; au-delà le clip risque de dépasser les 50 Mo permis dans une notification
FORGET = 6 * 3600  # une détection dont la fin n'arrive jamais est oubliée
HISTORY = 20
