#!/usr/bin/env python3
"""Chaos n°1 — le service paiement s'effondre (tous ses réplicas, SIGKILL) pendant 20 s.

Attendu (cours III : messagerie asynchrone, files durables, ack manuel) :
- l'API continue d'accepter les réservations (202) : le client n'attend pas la banque ;
- les demandes de paiement s'accumulent dans la file durable « paiement.reservations » ;
- au redémarrage, elles sont toutes traitées : aucune réservation perdue ni bloquée.
"""
import sys
import time

from _commun import (
    attendre,
    compose,
    conclure,
    constater,
    file_rabbitmq,
    info,
    jeton_admin,
    nouveau_client,
    nouvel_evenement,
    reserver,
    statut_reservation,
    titre,
)

PANNE_S = 20

titre("Préparation : un événement de 10 places et un client")
evenement = nouvel_evenement(jeton_admin(), "Chaos paiement")
client = nouveau_client("chaos.paiement")

titre(f"Panne : docker compose kill paiement (tous les réplicas) pendant {PANNE_S} s")
compose("kill", "paiement")
debut_panne = time.monotonic()

titre("Pendant la panne : 5 réservations")
reservations = []
for numero in range(1, 6):
    r = reserver(client, evenement, numero)
    reservations.append(r.corps.get("reservation_id"))
    info(f"place {numero} → HTTP {r.code} en {r.duree_ms:.0f} ms")
constater(all(reservations), "les 5 réservations sont acceptées (202) malgré la panne")
# Juste après le SIGKILL, RabbitMQ croit encore les consommateurs vivants et peut leur livrer
# des messages. Non acquittés (ack manuel), ils sont remis en file dès qu'il constate la
# fermeture des connexions, en quelques secondes : livraison « au moins une fois », rien de perdu.
attendre(lambda: file_rabbitmq("paiement.reservations") >= 5, 15)
en_file = file_rabbitmq("paiement.reservations")
constater(en_file >= 5, f"{en_file} demande(s) de paiement en attente dans la file durable")
constater(all(statut_reservation(client, rid) == "EN_ATTENTE_PAIEMENT" for rid in reservations),
          "les réservations attendent leur paiement (EN_ATTENTE_PAIEMENT)")

time.sleep(max(0.0, PANNE_S - (time.monotonic() - debut_panne)))
titre("Rétablissement : docker compose start paiement")
compose("start", "paiement")

finies = attendre(lambda: all(statut_reservation(client, rid) == "CONFIRMEE" for rid in reservations), 60)
constater(finies, "les 5 réservations sont CONFIRMEES après le retour du service")
constater(attendre(lambda: file_rabbitmq("paiement.reservations") == 0, 20), "la file est vidée")
sys.exit(conclure("Panne du service paiement"))
