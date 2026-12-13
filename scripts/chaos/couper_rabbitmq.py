#!/usr/bin/env python3
"""Chaos n°5 — le broker RabbitMQ s'arrête pendant que les clients réservent.

Attendu (pattern outbox, cours III.3) :
- l'API reste disponible : la réservation et son événement sont écrits dans la MÊME
  transaction locale (table outbox) ; RabbitMQ n'est pas nécessaire pour répondre 202 ;
- les événements s'accumulent dans l'outbox (non publiés) ;
- un service REDÉMARRÉ pendant la panne (nouveau pod, autoscaling) démarre quand même et
  accepte des réservations : il se connecte au broker en arrière-plan ;
- au retour du broker, les services se reconnectent, redéclarent leurs files, le relais
  publie l'outbox et la saga se termine : aucun événement perdu.
"""
import sys
import time

from _commun import (
    attendre,
    compose,
    compose_sortie,
    conclure,
    constater,
    info,
    jeton_admin,
    nouveau_client,
    nouvel_evenement,
    reserver,
    sql,
    statut_reservation,
    titre,
)


def outbox_en_attente() -> int:
    return int(sql("reservation", "SELECT count(*) FROM outbox WHERE publie_a IS NULL"))


titre("Préparation : un événement de 10 places et un client")
evenement = nouvel_evenement(jeton_admin(), "Chaos RabbitMQ")
client = nouveau_client("chaos.rabbitmq")

titre("Panne : docker compose stop rabbitmq")
compose("stop", "rabbitmq")
try:
    titre("Pendant la panne : 3 réservations")
    reservations = []
    for numero in range(1, 4):
        r = reserver(client, evenement, numero)
        reservations.append(r.corps.get("reservation_id"))
        info(f"place {numero} → HTTP {r.code} en {r.duree_ms:.0f} ms")
    constater(all(reservations), "les réservations sont acceptées (202) sans broker")
    time.sleep(1)
    en_attente = outbox_en_attente()
    constater(en_attente >= 3, f"{en_attente} événement(s) conservé(s) dans l'outbox, en attente de publication")

    titre("Pendant la panne : redémarrage du service reservation")
    compose("restart", "reservation")
    def reservation_prete() -> bool:  # tous les réplicas « healthy » (sonde /ready)
        return set(compose_sortie("ps", "--format", "{{.Health}}", "reservation").split()) == {"healthy"}

    constater(attendre(reservation_prete, 60), "reservation (2 réplicas) redémarre et redevient prêt sans RabbitMQ")
    pret = compose_sortie("exec", "-T", "reservation", "python", "-c",
                          "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/ready').read().decode())")
    info(f"/ready : {pret.strip()}")
    r = reserver(client, evenement, 4)
    info(f"place 4 → HTTP {r.code} en {r.duree_ms:.0f} ms")
    constater(r.code == 202, "le service redémarré accepte des réservations")
    reservations.append(r.corps.get("reservation_id"))
finally:
    titre("Rétablissement : docker compose start rabbitmq")
    compose("up", "-d", "--wait", "rabbitmq")

constater(attendre(lambda: outbox_en_attente() == 0, 60), "le relais a publié tout l'outbox")
constater(attendre(lambda: all(statut_reservation(client, rid) == "CONFIRMEE" for rid in reservations), 60),
          "la saga s'est terminée : les 4 réservations sont CONFIRMEES")
sys.exit(conclure("Panne de RabbitMQ"))
