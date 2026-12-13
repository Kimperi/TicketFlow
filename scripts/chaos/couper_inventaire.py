#!/usr/bin/env python3
"""Chaos n°2 — l'inventaire (source de vérité des places, choix CP) tombe complètement.

Attendu :
- catalogue (choix AP) : le plan des places reste consultable depuis le cache Redis,
  marqué « disponibilite_approximative » (repli / fallback, cours V.3) ;
- reservation : refus PROPRE en 503 (jamais de survente « à l'aveugle ») ;
- gateway : après DISJONCTEUR_SEUIL échecs, le disjoncteur s'OUVRE et répond 503
  immédiatement, sans solliciter un service en difficulté (cours V.3) ;
- au retour de l'inventaire, après DISJONCTEUR_DELAI_S, un appel d'essai (semi-ouvert)
  referme le disjoncteur.
"""
import os
import sys
import time

from _commun import (
    attendre,
    compose,
    conclure,
    constater,
    info,
    jeton_admin,
    metrique_gateway,
    nouveau_client,
    nouvel_evenement,
    requete,
    reserver,
    titre,
)

ETATS = {0: "FERMÉ", 1: "SEMI-OUVERT", 2: "OUVERT"}


def etat_disjoncteur() -> str:
    return ETATS.get(int(metrique_gateway("disjoncteur_etat", 'cible="reservation"') or 0), "?")


titre("Préparation : un événement de 10 places, plan mis en cache")
evenement = nouvel_evenement(jeton_admin(), "Chaos inventaire")
client = nouveau_client("chaos.inventaire")
requete("GET", f"/api/evenements/{evenement}/places")
info(f"disjoncteur « reservation » : {etat_disjoncteur()}")

titre("Panne : docker compose kill inventaire (tous les réplicas)")
compose("kill", "inventaire")

titre("Lecture du plan (catalogue, AP)")
r = requete("GET", f"/api/evenements/{evenement}/places")
constater(r.code == 200 and r.corps.get("disponibilite_approximative") is True,
          f"plan servi depuis le cache, marqué approximatif (HTTP {r.code}, {r.duree_ms:.0f} ms)")

titre("Tentatives de réservation (reservation, CP)")
codes = []
for numero in range(1, 9):
    r = reserver(client, evenement, numero)
    codes.append(r.code)
    info(f"tentative {numero} → HTTP {r.code} en {r.duree_ms:5.0f} ms : {r.corps.get('detail', '')}")
constater(all(c == 503 for c in codes), "toutes refusées proprement en 503 (aucune place vendue à l'aveugle)")
etat = etat_disjoncteur()
constater(etat == "OUVERT", f"disjoncteur de la gateway : {etat}")

titre("Rétablissement : docker compose start inventaire")
compose("up", "-d", "--wait", "inventaire")
info(f"attente de la fin du délai d'ouverture (DISJONCTEUR_DELAI_S = {os.environ.get('DISJONCTEUR_DELAI_S', 15)} s)…")
debut = time.monotonic()
reussie = attendre(lambda: reserver(client, evenement, 10).code == 202, 60, pas_s=2)
constater(reussie, f"réservation de nouveau acceptée après {time.monotonic() - debut:.0f} s")
constater(etat_disjoncteur() == "FERMÉ", "appel d'essai réussi : le disjoncteur s'est refermé")
sys.exit(conclure("Panne de l'inventaire"))
