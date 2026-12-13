"""API Gateway : point d'entrée unique (cours II.1).

Responsabilités : routage vers les microservices, vérification du JWT, limitation de
débit (429), disjoncteur par service en aval, propagation du correlation_id.

Les services en aval font confiance aux en-têtes X-Utilisateur-* posés ici ; la gateway
supprime ceux envoyés par le client pour empêcher l'usurpation.
"""
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import jwt
import redis.asyncio as redis
from fastapi import Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from prometheus_client import Counter
from starlette.background import BackgroundTask

from commun.config import env, env_float, env_int
from commun.logs import configurer_logs, correlation_id, log
from commun.web import creer_app

from .disjoncteur import Disjoncteur
from .limiteur import Limiteur

configurer_logs("gateway")
logger = logging.getLogger("gateway")

JWT_SECRET = env("JWT_SECRET", "changez-moi-en-production")
REDIS_URL = env("REDIS_URL", "redis://localhost:6379/1")
SERVICES = {
    "auth": env("AUTH_URL", "http://localhost:8001"),
    "catalogue": env("CATALOGUE_URL", "http://localhost:8002"),
    "reservation": env("RESERVATION_URL", "http://localhost:8004"),
    "notification": env("NOTIFICATION_URL", "http://localhost:8006"),
    "analytics": env("ANALYTICS_URL", "http://localhost:8008"),
}

REJETS = Counter("gateway_rejets_total", "Requêtes rejetées par la gateway", ["raison"])


@dataclass(frozen=True)
class Route:
    prefixe: str
    service: str
    acces: str  # "public" | "lecture_publique" | "connecte" | "admin"
    flux: bool = False  # réponse en flux continu (SSE) : pas de délai de lecture


# L'ordre compte : le premier préfixe correspondant gagne.
ROUTES = [
    Route("/api/auth/", "auth", "public"),
    Route("/api/evenements", "catalogue", "lecture_publique"),
    Route("/api/reservations", "reservation", "connecte"),
    Route("/api/mes-reservations", "reservation", "connecte"),
    Route("/api/billets/", "notification", "connecte"),
    Route("/api/stats/flux", "analytics", "admin", flux=True),
    Route("/api/stats", "analytics", "admin"),
    Route("/api/admin/", "analytics", "admin"),
]
ENTETES_TRANSMIS = {"content-type", "accept", "idempotency-key", "user-agent"}

etat: dict = {}


@asynccontextmanager
async def lifespan(_app):
    etat["redis"] = redis.from_url(REDIS_URL, decode_responses=True)
    etat["limiteur"] = Limiteur(etat["redis"], env_int("RL_CAPACITE", 20), env_float("RL_DEBIT", 10))
    # Cloisons (cours V.3) : un client HTTP et un pool de connexions PAR service.
    # Un service lent ne peut épuiser que ses propres connexions.
    etat["clients"] = {
        nom: httpx.AsyncClient(base_url=url, limits=httpx.Limits(max_connections=env_int("POOL_PAR_SERVICE", 100)),
                               timeout=httpx.Timeout(env_float("TIMEOUT_S", 5.0), connect=1.0))
        for nom, url in SERVICES.items()
    }
    etat["disjoncteurs"] = {
        nom: Disjoncteur(nom, seuil=env_int("DISJONCTEUR_SEUIL", 5), delai_s=env_float("DISJONCTEUR_DELAI_S", 30))
        for nom in SERVICES
    }
    yield
    for client in etat["clients"].values():
        await client.aclose()
    await etat["redis"].aclose()


async def verifier_redis():
    await etat["redis"].ping()


app = creer_app("gateway", lifespan=lifespan, verifications={"redis": verifier_redis})


def erreur(code: int, message: str, **entetes) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=code, headers=entetes or None)


