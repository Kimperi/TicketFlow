"""Service catalogue : événements, lieux, prix. Choix AP (cours IV.1).

Une description ou un prix affiché vieux de 30 secondes n'est pas grave : on privilégie
la disponibilité et la latence avec un cache Redis.

Le plan des places vient de l'inventaire (gRPC). Si l'inventaire est en panne, on
renvoie la dernière version connue depuis le cache avec « disponibilite_approximative »
(réponse de repli, cours V.3) plutôt qu'une erreur.
"""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from uuid import UUID

import grpc
import redis.asyncio as redis
from fastapi import Header, HTTPException
from pydantic import BaseModel, Field

from commun.client_inventaire import ClientInventaire
from commun.config import env, env_int
from commun.db import creer_pool
from commun.logs import configurer_logs, log
from commun.messagerie import Bus
from commun.outbox import RelaisOutbox, ajouter_evenement
from commun.web import creer_app

configurer_logs("catalogue")
logger = logging.getLogger("catalogue")

DATABASE_URL = env("DATABASE_URL", "postgresql://catalogue:catalogue@localhost:5432/catalogue")
REDIS_URL = env("REDIS_URL", "redis://localhost:6379/0")
RABBITMQ_URL = env("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
INVENTAIRE_GRPC = env("INVENTAIRE_GRPC", "localhost:50051")
CACHE_TTL_S = env_int("CACHE_TTL_S", 30)

etat: dict = {}


@asynccontextmanager
async def lifespan(_app):
    # Cloisons (cours V.3) : pools séparés par dépendance (base, cache, gRPC) pour qu'une
    # dépendance lente n'épuise pas les ressources des autres.
    etat["pool"] = await creer_pool(DATABASE_URL, Path(__file__).with_name("schema.sql"), max_size=10)
    etat["redis"] = redis.from_url(REDIS_URL, decode_responses=True, max_connections=50)
    etat["inventaire"] = ClientInventaire(INVENTAIRE_GRPC)
    etat["bus"] = Bus(RABBITMQ_URL, "catalogue")
    etat["bus"].lancer()  # connexion en arrière-plan : on démarre même sans RabbitMQ
    tache = asyncio.create_task(RelaisOutbox(etat["pool"], etat["bus"]).boucle())
    yield
    tache.cancel()
    await etat["bus"].arreter()
    await etat["inventaire"].fermer()
    await etat["redis"].aclose()
    await etat["pool"].close()


async def verifier_base():
    await etat["pool"].fetchval("SELECT 1")


async def verifier_redis():
    await etat["redis"].ping()


app = creer_app("catalogue", lifespan=lifespan, verifications={"postgres": verifier_base, "redis": verifier_redis},
                informations={"rabbitmq": lambda: etat["bus"].verifier()})


class NouvelEvenement(BaseModel):
    nom: str = Field(min_length=1, max_length=200)
    lieu: str = Field(min_length=1, max_length=200)
    date_evenement: datetime
    prix_dh: float = Field(ge=0, le=100000)
    nombre_places: int = Field(ge=1, le=50000)
    description: str = ""


def serialiser(ligne) -> dict:
    return {
        "id": str(ligne["id"]), "nom": ligne["nom"], "lieu": ligne["lieu"],
        "date_evenement": ligne["date_evenement"].isoformat(),
        "prix_dh": ligne["prix_centimes"] / 100, "nombre_places": ligne["nombre_places"],
        "description": ligne["description"],
    }


@app.post("/evenements", status_code=201)
async def creer_evenement(corps: NouvelEvenement, x_utilisateur_role: str = Header("client")):
    if x_utilisateur_role != "admin":
        raise HTTPException(403, "Réservé aux administrateurs")
    async with etat["pool"].acquire() as conn:
        async with conn.transaction():
            ligne = await conn.fetchrow(
                "INSERT INTO evenements (nom, lieu, date_evenement, prix_centimes, nombre_places, description) "
                "VALUES ($1, $2, $3, $4, $5, $6) RETURNING *",
                corps.nom, corps.lieu, corps.date_evenement, round(corps.prix_dh * 100),
                corps.nombre_places, corps.description)
            evenement = serialiser(ligne)
            # Même transaction que l'INSERT : pattern outbox. L'inventaire créera les places.
            await ajouter_evenement(conn, "evenement.cree", {
                "evenement_id": evenement["id"], "nom": evenement["nom"],
                "nombre_places": evenement["nombre_places"], "prix_centimes": ligne["prix_centimes"]})
    await etat["redis"].delete("catalogue:evenements")
    log(logger, logging.INFO, "événement créé", evenement_id=evenement["id"])
    return evenement


@app.get("/evenements")
async def lister_evenements():
    cache = await etat["redis"].get("catalogue:evenements")
    if cache:
        return json.loads(cache)
    lignes = await etat["pool"].fetch("SELECT * FROM evenements ORDER BY date_evenement")
    resultat = [serialiser(ligne) for ligne in lignes]
    await etat["redis"].set("catalogue:evenements", json.dumps(resultat), ex=CACHE_TTL_S)
    return resultat


@app.get("/evenements/{evenement_id}")
async def lire_evenement(evenement_id: UUID):
    cle = f"catalogue:evenement:{evenement_id}"
    cache = await etat["redis"].get(cle)
    if cache:
        return json.loads(cache)
    ligne = await etat["pool"].fetchrow("SELECT * FROM evenements WHERE id = $1", evenement_id)
    if not ligne:
        raise HTTPException(404, "Événement introuvable")
    resultat = serialiser(ligne)
    await etat["redis"].set(cle, json.dumps(resultat), ex=CACHE_TTL_S)
    return resultat


@app.get("/evenements/{evenement_id}/places")
async def plan_des_places(evenement_id: UUID):
    cle = f"catalogue:places:{evenement_id}"
    try:
        plan = await etat["inventaire"].etat_places(str(evenement_id))
        places = [{"numero": p.numero, "statut": p.statut} for p in plan.places]
        await etat["redis"].set(cle, json.dumps(places), ex=3600)
        return {"evenement_id": str(evenement_id), "places": places, "disponibilite_approximative": False}
    except grpc.aio.AioRpcError as err:
        if err.code() == grpc.StatusCode.NOT_FOUND:
            raise HTTPException(404, "Aucune place pour cet événement") from None
        # Réponse de repli : service dégradé plutôt qu'en panne.
        cache = await etat["redis"].get(cle)
        log(logger, logging.WARNING, "inventaire indisponible, repli sur le cache",
            code=err.code().name, cache_disponible=bool(cache))
        if cache:
            return {"evenement_id": str(evenement_id), "places": json.loads(cache),
                    "disponibilite_approximative": True}
        raise HTTPException(503, "Plan des places momentanément indisponible") from None
