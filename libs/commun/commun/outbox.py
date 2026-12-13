"""Pattern outbox (cours III.3).

Problème de la double écriture : « écrire en base PUIS publier » peut échouer entre les
deux (donnée sans événement, ou événement sans donnée).

Solution : la donnée et l'événement sont écrits dans la MÊME transaction locale (table
outbox). Un relais lit ensuite la table et publie vers RabbitMQ, au moins une fois.
`FOR UPDATE SKIP LOCKED` permet à plusieurs réplicas du service de relayer en parallèle
sans publier deux fois la même ligne en même temps.
"""
import asyncio
import json
import logging

import asyncpg
from prometheus_client import Counter

from commun.logs import correlation_id, log
from commun.messagerie import Bus, Message

logger = logging.getLogger("commun.outbox")
RELAYES = Counter("outbox_relayes_total", "Événements publiés depuis l'outbox", ["type"])


async def ajouter_evenement(conn: asyncpg.Connection, type_: str, payload: dict) -> str:
    """À appeler DANS la transaction qui modifie la donnée métier."""
    message = Message(type=type_, payload=payload, correlation_id=correlation_id.get())
    await conn.execute(
        "INSERT INTO outbox (message_id, type, correlation_id, payload) VALUES ($1, $2, $3, $4::jsonb)",
        message.message_id, message.type, message.correlation_id, json.dumps(payload, default=str),
    )
    return message.message_id


class RelaisOutbox:
    def __init__(self, pool: asyncpg.Pool, bus: Bus, intervalle: float = 0.1, lot: int = 200):
        self.pool = pool
        self.bus = bus
        self.intervalle = intervalle
        self.lot = lot

    async def publier_lot(self) -> int:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                lignes = await conn.fetch(
                    "SELECT id, message_id, type, correlation_id, payload, cree_a FROM outbox "
                    "WHERE publie_a IS NULL ORDER BY id LIMIT $1 FOR UPDATE SKIP LOCKED",
                    self.lot,
                )
                for ligne in lignes:
                    await self.bus.publier(Message(
                        type=ligne["type"], payload=json.loads(ligne["payload"]),
                        message_id=ligne["message_id"], correlation_id=ligne["correlation_id"],
                        occurred_at=ligne["cree_a"].isoformat(),
                    ))
                    RELAYES.labels(ligne["type"]).inc()
                if lignes:
                    await conn.execute("UPDATE outbox SET publie_a = now() WHERE id = ANY($1::bigint[])",
                                       [ligne["id"] for ligne in lignes])
                return len(lignes)

    async def boucle(self) -> None:
        while True:
            try:
                if await self.publier_lot() == 0:
                    await asyncio.sleep(self.intervalle)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                # Rien n'est perdu : la transaction est annulée, les lignes seront republiées.
                log(logger, logging.WARNING, "relais outbox en échec, nouvel essai", erreur=repr(exc))
                await asyncio.sleep(1)