def lire_jeton(request: Request) -> dict | None:
    entete = request.headers.get("authorization", "")
    jeton = entete[7:] if entete.lower().startswith("bearer ") else request.query_params.get("jeton")
    if not jeton:
        return None
    try:
        return jwt.decode(jeton, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def identite_client(request: Request, utilisateur: dict | None) -> str:
    if utilisateur:
        return f"u:{utilisateur['sub']}"
    transfere = request.headers.get("x-forwarded-for")
    return f"ip:{transfere.split(',')[0].strip() if transfere else request.client.host}"


@app.api_route("/api/{chemin:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def router(chemin: str, request: Request):
    url = request.url.path
    route = next((r for r in ROUTES if url.startswith(r.prefixe)), None)
    if route is None:
        return erreur(404, "Route inconnue")

    utilisateur = lire_jeton(request)
    besoin_connexion = route.acces in ("connecte", "admin") or (
        route.acces == "lecture_publique" and request.method != "GET")
    if besoin_connexion and not utilisateur:
        REJETS.labels("non_authentifie").inc()
        return erreur(401, "Authentification requise")
    if route.acces == "admin" and utilisateur.get("role") != "admin":
        REJETS.labels("interdit").inc()
        return erreur(403, "Réservé aux administrateurs")

    try:
        autorise, restant = await etat["limiteur"].consommer(identite_client(request, utilisateur))
    except redis.RedisError:
        # Choix assumé : si Redis tombe, on laisse passer (disponibilité > protection).
        autorise, restant = True, -1
    if not autorise:
        REJETS.labels("limite_debit").inc()
        return erreur(429, "Trop de requêtes, réessayez dans un instant", **{"Retry-After": "1"})

    disjoncteur: Disjoncteur = etat["disjoncteurs"][route.service]
    if not disjoncteur.autoriser():
        REJETS.labels("disjoncteur_ouvert").inc()
        return erreur(503, f"Service {route.service} momentanément indisponible (disjoncteur ouvert)",
                      **{"Retry-After": str(disjoncteur.secondes_avant_essai() or 1)})

    entetes = {k: v for k, v in request.headers.items() if k.lower() in ENTETES_TRANSMIS}
    entetes["x-correlation-id"] = correlation_id.get()
    if utilisateur:
        entetes.update({"x-utilisateur-id": utilisateur["sub"], "x-utilisateur-email": utilisateur["email"],
                        "x-utilisateur-nom": utilisateur.get("nom", ""), "x-utilisateur-role": utilisateur["role"]})
    params = [(k, v) for k, v in request.query_params.multi_items() if k != "jeton"]
    client: httpx.AsyncClient = etat["clients"][route.service]
    requete = client.build_request(
        request.method, url.removeprefix("/api"), params=params, headers=entetes, content=await request.body(),
        timeout=httpx.Timeout(None, connect=1.0) if route.flux else None)
    try:
        # Seuls les flux (SSE) sont relayés au fil de l'eau ; les autres réponses, petites,
        # sont lues d'un bloc : c'est nettement moins coûteux en CPU sous forte charge.
        reponse = await client.send(requete, stream=route.flux)
    except httpx.HTTPError as exc:
        disjoncteur.echec()
        log(logger, logging.WARNING, "service en aval injoignable", service=route.service, erreur=repr(exc))
        return erreur(502 if isinstance(exc, httpx.ConnectError) else 504, f"Service {route.service} injoignable")

    if reponse.status_code >= 500:
        disjoncteur.echec()
    else:
        disjoncteur.succes()
    entetes_reponse = {k: v for k, v in reponse.headers.items()
                       if k.lower() in {"content-type", "content-disposition", "retry-after", "cache-control",
                                         "location", "idempotent-replayed"}}
    entetes_reponse["X-RateLimit-Remaining"] = str(restant)
    if not route.flux:
        return Response(reponse.content, status_code=reponse.status_code, headers=entetes_reponse)
    return StreamingResponse(reponse.aiter_raw(), status_code=reponse.status_code, headers=entetes_reponse,
                             background=BackgroundTask(reponse.aclose))
