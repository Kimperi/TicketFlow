"""Accès PostgreSQL (asyncpg) et consommation idempotente des messages.

Chaque service possède SA base (principe « une base par service », cours II.1).
Le schéma est appliqué au démarrage (CREATE TABLE IF NOT EXISTS) : simple et suffisant
pour un mini-projet ; en production on utiliserait un outil de migration (Alembic).
"""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import asyncpg

from commun.logs import log
from commun.resilience import attente_avec_gigue

logger = logging.getLogger("commun.db")

SCHEMA_COMMUN = """
-- Consommateur idempotent (cours III.3) : un message déjà traité est ignoré.
CREATE TABLE IF NOT EXISTS messages_traites (
    message_id  TEXT PRIMARY KEY,
    traite_a    TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Pattern outbox (cours III.3) : l'événement est écrit dans la même transaction que la donnée.
CREATE TABLE IF NOT EXISTS outbox (
    id              BIGSERIAL PRIMARY KEY,
    message_id      TEXT NOT NULL UNIQUE,
    type            TEXT NOT NULL,
    correlation_id  TEXT NOT NULL,
    payload         JSONB NOT NULL,
    cree_a          TIMESTAMPTZ NOT NULL DEFAULT now(),
    publie_a        TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS outbox_non_publies ON outbox (id) WHERE publie_a IS NULL;
"""


async def creer_pool(dsn: str, schema: Path | str | None = None, min_size: int = 2, max_size: int = 10,
                     tentatives: int = 30) -> asyncpg.Pool:
    """Crée le pool en réessayant (la base peut démarrer après le service)."""
    for n in range(tentatives):
        try:
            pool = await asyncpg.create_pool(dsn, min_size=min_size, max_size=max_size, command_timeout=10)
            async with pool.acquire() as conn:
                # Verrou consultatif : plusieurs réplicas qui démarrent en même temps
                # n'appliquent pas le schéma simultanément.
                async with conn.transaction():
                    await conn.execute("SELECT pg_advisory_xact_lock(424242)")
                    await conn.execute(SCHEMA_COMMUN)
                    if schema:
                        sql = Path(schema).read_text() if isinstance(schema, Path) else schema
                        await conn.execute(sql)
            return pool
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
            attente = attente_avec_gigue(n, base=0.5, maximum=5)
            log(logger, logging.WARNING, "base indisponible, nouvelle tentative",
                tentative=n + 1, attente_s=round(attente, 2), erreur=str(exc))
            await asyncio.sleep(attente)
    raise RuntimeError("Impossible de se connecter à PostgreSQL")


async def traiter_une_fois(pool: asyncpg.Pool, message_id: str,
                           traitement: Callable[[asyncpg.Connection], Awaitable[None]]) -> bool:
    """Exécute `traitement` au plus une fois par message_id.

    L'insertion dans messages_traites et les effets du traitement sont dans la MÊME
    transaction : soit tout est validé, soit rien (et le message sera retraité).
    Livraison « au moins une fois » + consommateur idempotent = effet « exactement une fois ».
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            nouveau = await conn.fetchval(
                "INSERT INTO messages_traites (message_id) VALUES ($1) "
                "ON CONFLICT DO NOTHING RETURNING true",
                message_id,
            )
            if not nouveau:
                log(logger, logging.INFO, "message déjà traité, ignoré", message_id=message_id)
                return False
            await traitement(conn)
            return True
