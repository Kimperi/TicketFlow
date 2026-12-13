"""Tests d'intégration contre un vrai PostgreSQL et un vrai cluster etcd (make up-infra)."""
import asyncio
import os
import uuid

import pytest

from app import depot
from app.verrou import VerrouEtcd, VerrouOccupe
from commun.db import creer_pool

DSN = os.getenv("INVENTAIRE_DSN", "postgresql://inventaire:inventaire@localhost:5432/inventaire")
ETCD = os.getenv("ETCD_ENDPOINTS", "http://localhost:2379").split(",")
SCHEMA = os.path.join(os.path.dirname(__file__), "..", "..", "app", "schema.sql")


@pytest.fixture
async def pool():
    from pathlib import Path
    p = await creer_pool(DSN, Path(SCHEMA), max_size=50)
    yield p
    await p.close()


@pytest.fixture
async def evenement(pool):
    evenement_id = str(uuid.uuid4())
    async with pool.acquire() as conn:
        await depot.creer_places(conn, evenement_id, 5, 5000)
    yield evenement_id
    await pool.execute("DELETE FROM places WHERE evenement_id = $1::uuid", evenement_id)


async def tenter(pool, verrou, evenement_id, numero):
    """Le même chemin que BloquerPlace : verrou etcd puis UPDATE conditionnel."""
    reservation_id = uuid.uuid4().hex
    try:
        async with verrou.verrouiller(f"/ticketflow/test/{evenement_id}/{numero}", essais=1) as jeton:
            await depot.bloquer(pool, evenement_id, numero, reservation_id, 60, jeton)
            return reservation_id
    except (VerrouOccupe, depot.PlaceIndisponible, depot.JetonPerime):
        return None


async def test_200_clients_sur_la_meme_place_un_seul_gagnant(pool, evenement):
    verrou = VerrouEtcd(ETCD)
    resultats = await asyncio.gather(*(tenter(pool, verrou, evenement, 1) for _ in range(200)))
    gagnants = [r for r in resultats if r]
    assert len(gagnants) == 1
    ligne = await pool.fetchrow(
        "SELECT statut, reservation_id FROM places WHERE evenement_id = $1::uuid AND numero = 1", evenement)
    assert ligne["statut"] == "BLOQUEE" and ligne["reservation_id"] == gagnants[0]
    await verrou.fermer()


async def test_200_clients_sans_verrou_la_base_garde_un_seul_gagnant(pool, evenement):
    """Même si le verrou etcd était contourné, l'UPDATE conditionnel n'autorise qu'un gagnant."""
    async def sans_verrou(jeton):
        try:
            await depot.bloquer(pool, evenement, 2, uuid.uuid4().hex, 60, jeton)
            return True
        except (depot.PlaceIndisponible, depot.JetonPerime):
            return False
    resultats = await asyncio.gather(*(sans_verrou(1000 + i) for i in range(200)))
    assert sum(resultats) == 1


async def test_client_reveille_avec_un_vieux_jeton_est_refuse(pool, evenement):
    # Le client A obtient le jeton 10, puis se fige (pause GC) : son bail expire.
    # Le client B obtient le jeton 11, bloque la place, puis la réservation est annulée.
    await depot.bloquer(pool, evenement, 3, "client-B", 60, 11)
    await depot.liberer(pool, evenement, 3, "client-B")
    # A se réveille et tente d'écrire avec son jeton 10 : refusé, alors que la place est LIBRE.
    with pytest.raises(depot.JetonPerime):
        await depot.bloquer(pool, evenement, 3, "client-A", 60, 10)
    # Un client avec un jeton plus récent réussit.
    blocage = await depot.bloquer(pool, evenement, 3, "client-C", 60, 12)
    assert blocage.numero == 3


async def test_bloquer_est_idempotent_pour_la_meme_reservation(pool, evenement):
    premier = await depot.bloquer(pool, evenement, 4, "resa-1", 60, 50)
    second = await depot.bloquer(pool, evenement, 4, "resa-1", 60, 51)  # nouvelle tentative du client
    assert premier.place_id == second.place_id


async def test_vendre_apres_expiration_est_refuse(pool, evenement):
    await depot.bloquer(pool, evenement, 5, "resa-lente", 60, 60)
    await pool.execute("UPDATE places SET expire_a = now() - interval '1 second' "
                       "WHERE evenement_id = $1::uuid AND numero = 5", evenement)
    with pytest.raises(depot.PlaceIndisponible):
        await depot.vendre(pool, evenement, 5, "resa-lente")
    assert await depot.liberer_expirees(pool) >= 1
