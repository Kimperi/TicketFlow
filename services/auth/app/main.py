"""Service auth : comptes utilisateurs et émission de jetons JWT.

Le JWT est signé : la gateway le vérifie sans appeler ce service, ce qui garde les
services SANS ÉTAT (cours II.1 : session portée par un jeton signé côté client).
"""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException
from pydantic import BaseModel, EmailStr, Field

from commun.config import env, env_int
from commun.db import creer_pool
from commun.logs import configurer_logs
from commun.web import creer_app

configurer_logs("auth")
logger = logging.getLogger("auth")

DATABASE_URL = env("DATABASE_URL", "postgresql://auth:auth@localhost:5432/auth")
JWT_SECRET = env("JWT_SECRET", "changez-moi-en-production")
JWT_DUREE_MIN = env_int("JWT_DUREE_MIN", 120)
ADMIN_EMAILS = {e.strip().lower() for e in env("ADMIN_EMAILS", "admin@ticketflow.ma").split(",") if e.strip()}

# Paramètres argon2 recommandés par l'OWASP (19 Mio, 2 passes) ; réglables par variables d'environnement.
hacheur = PasswordHasher(time_cost=env_int("ARGON2_TEMPS", 2), memory_cost=env_int("ARGON2_MEMOIRE_KIB", 19456),
                         parallelism=1)
etat: dict = {}


@asynccontextmanager
async def lifespan(_app):
    etat["pool"] = await creer_pool(DATABASE_URL, Path(__file__).with_name("schema.sql"))
    yield
    await etat["pool"].close()


async def verifier_base():
    await etat["pool"].fetchval("SELECT 1")


app = creer_app("auth", lifespan=lifespan, verifications={"postgres": verifier_base})


class Inscription(BaseModel):
    email: EmailStr
    mot_de_passe: str = Field(min_length=6, max_length=128)
    nom: str = Field(min_length=1, max_length=100)


class Connexion(BaseModel):
    email: EmailStr
    mot_de_passe: str


def emettre_jeton(utilisateur: asyncpg.Record) -> dict:
    maintenant = datetime.now(timezone.utc)
    charge = {
        "sub": str(utilisateur["id"]),
        "email": utilisateur["email"],
        "nom": utilisateur["nom"],
        "role": utilisateur["role"],
        "iat": maintenant,
        "exp": maintenant + timedelta(minutes=JWT_DUREE_MIN),
    }
    return {"jeton": jwt.encode(charge, JWT_SECRET, algorithm="HS256"), "type": "Bearer",
            "expire_dans_s": JWT_DUREE_MIN * 60, "role": utilisateur["role"], "nom": utilisateur["nom"]}


@app.post("/auth/inscription", status_code=201)
async def inscription(corps: Inscription):
    email = corps.email.lower()
    role = "admin" if email in ADMIN_EMAILS else "client"
    try:
        utilisateur = await etat["pool"].fetchrow(
            "INSERT INTO utilisateurs (email, nom, mot_de_passe, role) VALUES ($1, $2, $3, $4) "
            "RETURNING id, email, nom, role",
            # Le hachage est coûteux en CPU : on l'exécute hors de la boucle asyncio.
            email, corps.nom, await asyncio.to_thread(hacheur.hash, corps.mot_de_passe), role,
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "Cet email est déjà utilisé") from None
    return emettre_jeton(utilisateur)


@app.post("/auth/connexion")
async def connexion(corps: Connexion):
    utilisateur = await etat["pool"].fetchrow(
        "SELECT id, email, nom, role, mot_de_passe FROM utilisateurs WHERE email = $1", corps.email.lower())
    if not utilisateur:
        raise HTTPException(401, "Identifiants invalides")
    try:
        await asyncio.to_thread(hacheur.verify, utilisateur["mot_de_passe"], corps.mot_de_passe)
    except VerifyMismatchError:
        raise HTTPException(401, "Identifiants invalides") from None
    return emettre_jeton(utilisateur)
