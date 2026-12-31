# Notifications Frigate pour Home Assistant

Les détections de Frigate sur le téléphone : la photo tout de suite, puis le clip à la fin. Chaque personne a ses propres caméras, conditions et silences.

## Installation avec HACS

Il faut d'abord l'intégration [Frigate](https://github.com/blakeblackshear/frigate-hass-integration), l'intégration MQTT et l'application Home Assistant sur le téléphone. Dans les options de l'intégration Frigate, l'accès aux notifications sans authentification doit rester activé (il l'est au départ).

[![Ouvrir dans HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Zeyik77&repository=ha-notif-frigate&category=integration)

1. Toucher le bouton, ou dans HACS : menu ⋮ → Dépôts personnalisés, coller `https://github.com/Zeyik77/ha-notif-frigate`, type **Intégration**.
2. Télécharger **Notifications Frigate**, puis redémarrer Home Assistant.
3. Paramètres → Appareils et services → Ajouter une intégration → **Notifications Frigate**. La première personne se règle dans la foulée.
4. Sur la page de l'intégration, **Ajouter une personne** pour les suivantes.
5. Désactiver les anciennes automatisations de notification, sinon chaque détection arrive deux fois.

## Réglages

Chaque personne a deux groupes de caméras, extérieures et intérieures, avec leurs propres conditions :

| Condition | Effet |
|---|---|
| Alarme | seulement dans les modes choisis |
| Présence | seulement quand les personnes choisies sont toutes absentes |
| Horaires | une plage, qui peut passer minuit |
| Zones | seulement si l'objet entre dans une des zones choisies de la caméra |

Alarme, présence et horaires se combinent : toutes à la fois, ou une seule suffit. Une condition vide ne compte pas. Les zones s'ajoutent toujours.

Se règlent aussi par personne : objets signalés, alertes seulement ou aussi les détections, type de photo, clip ou aperçu animé, durée du bouton Silence, délai minimum entre deux notifications.

## Fonctionnement

- **Une notification par détection** : la photo sonne, puis le clip la remplace sans son. Au-delà de 45 secondes, l'aperçu animé remplace le clip, trop lourd ; toucher la notification ouvre le clip entier. Si le clip manque ou si l'iPhone ne sait pas le lire, la photo reste.
- **Noms des caméras** : les accents des mots courants sont remis (Cote devient Côté). Pour un autre nom, renommer l'entité de la caméra dans Home Assistant.
- **Icône de caméra** à la place du logo de Home Assistant, avec une version récente de l'application iPhone.
- **Voir en direct** ouvre la caméra dans l'application.
- **Silence** ne coupe que cette caméra, pour cette personne, et tient après un redémarrage.
- **Les conditions sont vérifiées au début de la détection** : partir de chez soi ne déclenche pas de notification en cours de route.
- **Dans le doute, prévenir** : si l'alarme ne répond plus, sa condition est considérée comme remplie. Si l'alarme sonne, les conditions sont ignorées pour les groupes qui dépendent de l'alarme.

## Entités

| Nom | Contenu |
|---|---|
| `switch.notif_frigate_<nom>` | Coupe toutes les notifications de la personne ; les rétablir lève aussi les silences |
| `button.notif_frigate_<nom>_essai` | Envoie une notification d'essai |
| `sensor.notif_frigate_<nom>_derniere_detection` | « Envoyée », la raison du refus ou celle d'un clip manquant ; attribut `historique` avec les 20 dernières |

## Publier une nouvelle version

Changer le numéro dans `manifest.json` et `const.py`, compléter `CHANGELOG.md`, puis pousser sur `main` : la version est publiée si les vérifications passent.
