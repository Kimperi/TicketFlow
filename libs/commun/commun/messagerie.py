"""Messagerie RabbitMQ (AMQP) commune à tous les services (cours III.3).

Choix de fiabilité :
- exchange topic durable « evenements » ; routage par clé = type d'événement ;
- messages persistants + confirmations de publication (publisher confirms) ;
- files « quorum » (répliquées par Raft dans un cluster RabbitMQ) et durables ;
- acquittement MANUEL après traitement ; prefetch réglable (1 par défaut) ;
- message en échec : remis en file après une attente avec gigue ; au-delà de
  x-delivery-limit livraisons, il part dans la dead-letter queue <file>.dlq
  (isolement des « messages empoisonnés »).
"""
import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import aio_pika
from aio_pika.abc import AbstractIncomingMessage
from prometheus_client import Counter

from commun.logs import correlation_id, log
from commun.resilience import attente_avec_gigue

logger = logging.getLogger("commun.messagerie")

EXCHANGE = "evenements"
EXCHANGE_DLX = "evenements.dlx"

# Topologie déclarée « en code » et partagée : CHAQUE service la déclare au démarrage.
# Ainsi aucune publication n'est perdue si le producteur démarre avant le consommateur
# (un exchange topic sans file liée jette les messages).
TOPOLOGIE: dict[str, list[str]] = {
    "inventaire.evenements": ["evenement.cree"],
    "paiement.reservations": ["reservation.creee", "paiement.rembourser"],
    "reservation.paiements": ["paiement.accepte", "paiement.refuse"],
    "notification.reservations": ["reservation.confirmee"],
    "pont-kafka": ["#"],  # tous les événements partent vers Kafka (journal)
}
LIMITE_LIVRAISONS = 5  # au-delà : dead-letter queue

MESSAGES_PUBLIES = Counter("messages_publies_total", "Messages publiés", ["type"])
MESSAGES_CONSOMMES = Counter("messages_consommes_total", "Messages consommés", ["file", "type", "resultat"])


@dataclass
class Message:
    type: str
    payload: dict[str, Any]
    message_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    correlation_id: str = "-"
    occurred_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    livraisons: int = 0

    def vers_json(self) -> bytes:
        return json.dumps({
            "message_id": self.message_id,
            "type": self.type,
            "correlation_id": self.correlation_id,
            "occurred_at": self.occurred_at,
            "payload": self.payload,
        }, ensure_ascii=False, default=str).encode()

    @classmethod
    def depuis_json(cls, corps: bytes, livraisons: int = 0) -> "Message":
        d = json.loads(corps)
        return cls(type=d["type"], payload=d["payload"], message_id=d["message_id"],
                   correlation_id=d.get("correlation_id", "-"), occurred_at=d.get("occurred_at", ""),
                   livraisons=livraisons)


Gestionnaire = Callable[[Message], Awaitable[None]]


