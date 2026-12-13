#!/usr/bin/env python3
"""Chaos n°3 — le réseau entre reservation et inventaire devient lent (toxiproxy).

Attendu (cours V.3 : timeouts) :
- latence modérée (300 ms) : les réservations passent, simplement plus lentement ;
- latence extrême (3 s) : la deadline gRPC (INVENTAIRE_DEADLINE_S = 1,5 s) coupe l'appel ;
  le client reçoit un 503 en ~1,5 s au lieu de rester bloqué ;
- « délai dépassé » ≠ « échec » : l'inventaire a peut-être bloqué la place. La compensation
  différée (LibererPlace) la libère : aucune place ne reste bloquée pour rien.
"""
import json
import sys
import time
import urllib.request

from _commun import (
    TOXIPROXY_API,
    attendre,
    compose,
    conclure,
    constater,
    info,
    jeton_admin,
    nouveau_client,
    nouvel_evenement,
    reserver,
    statut_place,
    titre,
)


def toxiproxy(methode: str, chemin: str, corps: dict | None = None) -> None:
    req = urllib.request.Request(TOXIPROXY_API + chemin, method=methode,
                                 data=json.dumps(corps).encode() if corps else None)
    req.add_header("Content-Type", "application/json")
    urllib.request.urlopen(req, timeout=5).read()


def latence(ms: int) -> None:
    """Ajoute `ms` de latence sur chaque réponse de l'inventaire (0 = supprime la latence)."""
    try:
        toxiproxy("DELETE", "/proxies/inventaire/toxics/latence")
    except OSError:
        pass  # pas de latence en place
    if ms:
        toxiproxy("POST", "/proxies/inventaire/toxics",
                  {"name": "latence", "type": "latency", "stream": "downstream", "attributes": {"latency": ms}})


titre("Préparation : reservation passe par toxiproxy pour joindre l'inventaire")
compose("up", "-d", "--no-deps", "--wait", "reservation", env={"RESERVATION_VIA": "toxiproxy:50052"})
evenement = nouvel_evenement(jeton_admin(), "Chaos latence")
client = nouveau_client("chaos.latence")

try:
    titre("Référence : réseau normal")
    r = reserver(client, evenement, 1)
    info(f"place 1 → HTTP {r.code} en {r.duree_ms:.0f} ms")
    constater(r.code == 202, "réservation acceptée")

    titre("Latence modérée : +300 ms sur chaque réponse de l'inventaire")
    latence(300)
    r = reserver(client, evenement, 2)
    info(f"place 2 → HTTP {r.code} en {r.duree_ms:.0f} ms")
    constater(r.code == 202 and r.duree_ms >= 300, "réservation acceptée, plus lentement")

    titre("Latence extrême : +3 000 ms (au-delà de la deadline gRPC de 1,5 s)")
    latence(3000)
    r = reserver(client, evenement, 3)
    info(f"place 3 → HTTP {r.code} en {r.duree_ms:.0f} ms : {r.corps.get('detail', '')}")
    constater(r.code == 503 and r.duree_ms < 2500, "la deadline coupe l'appel : 503 rapide, rien ne reste bloqué")
finally:
    titre("Rétablissement : suppression de la latence, reservation rebranchée en direct")
    latence(0)

time.sleep(1)
info(f"place 3 juste après la panne : {statut_place(evenement, 3)} (le blocage a peut-être abouti)")
constater(attendre(lambda: statut_place(evenement, 3) == "LIBRE", 20),
          "la compensation différée a libéré la place 3")
compose("up", "-d", "--no-deps", "--wait", "reservation")
constater(reserver(client, evenement, 4).code == 202, "réservations de nouveau rapides et acceptées")
sys.exit(conclure("Latence réseau vers l'inventaire"))
