"""Socle HTTP commun : correlation_id, métriques Prometheus, sondes /health et /ready.

Sondes Kubernetes (cours V.1) :
- /health  = vivacité (liveness) : le processus répond ; sinon Kubernetes le redémarre.
- /ready   = disponibilité (readiness) : les dépendances (base, broker…) sont joignables ;
             sinon le pod est retiré du Service, sans être redémarré.
"""
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from commun.logs import correlation_id, log, nouveau_correlation_id

logger = logging.getLogger("commun.web")

REQUETES = Counter(
    "http_requetes_total", "Requêtes HTTP traitées", ["service", "methode", "route", "code"]
)
DUREE = Histogram(
    "http_duree_secondes",
    "Durée des requêtes HTTP",
    ["service", "methode", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

Verification = Callable[[], Awaitable[Any]]
NON_MESURES = {"/metrics", "/health", "/ready"}


class MiddlewareCorrelation:
    """Middleware ASGI pur (plus léger que @app.middleware("http"), qui recopie chaque corps
    de réponse dans un flux intermédiaire) : correlation_id + métriques + log d'accès JSON."""

    def __init__(self, app, service: str):
        self.app = app
        self.service = service

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cid = next((v.decode() for k, v in scope["headers"] if k == b"x-correlation-id"), "") \
            or nouveau_correlation_id()
        jeton = correlation_id.set(cid)
        debut = time.perf_counter()
        code = 500

        async def envoyer(message):
            nonlocal code
            if message["type"] == "http.response.start":
                code = message["status"]
                message["headers"] = [*message.get("headers", []), (b"x-correlation-id", cid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, envoyer)
        finally:
            chemin = getattr(scope.get("route"), "path", "inconnue")
            if chemin not in NON_MESURES:
                duree = time.perf_counter() - debut
                REQUETES.labels(self.service, scope["method"], chemin, str(code)).inc()
                DUREE.labels(self.service, scope["method"], chemin).observe(duree)
                log(logger, logging.INFO, "requete", methode=scope["method"], route=chemin,
                    code=code, duree_ms=round(duree * 1000, 1))
            correlation_id.reset(jeton)


def creer_app(service: str, lifespan=None, verifications: dict[str, Verification] | None = None,
              informations: dict[str, Verification] | None = None, **kwargs) -> FastAPI:
    """verifications : dépendances SANS lesquelles le service ne peut pas répondre (→ 503 sur /ready).
    informations  : dépendances affichées par /ready mais non bloquantes. Exemple : RabbitMQ pour
    reservation, qui continue d'accepter des commandes grâce à l'outbox quand le broker est en panne ;
    le retirer du Service Kubernetes à ce moment-là aggraverait la panne au lieu de l'absorber."""
    app = FastAPI(title=f"TicketFlow – {service}", lifespan=lifespan, **kwargs)
    app.state.verifications = verifications or {}
    app.state.informations = informations or {}

    app.add_middleware(MiddlewareCorrelation, service=service)

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"statut": "ok", "service": service}

    @app.get("/ready", include_in_schema=False)
    async def ready():
        resultats = {}
        ok = True
        for nom, verif in [*app.state.verifications.items(), *app.state.informations.items()]:
            try:
                await verif()
                resultats[nom] = "ok"
            except Exception as exc:  # noqa: BLE001 - on veut tout attraper ici
                bloquante = nom in app.state.verifications
                ok = ok and not bloquante
                resultats[nom] = f"ko: {exc.__class__.__name__}" + ("" if bloquante else " (non bloquant)")
        return JSONResponse({"pret": ok, "dependances": resultats}, status_code=200 if ok else 503)

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app