class Bus:
    def __init__(self, url: str, service: str):
        self.url = url
        self.service = service
        self.connexion: aio_pika.abc.AbstractRobustConnection | None = None
        self.canal_publication: aio_pika.abc.AbstractChannel | None = None
        self.exchange: aio_pika.abc.AbstractExchange | None = None
        # aio-pika ne garde que des références FAIBLES vers les exchanges/files déclarés.
        # Sans référence forte, ils sont ramassés par le GC et ne sont PAS redéclarés à la
        # reconnexion : après un redémarrage de RabbitMQ, les files disparaîtraient.
        self._references: list = []
        self._tache: asyncio.Task | None = None

    def lancer(self, abonnements: list[tuple[str, Gestionnaire, int]] | None = None) -> asyncio.Task:
        """Connexion EN ARRIÈRE-PLAN, puis abonnement aux files (file, gestionnaire, prefetch).

        Le service démarre et répond tout de suite, même si RabbitMQ est en panne : les écritures
        passent par l'outbox, qui publiera au retour du broker (cours III.3). Attendre RabbitMQ
        au démarrage ferait échouer la sonde de démarrage Kubernetes : un pod créé pendant la
        panne (autoscaling, nœud perdu) redémarrerait en boucle au lieu de servir.
        """
        async def connecter() -> None:
            await self.demarrer(tentatives=None)
            for file, gestionnaire, prefetch in abonnements or []:
                await self.consommer(file, gestionnaire, prefetch)
            log(logger, logging.INFO, "RabbitMQ connecté", files=[a[0] for a in abonnements or []])

        self._tache = asyncio.create_task(connecter())
        return self._tache

    async def demarrer(self, tentatives: int | None = 60) -> None:
        """Connexion bloquante ; tentatives=None : réessayer indéfiniment (avec gigue)."""
        n = 0
        while True:
            try:
                self.connexion = await aio_pika.connect_robust(
                    self.url, client_properties={"connection_name": self.service})
                break
            except (OSError, aio_pika.exceptions.AMQPConnectionError) as exc:
                n += 1
                if tentatives is not None and n >= tentatives:
                    raise RuntimeError("Impossible de se connecter à RabbitMQ") from exc
                log(logger, logging.WARNING, "RabbitMQ indisponible, nouvelle tentative",
                    tentative=n, erreur=str(exc))
                await asyncio.sleep(attente_avec_gigue(n - 1, base=0.5, maximum=5))
        # publisher_confirms=True : publish() attend l'accusé du broker.
        self.canal_publication = await self.connexion.channel(publisher_confirms=True)
        self.exchange = await self.canal_publication.declare_exchange(
            EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
        await self.canal_publication.declare_exchange(EXCHANGE_DLX, aio_pika.ExchangeType.DIRECT, durable=True)
        # Canal de topologie laissé ouvert : à chaque reconnexion, aio-pika y redéclare
        # toutes les files et liaisons (le broker a pu perdre son état).
        canal = await self.connexion.channel()
        for file in TOPOLOGIE:
            self._references.extend(await _declarer_file(canal, file))
        self._references.append(canal)

    async def arreter(self) -> None:
        if self._tache and not self._tache.done():
            self._tache.cancel()
        if self.connexion:
            await self.connexion.close()

    async def verifier(self) -> None:
        if not self.connexion or self.connexion.is_closed:
            raise RuntimeError("RabbitMQ déconnecté")

    async def publier(self, message: Message) -> None:
        if self.exchange is None:
            raise RuntimeError("RabbitMQ pas encore connecté")  # l'outbox réessaiera
        await self.exchange.publish(
            aio_pika.Message(
                body=message.vers_json(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=message.message_id,
                correlation_id=message.correlation_id,
                type=message.type,
            ),
            routing_key=message.type,
        )
        MESSAGES_PUBLIES.labels(message.type).inc()

    async def consommer(self, file: str, gestionnaire: Gestionnaire, prefetch: int = 1) -> None:
        assert self.connexion is not None, "Bus non démarré"
        canal = await self.connexion.channel()
        await canal.set_qos(prefetch_count=prefetch)
        objets = await _declarer_file(canal, file)
        self._references.extend(objets)
        queue = objets[-1]

        async def sur_message(brut: AbstractIncomingMessage) -> None:
            livraisons = int((brut.headers or {}).get("x-delivery-count", 0) or 0)
            try:
                message = Message.depuis_json(brut.body, livraisons)
            except (ValueError, KeyError):
                log(logger, logging.ERROR, "message illisible envoyé en DLQ", file=file)
                MESSAGES_CONSOMMES.labels(file, "illisible", "dlq").inc()
                await brut.reject(requeue=False)
                return
            jeton = correlation_id.set(message.correlation_id)
            try:
                await gestionnaire(message)
                await brut.ack()
                MESSAGES_CONSOMMES.labels(file, message.type, "ok").inc()
            except Exception as exc:  # noqa: BLE001
                attente = attente_avec_gigue(livraisons, base=0.2, maximum=3)
                log(logger, logging.WARNING, "échec du traitement, message remis en file",
                    file=file, type=message.type, message_id=message.message_id,
                    livraisons=livraisons, erreur=repr(exc))
                MESSAGES_CONSOMMES.labels(file, message.type, "echec").inc()
                await asyncio.sleep(attente)
                # Au-delà de x-delivery-limit, RabbitMQ envoie le message dans la DLQ.
                await brut.nack(requeue=True)
            finally:
                correlation_id.reset(jeton)

        await queue.consume(sur_message)
        log(logger, logging.INFO, "consommation démarrée", file=file, cles=TOPOLOGIE[file], prefetch=prefetch)


async def _declarer_file(canal: aio_pika.abc.AbstractChannel, file: str) -> list:
    """Déclare (de façon idempotente) une file, sa DLQ et ses liaisons.

    Renvoie [exchange, dlx, dlq, file] : l'appelant doit garder ces objets en vie."""
    exchange = await canal.declare_exchange(EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    dlx = await canal.declare_exchange(EXCHANGE_DLX, aio_pika.ExchangeType.DIRECT, durable=True)
    dlq = await canal.declare_queue(f"{file}.dlq", durable=True, arguments={"x-queue-type": "quorum"})
    await dlq.bind(dlx, routing_key=f"{file}.dlq")
    queue = await canal.declare_queue(file, durable=True, arguments={
        "x-queue-type": "quorum",
        "x-delivery-limit": LIMITE_LIVRAISONS,
        "x-dead-letter-exchange": EXCHANGE_DLX,
        "x-dead-letter-routing-key": f"{file}.dlq",
    })
    for cle in TOPOLOGIE[file]:
        await queue.bind(exchange, routing_key=cle)
    return [exchange, dlx, dlq, queue]
