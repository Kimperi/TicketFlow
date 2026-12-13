import asyncio

import pytest

from commun.messagerie import Bus, Message
from commun.resilience import attente_avec_gigue


def test_gigue_reste_dans_les_bornes():
    for tentative in range(10):
        for _ in range(200):
            attente = attente_avec_gigue(tentative, base=0.1, maximum=2)
            assert 0 <= attente <= min(2, 0.1 * 2 ** tentative)


def test_gigue_disperse_les_attentes():
    # Sans gigue, toutes les attentes seraient identiques (tempête de tentatives).
    attentes = {round(attente_avec_gigue(5, base=0.1), 4) for _ in range(100)}
    assert len(attentes) > 50


def test_enveloppe_message_aller_retour():
    m = Message(type="reservation.creee", payload={"evenement_id": "e1", "montant": 5000}, correlation_id="abc")
    copie = Message.depuis_json(m.vers_json(), livraisons=2)
    assert copie.message_id == m.message_id
    assert copie.type == "reservation.creee"
    assert copie.payload == {"evenement_id": "e1", "montant": 5000}
    assert copie.correlation_id == "abc"
    assert copie.livraisons == 2


def test_ready_distingue_dependances_bloquantes_et_informatives():
    from fastapi.testclient import TestClient

    from commun.web import creer_app

    async def ok():
        return None

    async def panne():
        raise ConnectionError("broker injoignable")

    client = TestClient(creer_app("essai", verifications={"postgres": ok}, informations={"rabbitmq": panne}))
    r = client.get("/ready")
    assert r.status_code == 200  # RabbitMQ en panne n'empêche pas de servir (outbox)
    assert r.json()["dependances"]["rabbitmq"].startswith("ko")

    client = TestClient(creer_app("essai", verifications={"postgres": panne}))
    assert client.get("/ready").status_code == 503
    r = client.get("/health", headers={"X-Correlation-Id": "abc123"})
    assert r.headers["x-correlation-id"] == "abc123"


async def test_bus_demarre_sans_rabbitmq_et_ne_bloque_pas():
    # Port fermé : RabbitMQ « en panne » au démarrage du service.
    bus = Bus("amqp://invite:invite@127.0.0.1:1/", "test")
    tache = bus.lancer([("file.test", lambda _m: asyncio.sleep(0), 1)])
    await asyncio.sleep(0.3)
    assert not tache.done()                 # il réessaie en arrière-plan…
    with pytest.raises(RuntimeError):
        await bus.verifier()                # … /ready le signale…
    with pytest.raises(RuntimeError):
        await bus.publier(Message(type="t", payload={"evenement_id": "e"}))  # … l'outbox réessaiera
    await bus.arreter()
    await asyncio.sleep(0)
    assert tache.cancelled()
