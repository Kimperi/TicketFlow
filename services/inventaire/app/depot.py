"""Accès aux données de l'inventaire. Toute la cohérence repose sur des UPDATE conditionnels.

Deuxième ligne de défense contre la survente : même si deux clients croyaient détenir le
verrou etcd, la base n'accepte de bloquer une place que si :
  - elle est LIBRE (ou BLOQUEE mais expirée), ET
  - le jeton de clôture présenté est STRICTEMENT plus grand que le dernier enregistré.
PostgreSQL exécute chaque UPDATE de façon atomique sur la ligne : un seul gagnant.
"""
from dataclasses import dataclass
from datetime import datetime

import asyncpg


class PlaceIntrouvable(Exception):
    pass


class PlaceIndisponible(Exception):
    def __init__(self, statut: str):
        super().__init__(f"place {statut}")
        self.statut = statut


class JetonPerime(Exception):
    """Écriture refusée : un client plus récent a déjà modifié la place (jeton de clôture)."""


@dataclass
class Blocage:
    place_id: str
    numero: int
    prix_centimes: int
    expire_a: datetime


async def creer_places(conn: asyncpg.Connection, evenement_id: str, nombre: int, prix_centimes: int) -> None:
    await conn.execute(
        "INSERT INTO places (evenement_id, numero, prix_centimes) "
        "SELECT $1::uuid, n, $3 FROM generate_series(1, $2) AS n "
        "ON CONFLICT (evenement_id, numero) DO NOTHING",
        evenement_id, nombre, prix_centimes)


async def verifier_disponible(pool: asyncpg.Pool, evenement_id: str, numero: int, reservation_id: str) -> None:
    """Pré-vérification SANS verrou (simple lecture) : lève PlaceIndisponible si la place est
    manifestement prise. Optimisation seulement : la vérification qui fait foi reste l'UPDATE
    conditionnel exécuté sous verrou dans bloquer()."""
    ligne = await pool.fetchrow(
        "SELECT statut, reservation_id, coalesce(expire_a < now(), false) AS expiree FROM places "
        "WHERE evenement_id = $1::uuid AND numero = $2", evenement_id, numero)
    if not ligne:
        raise PlaceIntrouvable(f"{evenement_id}/{numero}")
    if ligne["statut"] == "VENDUE" or (
            ligne["statut"] == "BLOQUEE" and not ligne["expiree"] and ligne["reservation_id"] != reservation_id):
        raise PlaceIndisponible(ligne["statut"])


async def bloquer(pool: asyncpg.Pool, evenement_id: str, numero: int, reservation_id: str,
                  duree_s: int, jeton: int) -> Blocage:
    ligne = await pool.fetchrow(
        """
        UPDATE places
           SET statut = 'BLOQUEE', reservation_id = $3, jeton_cloture = $5,
               expire_a = now() + make_interval(secs => $4), maj_a = now()
         WHERE evenement_id = $1::uuid AND numero = $2
           AND (statut = 'LIBRE' OR (statut = 'BLOQUEE' AND expire_a < now()))
           AND jeton_cloture < $5
        RETURNING id, numero, prix_centimes, expire_a
        """,
        evenement_id, numero, reservation_id, duree_s, jeton)
    if ligne:
        return Blocage(str(ligne["id"]), ligne["numero"], ligne["prix_centimes"], ligne["expire_a"])

    # Aucune ligne modifiée : on explique pourquoi.
    actuelle = await pool.fetchrow(
        "SELECT id, numero, prix_centimes, statut, reservation_id, expire_a, jeton_cloture, "
        "(statut = 'BLOQUEE' AND expire_a < now()) AS expiree "
        "FROM places WHERE evenement_id = $1::uuid AND numero = $2", evenement_id, numero)
    if not actuelle:
        raise PlaceIntrouvable(f"{evenement_id}/{numero}")
    if actuelle["statut"] == "BLOQUEE" and actuelle["reservation_id"] == reservation_id and not actuelle["expiree"]:
        # Idempotence : le client a réessayé après un succès dont il n'a pas reçu la réponse.
        return Blocage(str(actuelle["id"]), actuelle["numero"], actuelle["prix_centimes"], actuelle["expire_a"])
    if (actuelle["statut"] == "LIBRE" or actuelle["expiree"]) and actuelle["jeton_cloture"] >= jeton:
        raise JetonPerime(f"jeton {jeton} <= {actuelle['jeton_cloture']}")
    raise PlaceIndisponible(actuelle["statut"])


async def vendre(pool: asyncpg.Pool, evenement_id: str, numero: int, reservation_id: str) -> str:
    ligne = await pool.fetchrow(
        """
        UPDATE places SET statut = 'VENDUE', expire_a = NULL, maj_a = now()
         WHERE evenement_id = $1::uuid AND numero = $2 AND reservation_id = $3
           AND statut = 'BLOQUEE' AND expire_a > now()
        RETURNING statut
        """, evenement_id, numero, reservation_id)
    if ligne:
        return "VENDUE"
    actuelle = await pool.fetchrow(
        "SELECT statut, reservation_id FROM places WHERE evenement_id = $1::uuid AND numero = $2",
        evenement_id, numero)
    if not actuelle:
        raise PlaceIntrouvable(f"{evenement_id}/{numero}")
    if actuelle["statut"] == "VENDUE" and actuelle["reservation_id"] == reservation_id:
        return "VENDUE"  # idempotent
    # Blocage expiré, place libérée ou attribuée à une autre réservation.
    raise PlaceIndisponible(actuelle["statut"])


async def liberer(pool: asyncpg.Pool, evenement_id: str, numero: int, reservation_id: str) -> str:
    ligne = await pool.fetchrow(
        """
        UPDATE places SET statut = 'LIBRE', reservation_id = NULL, expire_a = NULL, maj_a = now()
         WHERE evenement_id = $1::uuid AND numero = $2 AND reservation_id = $3 AND statut = 'BLOQUEE'
        RETURNING statut
        """, evenement_id, numero, reservation_id)
    if ligne:
        return "LIBRE"
    actuelle = await pool.fetchrow(
        "SELECT statut FROM places WHERE evenement_id = $1::uuid AND numero = $2", evenement_id, numero)
    if not actuelle:
        raise PlaceIntrouvable(f"{evenement_id}/{numero}")
    return actuelle["statut"]  # idempotent : déjà libérée ou attribuée ailleurs


async def plan(pool: asyncpg.Pool, evenement_id: str) -> list[asyncpg.Record]:
    return await pool.fetch(
        "SELECT numero, CASE WHEN statut = 'BLOQUEE' AND expire_a < now() THEN 'LIBRE' ELSE statut END AS statut "
        "FROM places WHERE evenement_id = $1::uuid ORDER BY numero", evenement_id)


async def liberer_expirees(pool: asyncpg.Pool) -> int:
    resultat = await pool.execute(
        "UPDATE places SET statut = 'LIBRE', reservation_id = NULL, expire_a = NULL, maj_a = now() "
        "WHERE statut = 'BLOQUEE' AND expire_a < now()")
    return int(resultat.split()[-1])
