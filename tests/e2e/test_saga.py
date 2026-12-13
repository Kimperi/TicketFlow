"""Scénarios bout en bout de la saga de réservation (make up && make seed, puis make e2e)."""
import asyncio
import json
import uuid
from urllib.parse import urlparse

import aio_pika
import httpx
from conftest import MAILPIT, RABBITMQ_API, RABBITMQ_URL, attendre, nouvel_utilisateur, reserver, statut_place


def statut_reservation(api, utilisateur, reservation_id):
    return api.get(f"/reservations/{reservation_id}", headers=utilisateur["entetes"]).json()["statut"]


def test_paiement_accepte_place_vendue_et_billet(api, evenement):
    client = nouvel_utilisateur(api, "+accepte")
    r = reserver(api, client, evenement, 1)
    assert r.status_code == 202
    resa = r.json()["reservation_id"]
    attendre(lambda: statut_reservation(api, client, resa) == "CONFIRMEE", "confirmation")
    assert statut_place(api, evenement, 1) == "VENDUE"
    billet = attendre(lambda: (b := api.get(f"/billets/{resa}", headers=client["entetes"])).status_code == 200 and b,
                      "billet PDF")
    assert billet.headers["content-type"] == "application/pdf"
    assert billet.content.startswith(b"%PDF")


def test_paiement_refuse_compensation_place_liberee(api, evenement):
    client = nouvel_utilisateur(api, "+refus")
    r = reserver(api, client, evenement, 2)
    assert r.status_code == 202
    resa = r.json()["reservation_id"]
    attendre(lambda: statut_reservation(api, client, resa) == "ANNULEE", "annulation")
    attendre(lambda: statut_place(api, evenement, 2) == "LIBRE", "libération de la place")
    # La place libérée peut être réservée par quelqu'un d'autre.
    assert reserver(api, nouvel_utilisateur(api, "+accepte"), evenement, 2).status_code == 202


def test_place_deja_prise_409(api, evenement):
    assert reserver(api, nouvel_utilisateur(api, "+accepte"), evenement, 3).status_code == 202
    r = reserver(api, nouvel_utilisateur(api), evenement, 3)
    assert r.status_code == 409


def test_idempotency_key_meme_reponse(api, evenement):
    client = nouvel_utilisateur(api, "+accepte")
    cle = str(uuid.uuid4())
    premiere = reserver(api, client, evenement, 4, cle)
    seconde = reserver(api, client, evenement, 4, cle)
    assert premiere.status_code == seconde.status_code == 202
    assert premiere.json()["reservation_id"] == seconde.json()["reservation_id"]
    assert seconde.headers.get("idempotent-replayed") == "true"
    # Même clé mais autre contenu : refusé.
    assert reserver(api, client, evenement, 5, cle).status_code == 422
    assert len(api.get("/mes-reservations", headers=client["entetes"]).json()) == 1


async def publier(routing_key: str, corps: bytes, message_id: str):
    connexion = await aio_pika.connect_robust(RABBITMQ_URL)
    async with connexion:
        canal = await connexion.channel()
        exchange = await canal.get_exchange("evenements")
        await exchange.publish(aio_pika.Message(body=corps, message_id=message_id,
                                                delivery_mode=aio_pika.DeliveryMode.PERSISTENT), routing_key)


def test_message_duplique_un_seul_effet(api, evenement):
    """Livraison « au moins une fois » + consommateur idempotent : un seul email."""
    email = f"doublon.{uuid.uuid4().hex[:8]}@exemple.ma"
    message = {"message_id": uuid.uuid4().hex, "type": "reservation.confirmee", "correlation_id": "test-doublon",
               "occurred_at": "2027-01-01T00:00:00Z", "payload": {
                   "reservation_id": f"doublon-{uuid.uuid4().hex[:8]}", "evenement_id": evenement, "numero_place": 9,
                   "utilisateur_id": "u-test", "email": email, "nom": "Doublon", "montant_centimes": 3000}}
    corps = json.dumps(message).encode()
    for _ in range(3):  # le même message livré trois fois
        asyncio.run(publier("reservation.confirmee", corps, message["message_id"]))

    def emails():
        r = httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f"to:{email}"})
        return r.json()["messages_count"]
    attendre(lambda: emails() >= 1, "premier email")
    asyncio.run(asyncio.sleep(3))  # laisser le temps aux doublons d'être (non) traités
    assert emails() == 1


def compte_dlq(file: str) -> int:
    url = urlparse(RABBITMQ_URL)  # mêmes identifiants que l'AMQP (générés sur Kubernetes)
    r = httpx.get(f"{RABBITMQ_API}/api/queues/%2F/{file}.dlq", auth=(url.username, url.password))
    return r.json().get("messages", 0) if r.status_code == 200 else 0


def test_message_empoisonne_part_en_dlq():
    """Un message qui fait échouer le consommateur à chaque fois finit dans la DLQ."""
    avant = compte_dlq("paiement.reservations")
    poison = {"message_id": uuid.uuid4().hex, "type": "reservation.creee", "correlation_id": "test-poison",
              "occurred_at": "2027-01-01T00:00:00Z", "payload": {"reservation_id": "poison"}}  # champs manquants
    asyncio.run(publier("reservation.creee", json.dumps(poison).encode(), poison["message_id"]))
    attendre(lambda: compte_dlq("paiement.reservations") > avant, "message en DLQ", delai_s=60, pause_s=1)
