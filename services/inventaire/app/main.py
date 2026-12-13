"""Service inventaire : source de vérité sur l'état des places. Choix CP (cours IV.1).

Un seul processus asyncio fait tourner :
- le serveur gRPC (port 50051) appelé par reservation et catalogue ;
- un petit serveur HTTP (port 8000) pour /health, /ready, /metrics (sondes Kubernetes) ;
- le consommateur RabbitMQ « evenement.cree » qui crée les places d'un événement ;
- la tâche d'expiration qui libère les places bloquées trop longtemps.
"""
import asyncio
import logging
import signal
from pathlib import Path

import grpc
import uvicorn

from commun.config import env, env_int
from commun.db import creer_pool, traiter_une_fois
from commun.logs import configurer_logs, log
from commun.messagerie import Bus, Message
from commun.rpc import inventaire_pb2_grpc as pb_grpc
from commun.web import creer_app

from . import depot
from .service import Intercepteur, ServiceInventaire
from .verrou import VerrouEtcd

configurer_logs("inventaire")
logger = logging.getLogger("inventaire")

DATABASE_URL = env("DATABASE_URL", "postgresql://inventaire:inventaire@localhost:5432/inventaire")
RABBITMQ_URL = env("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
ETCD_ENDPOINTS = [e.strip() for e in env("ETCD_ENDPOINTS", "http://localhost:2379").split(",")]
PORT_GRPC = env_int("PORT_GRPC", 50051)
PORT_HTTP = env_int("PORT_HTTP", 8000)


async def expirer_les_blocages(pool) -> None:
    """Filet de sécurité : libère les places dont le blocage a expiré (paiement jamais arrivé)."""
    while True:
        try:
            n = await depot.liberer_expirees(pool)
            if n:
                log(logger, logging.INFO, "blocages expirés libérés", nombre=n)
        except Exception as exc:  # noqa: BLE001
            log(logger, logging.WARNING, "échec de l'expiration", erreur=repr(exc))
        await asyncio.sleep(5)


async def principal() -> None:
    pool = await creer_pool(DATABASE_URL, Path(__file__).with_name("schema.sql"), max_size=20)
    verrou = VerrouEtcd(ETCD_ENDPOINTS)
    bus = Bus(RABBITMQ_URL, "inventaire")

    async def sur_evenement_cree(message: Message) -> None:
        p = message.payload

        async def creer(conn):
            await depot.creer_places(conn, p["evenement_id"], int(p["nombre_places"]), int(p["prix_centimes"]))
        if await traiter_une_fois(pool, message.message_id, creer):
            log(logger, logging.INFO, "places créées", evenement_id=p["evenement_id"], nombre=p["nombre_places"])

    bus.lancer([("inventaire.evenements", sur_evenement_cree, 1)])  # sans bloquer le démarrage

    serveur = grpc.aio.server(interceptors=[Intercepteur()], options=[("grpc.max_concurrent_streams", 1000)])
    pb_grpc.add_InventaireServicer_to_server(ServiceInventaire(pool, verrou), serveur)
    serveur.add_insecure_port(f"[::]:{PORT_GRPC}")
    await serveur.start()

    async def verifier_base():
        await pool.fetchval("SELECT 1")

    # etcd n'est volontairement PAS dans la readiness : sans etcd, la lecture du plan
    # (EtatPlaces) reste possible ; seul BloquerPlace répond UNAVAILABLE.
    app = creer_app("inventaire", verifications={"postgres": verifier_base},
                    informations={"rabbitmq": bus.verifier})

    @app.get("/etcd")
    async def etat_etcd():
        return {"sain": await verrou.sante(), "endpoints": ETCD_ENDPOINTS}

    http = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PORT_HTTP, log_config=None, access_log=False))
    http.install_signal_handlers = lambda: None
    taches = [asyncio.create_task(http.serve()), asyncio.create_task(expirer_les_blocages(pool))]
    log(logger, logging.INFO, "inventaire démarré", grpc=PORT_GRPC, http=PORT_HTTP)

    arret = asyncio.Event()
    boucle = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        boucle.add_signal_handler(sig, arret.set)
    await arret.wait()

    # Arrêt propre : on laisse 5 s aux appels en cours (mise à jour progressive Kubernetes).
    log(logger, logging.INFO, "arrêt en cours")
    http.should_exit = True
    await serveur.stop(grace=5)
    for tache in taches:
        tache.cancel()
    await bus.arreter()
    await verrou.fermer()
    await pool.close()


if __name__ == "__main__":
    asyncio.run(principal())
