"""Service paiement : banque simulée.

Consomme reservation.creee (work queue : plusieurs réplicas se partagent la file) et publie
paiement.accepte ou paiement.refuse. Consomme aussi paiement.rembourser (compensation de la saga).

Cartes de test (comme chez les vrais prestataires) : un email contenant « +refus » est
toujours refusé, « +accepte » toujours accepté ; sinon refus aléatoire avec TAUX_ECHEC.
"""
import asyncio
import logging
import random
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import HTTPException
from prometheus_client import Counter

from commun.config import env, env_float, env_int
from commun.db import creer_pool, traiter_une_fois
from commun.logs import configurer_logs, log
from commun.messagerie import Bus, Message
from commun.outbox import RelaisOutbox, ajouter_evenement
from commun.web import creer_app

configurer_logs("paiement")
logger = logging.getLogger("paiement")

DATABASE_URL = env("DATABASE_URL", "postgresql://paiement:paiement@localhost:5432/paiement")
RABBITMQ_URL = env("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
TAUX_ECHEC = env_float("TAUX_ECHEC", 0.2)
LATENCE_MIN_S = env_float("LATENCE_MIN_S", 0.1)
LATENCE_MAX_S = env_float("LATENCE_MAX_S", 0.8)

PAIEMENTS = Counter("paiements_total", "Paiements traités", ["resultat"])
etat: dict = {}


def decision_banque(email: str) -> tuple[bool, str | None]:
    if "+refus" in email:
        return False, "carte refusée (carte de test)"
    if "+accepte" in email:
        return True, None
    if random.random() < TAUX_ECHEC:
        return False, random.choice(["fonds insuffisants", "carte expirée", "refus de la banque"])
    return True, None


async def sur_reservation_creee(message: Message) -> None:
    p = message.payload
    # Appel à la « banque » : lent, fait HORS transaction pour ne pas garder de connexion.
    await asyncio.sleep(random.uniform(LATENCE_MIN_S, LATENCE_MAX_S))
    accepte, raison = decision_banque(p.get("email", ""))

    async def enregistrer(conn):
        paiement_id = await conn.fetchval(
            "INSERT INTO paiements (reservation_id, evenement_id, montant_centimes, statut, raison) "
            "VALUES ($1, $2::uuid, $3, $4, $5) ON CONFLICT (reservation_id) DO NOTHING RETURNING id",
            p["reservation_id"], p["evenement_id"], p["montant_centimes"], "ACCEPTE" if accepte else "REFUSE", raison)
        if paiement_id is None:
            return  # déjà payé (message dupliqué)
        type_ = "paiement.accepte" if accepte else "paiement.refuse"
        await ajouter_evenement(conn, type_, {
            "reservation_id": p["reservation_id"], "evenement_id": p["evenement_id"],
            "montant_centimes": p["montant_centimes"], "paiement_id": str(paiement_id), "raison": raison})
        PAIEMENTS.labels("accepte" if accepte else "refuse").inc()
        log(logger, logging.INFO, "paiement traité", reservation_id=p["reservation_id"],
            accepte=accepte, raison=raison)

    await traiter_une_fois(etat["pool"], message.message_id, enregistrer)


async def sur_remboursement(message: Message) -> None:
    p = message.payload

    async def rembourser(conn):
        ligne = await conn.fetchrow(
            "UPDATE paiements SET statut = 'REMBOURSE', raison = $2, maj_a = now() "
            "WHERE reservation_id = $1 AND statut = 'ACCEPTE' RETURNING id, montant_centimes",
            p["reservation_id"], p.get("raison"))
        if ligne:
            await ajouter_evenement(conn, "paiement.rembourse", {
                "reservation_id": p["reservation_id"], "evenement_id": p["evenement_id"],
                "montant_centimes": ligne["montant_centimes"], "paiement_id": str(ligne["id"])})
            PAIEMENTS.labels("rembourse").inc()
            log(logger, logging.INFO, "paiement remboursé", reservation_id=p["reservation_id"])

    await traiter_une_fois(etat["pool"], message.message_id, rembourser)


async def aiguiller(message: Message) -> None:
    if message.type == "reservation.creee":
        await sur_reservation_creee(message)
    elif message.type == "paiement.rembourser":
        await sur_remboursement(message)


@asynccontextmanager
async def lifespan(_app):
    etat["pool"] = await creer_pool(DATABASE_URL, Path(__file__).with_name("schema.sql"), max_size=20)
    etat["bus"] = Bus(RABBITMQ_URL, "paiement")
    # prefetch > 1 : la « banque » est lente (latence simulée), on traite plusieurs paiements à la fois.
    etat["bus"].lancer([("paiement.reservations", aiguiller, env_int("PREFETCH", 20))])
    tache = asyncio.create_task(RelaisOutbox(etat["pool"], etat["bus"]).boucle())
    yield
    tache.cancel()
    await etat["bus"].arreter()
    await etat["pool"].close()


async def verifier_base():
    await etat["pool"].fetchval("SELECT 1")


app = creer_app("paiement", lifespan=lifespan,
                verifications={"postgres": verifier_base, "rabbitmq": lambda: etat["bus"].verifier()})


@app.get("/paiements/{reservation_id}")
async def lire_paiement(reservation_id: str):
    ligne = await etat["pool"].fetchrow("SELECT * FROM paiements WHERE reservation_id = $1", reservation_id)
    if not ligne:
        raise HTTPException(404, "Aucun paiement pour cette réservation")
    return {k: (str(v) if k in ("id", "evenement_id", "cree_a", "maj_a") else v) for k, v in dict(ligne).items()}
