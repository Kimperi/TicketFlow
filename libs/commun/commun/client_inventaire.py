"""Client gRPC du service Inventaire, partagé par catalogue et reservation.

Résilience (cours V.3) :
- un deadline sur CHAQUE appel (sinon un appel bloqué immobilise la requête) ;
- nouvelles tentatives UNIQUEMENT sur UNAVAILABLE (erreur passagère), en nombre limité,
  avec attente exponentielle et gigue ;
- jamais de nouvelle tentative sur FAILED_PRECONDITION (place prise) : ce n'est pas une panne.

Équilibrage : gRPC garde UNE connexion HTTP/2. Avec plusieurs réplicas d'inventaire, on
utilise un nom DNS « headless » (dns:///…) et la politique round_robin côté client.
"""
import asyncio
import logging

import grpc
from prometheus_client import Counter

from commun.grpc_util import metadonnees
from commun.logs import log
from commun.resilience import attente_avec_gigue
from commun.rpc import inventaire_pb2 as pb
from commun.rpc import inventaire_pb2_grpc as pb_grpc

logger = logging.getLogger("commun.client_inventaire")
APPELS = Counter("grpc_client_appels_total", "Appels gRPC sortants", ["methode", "code"])


class ClientInventaire:
    def __init__(self, cible: str, deadline_s: float = 0.5, tentatives: int = 3):
        self.cible = cible
        self.deadline_s = deadline_s
        self.tentatives = tentatives
        self.canal = grpc.aio.insecure_channel(cible, options=[
            ("grpc.lb_policy_name", "round_robin"),
            ("grpc.enable_retries", 0),  # on gère nous-mêmes les tentatives (pédagogique)
            ("grpc.keepalive_time_ms", 30000),
        ])
        self.stub = pb_grpc.InventaireStub(self.canal)

    async def fermer(self) -> None:
        await self.canal.close()

    async def _appeler(self, nom: str, requete, deadline_s: float | None = None, tentatives: int | None = None):
        methode = getattr(self.stub, nom)
        essais = tentatives or self.tentatives
        for n in range(essais):
            try:
                reponse = await methode(requete, timeout=deadline_s or self.deadline_s, metadata=metadonnees())
                APPELS.labels(nom, "OK").inc()
                return reponse
            except grpc.aio.AioRpcError as err:
                APPELS.labels(nom, err.code().name).inc()
                if err.code() != grpc.StatusCode.UNAVAILABLE or n == essais - 1:
                    raise
                attente = attente_avec_gigue(n, base=0.05, maximum=0.5)
                log(logger, logging.WARNING, "inventaire indisponible, nouvelle tentative",
                    methode=nom, tentative=n + 1, attente_ms=round(attente * 1000))
                await asyncio.sleep(attente)
        raise RuntimeError("inatteignable")

    async def bloquer_place(self, evenement_id: str, numero: int, reservation_id: str, duree_s: int):
        return await self._appeler("BloquerPlace", pb.DemandeBlocage(
            evenement_id=evenement_id, numero_place=numero, reservation_id=reservation_id,
            duree_secondes=duree_s))

    async def vendre_place(self, evenement_id: str, numero: int, reservation_id: str):
        return await self._appeler("VendrePlace", pb.OperationPlace(
            evenement_id=evenement_id, numero_place=numero, reservation_id=reservation_id))

    async def liberer_place(self, evenement_id: str, numero: int, reservation_id: str):
        return await self._appeler("LibererPlace", pb.OperationPlace(
            evenement_id=evenement_id, numero_place=numero, reservation_id=reservation_id))

    async def etat_places(self, evenement_id: str, deadline_s: float = 0.3, tentatives: int = 1):
        return await self._appeler("EtatPlaces", pb.EvenementId(evenement_id=evenement_id),
                                   deadline_s=deadline_s, tentatives=tentatives)
