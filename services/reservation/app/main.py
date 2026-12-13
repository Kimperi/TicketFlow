"""Service reservation : point de départ de la saga de réservation.

POST /reservations
  1. clé d'idempotence (Idempotency-Key) : un POST rejoué ne crée pas de doublon ;
  2. BloquerPlace en gRPC (deadline INVENTAIRE_DEADLINE_S = 1,5 s, nouvelles tentatives avec gigue) ;
  3. transaction locale : réservation EN_ATTENTE_PAIEMENT + événement reservation.creee
     dans l'outbox + réponse mémorisée pour la clé d'idempotence ;
  4. réponse 202 Accepted : la suite (paiement, confirmation) est asynchrone.
"""
import asyncio
import hashlib
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from uuid import UUID

import grpc
from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from commun.client_inventaire import ClientInventaire
from commun.config import env, env_float, env_int
from commun.db import creer_pool
from commun.logs import configurer_logs, log
from commun.messagerie import Bus
from commun.outbox import RelaisOutbox, ajouter_evenement
from commun.resilience import attente_avec_gigue
from commun.web import creer_app

from .saga import Saga

configurer_logs("reservation")
logger = logging.getLogger("reservation")

DATABASE_URL = env("DATABASE_URL", "postgresql://reservation:reservation@localhost:5432/reservation")
RABBITMQ_URL = env("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
INVENTAIRE_GRPC = env("INVENTAIRE_GRPC", "localhost:50051")
INVENTAIRE_DEADLINE_S = env_float("INVENTAIRE_DEADLINE_S", 1.5)
DUREE_BLOCAGE_S = env_int("DUREE_BLOCAGE_S", 600)

etat: dict = {}


async def boucle_expiration(saga: Saga) -> None:
    while True:
        try:
            n = await saga.expirer()
            if n:
                log(logger, logging.INFO, "réservations expirées annulées", nombre=n)
        except Exception as exc:  # noqa: BLE001
            log(logger, logging.WARNING, "échec de l'expiration", erreur=repr(exc))
        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(_app):
    etat["pool"] = await creer_pool(DATABASE_URL, Path(__file__).with_name("schema.sql"), max_size=20)
    etat["inventaire"] = ClientInventaire(INVENTAIRE_GRPC, deadline_s=INVENTAIRE_DEADLINE_S, tentatives=3)
    etat["bus"] = Bus(RABBITMQ_URL, "reservation")
    saga = Saga(etat["pool"], etat["inventaire"])
    # Connexion en arrière-plan : les réservations sont acceptées même sans RabbitMQ (outbox).
    etat["bus"].lancer([("reservation.paiements", saga.sur_paiement, env_int("PREFETCH", 10))])
    taches = [asyncio.create_task(RelaisOutbox(etat["pool"], etat["bus"]).boucle()),
              asyncio.create_task(boucle_expiration(saga))]
    yield
    for tache in taches:
        tache.cancel()
    await etat["bus"].arreter()
    await etat["inventaire"].fermer()
    await etat["pool"].close()


async def verifier_base():
    await etat["pool"].fetchval("SELECT 1")


app = creer_app("reservation", lifespan=lifespan,
                verifications={"postgres": verifier_base},
                informations={"rabbitmq": lambda: etat["bus"].verifier()})


class DemandeReservation(BaseModel):
    evenement_id: UUID
    numero_place: int = Field(ge=1, le=50000)


def serialiser(r) -> dict:
    return {
        "reservation_id": r["id"], "evenement_id": str(r["evenement_id"]), "numero_place": r["numero_place"],
        "montant_dh": r["montant_centimes"] / 100, "statut": r["statut"], "raison": r["raison"],
        "expire_a": r["expire_a"].isoformat(), "cree_a": r["cree_a"].isoformat(),
    }


ERREURS_GRPC = {
    grpc.StatusCode.FAILED_PRECONDITION: (409, "Cette place n'est plus disponible"),
    grpc.StatusCode.ABORTED: (409, "Cette place est en cours de réservation par un autre client"),
    grpc.StatusCode.NOT_FOUND: (404, "Place introuvable"),
    grpc.StatusCode.INVALID_ARGUMENT: (422, "Requête invalide"),
}


def compenser_plus_tard(evenement_id: str, numero: int, reservation_id: str) -> None:
    async def liberer():
        for tentative in range(4):
            await asyncio.sleep(1 + attente_avec_gigue(tentative, base=0.5, maximum=5))
            try:
                await etat["inventaire"].liberer_place(evenement_id, numero, reservation_id)
                return
            except grpc.aio.AioRpcError:
                continue  # l'expiration du blocage reste le filet de sécurité ultime
    tache = asyncio.create_task(liberer())
    COMPENSATIONS.add(tache)  # référence forte, sinon la tâche peut être ramassée par le GC
    tache.add_done_callback(COMPENSATIONS.discard)


COMPENSATIONS: set[asyncio.Task] = set()


@app.post("/reservations", status_code=202)
async def creer_reservation(corps: DemandeReservation,
                            idempotency_key: str = Header(min_length=8, max_length=100),
                            x_utilisateur_id: str = Header(), x_utilisateur_email: str = Header(),
                            x_utilisateur_nom: str = Header("")):
    pool = etat["pool"]
    empreinte = hashlib.sha256(corps.model_dump_json().encode()).hexdigest()

    # 1. Clé d'idempotence : on « réserve » la clé avant tout traitement.
    nouvelle = await pool.fetchval(
        "INSERT INTO cles_idempotence (utilisateur_id, cle, empreinte) VALUES ($1, $2, $3) "
        "ON CONFLICT DO NOTHING RETURNING true", x_utilisateur_id, idempotency_key, empreinte)
    if not nouvelle:
        existante = await pool.fetchrow("SELECT * FROM cles_idempotence WHERE utilisateur_id = $1 AND cle = $2",
                                        x_utilisateur_id, idempotency_key)
        if existante["empreinte"] != empreinte:
            raise HTTPException(422, "Idempotency-Key déjà utilisée pour une autre requête")
        if existante["code"] is None:
            return JSONResponse({"detail": "Requête identique en cours de traitement"}, 409,
                                headers={"Retry-After": "1"})
        log(logger, logging.INFO, "requête rejouée, réponse mémorisée renvoyée", cle=idempotency_key)
        return JSONResponse(json.loads(existante["reponse"]), existante["code"],
                            headers={"Idempotent-Replayed": "true"})

    async def memoriser(code: int, reponse: dict, conn=None):
        await (conn or pool).execute(
            "UPDATE cles_idempotence SET code = $3, reponse = $4::jsonb WHERE utilisateur_id = $1 AND cle = $2",
            x_utilisateur_id, idempotency_key, code, json.dumps(reponse))
        return JSONResponse(reponse, code)

    async def oublier_cle():
        # Erreur serveur : on libère la clé pour que le client puisse réessayer.
        await pool.execute("DELETE FROM cles_idempotence WHERE utilisateur_id = $1 AND cle = $2",
                           x_utilisateur_id, idempotency_key)

    # 2. Blocage de la place auprès de l'inventaire (gRPC).
    reservation_id = uuid.uuid4().hex
    evenement_id = str(corps.evenement_id)
    try:
        blocage = await etat["inventaire"].bloquer_place(evenement_id, corps.numero_place, reservation_id,
                                                         DUREE_BLOCAGE_S)
    except grpc.aio.AioRpcError as err:
        if err.code() in ERREURS_GRPC:
            code, message = ERREURS_GRPC[err.code()]
            return await memoriser(code, {"detail": message, "numero_place": corps.numero_place})
        await oublier_cle()
        # Délai dépassé ≠ échec : l'inventaire a PEUT-ÊTRE bloqué la place. On compense en
        # arrière-plan (LibererPlace est idempotent et ne libère que pour CETTE réservation).
        compenser_plus_tard(evenement_id, corps.numero_place, reservation_id)
        log(logger, logging.WARNING, "inventaire indisponible", code=err.code().name)
        return JSONResponse({"detail": "Inventaire momentanément indisponible, réessayez"}, 503,
                            headers={"Retry-After": "2"})
    except Exception:
        await oublier_cle()
        raise

    # 3. Transaction locale : réservation + événement (outbox) + réponse mémorisée.
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                r = await conn.fetchrow(
                    "INSERT INTO reservations (id, utilisateur_id, email, nom, evenement_id, numero_place, "
                    "montant_centimes, statut, expire_a) VALUES ($1, $2, $3, $4, $5, $6, $7, "
                    "'EN_ATTENTE_PAIEMENT', $8::timestamptz) RETURNING *",
                    reservation_id, x_utilisateur_id, x_utilisateur_email, x_utilisateur_nom, corps.evenement_id,
                    corps.numero_place, blocage.prix_centimes, datetime.fromisoformat(blocage.expire_a))
                await ajouter_evenement(conn, "reservation.creee", {
                    "reservation_id": reservation_id, "evenement_id": evenement_id,
                    "numero_place": corps.numero_place, "utilisateur_id": x_utilisateur_id,
                    "email": x_utilisateur_email, "nom": x_utilisateur_nom,
                    "montant_centimes": blocage.prix_centimes})
                reponse = await memoriser(202, serialiser(r), conn)
    except Exception:
        # Compensation immédiate : la place ne doit pas rester bloquée pour rien.
        await oublier_cle()
        try:
            await etat["inventaire"].liberer_place(evenement_id, corps.numero_place, reservation_id)
        except grpc.aio.AioRpcError:
            pass  # l'expiration côté inventaire servira de filet de sécurité
        raise
    log(logger, logging.INFO, "réservation créée", reservation_id=reservation_id, place=corps.numero_place)
    return reponse


@app.get("/reservations/{reservation_id}")
async def lire_reservation(reservation_id: str, x_utilisateur_id: str = Header(),
                           x_utilisateur_role: str = Header("client")):
    r = await etat["pool"].fetchrow("SELECT * FROM reservations WHERE id = $1", reservation_id)
    if not r or (r["utilisateur_id"] != x_utilisateur_id and x_utilisateur_role != "admin"):
        raise HTTPException(404, "Réservation introuvable")
    return serialiser(r)


@app.get("/mes-reservations")
async def mes_reservations(x_utilisateur_id: str = Header()):
    lignes = await etat["pool"].fetch(
        "SELECT * FROM reservations WHERE utilisateur_id = $1 ORDER BY cree_a DESC LIMIT 100", x_utilisateur_id)
    return [serialiser(r) for r in lignes]
