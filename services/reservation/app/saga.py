"""Saga de réservation (cours III.3), orchestrée par le service reservation.

    reservation.creee ──► paiement ──► paiement.accepte ──► VendrePlace ──► reservation.confirmee ──► notification
                                   └─► paiement.refuse  ──► ANNULEE + LibererPlace (compensation)

Cas limite : le paiement arrive APRÈS l'expiration du blocage (VendrePlace refusé) ou après
l'annulation. On ne peut pas « dé-payer » : on publie paiement.rembourser (compensation).

Chaque étape est une transaction LOCALE ; les événements sortants passent par l'outbox ;
le traitement est idempotent (messages_traites).
"""
import logging

import asyncpg
import grpc

from commun.client_inventaire import ClientInventaire
from commun.db import traiter_une_fois
from commun.logs import log
from commun.messagerie import Message
from commun.outbox import ajouter_evenement

logger = logging.getLogger("reservation.saga")


def charge_utile(r: asyncpg.Record, **extra) -> dict:
    return {
        "reservation_id": r["id"], "evenement_id": str(r["evenement_id"]), "numero_place": r["numero_place"],
        "utilisateur_id": r["utilisateur_id"], "email": r["email"], "nom": r["nom"],
        "montant_centimes": r["montant_centimes"], **extra,
    }


async def annuler(conn: asyncpg.Connection, r: asyncpg.Record, raison: str) -> None:
    await conn.execute(
        "UPDATE reservations SET statut = 'ANNULEE', raison = $2, maj_a = now() WHERE id = $1", r["id"], raison)
    await ajouter_evenement(conn, "reservation.annulee", charge_utile(r, raison=raison))


class Saga:
    def __init__(self, pool: asyncpg.Pool, inventaire: ClientInventaire):
        self.pool = pool
        self.inventaire = inventaire

    async def sur_paiement(self, message: Message) -> None:
        async def traiter(conn: asyncpg.Connection) -> None:
            r = await conn.fetchrow("SELECT * FROM reservations WHERE id = $1 FOR UPDATE",
                                    message.payload["reservation_id"])
            if r is None:
                log(logger, logging.WARNING, "paiement pour une réservation inconnue",
                    reservation_id=message.payload["reservation_id"])
                return
            if message.type == "paiement.accepte":
                await self._paiement_accepte(conn, r, message.payload)
            elif message.type == "paiement.refuse":
                await self._paiement_refuse(conn, r, message.payload.get("raison", "paiement refusé"))

        await traiter_une_fois(self.pool, message.message_id, traiter)

    async def _paiement_accepte(self, conn, r, paiement: dict) -> None:
        if r["statut"] == "CONFIRMEE":
            return  # déjà fait
        if r["statut"] == "ANNULEE":
            # Paiement arrivé après une annulation (expiration) : compensation = remboursement.
            await ajouter_evenement(conn, "paiement.rembourser", charge_utile(r, raison="réservation annulée"))
            log(logger, logging.WARNING, "paiement tardif, remboursement demandé", reservation_id=r["id"])
            return
        try:
            await self.inventaire.vendre_place(str(r["evenement_id"]), r["numero_place"], r["id"])
        except grpc.aio.AioRpcError as err:
            if err.code() != grpc.StatusCode.FAILED_PRECONDITION:
                raise  # panne passagère : le message sera retraité (au moins une fois)
            # Le blocage a expiré et la place a pu être reprise : on annule et on rembourse.
            await annuler(conn, r, "blocage expiré avant le paiement")
            await ajouter_evenement(conn, "paiement.rembourser", charge_utile(r, raison="blocage expiré"))
            log(logger, logging.WARNING, "vente refusée par l'inventaire, remboursement", reservation_id=r["id"])
            return
        await conn.execute(
            "UPDATE reservations SET statut = 'CONFIRMEE', raison = NULL, maj_a = now() WHERE id = $1", r["id"])
        await ajouter_evenement(conn, "reservation.confirmee", charge_utile(r, paiement_id=paiement.get("paiement_id")))
        log(logger, logging.INFO, "réservation confirmée", reservation_id=r["id"], place=r["numero_place"])

    async def _paiement_refuse(self, conn, r, raison: str) -> None:
        if r["statut"] != "EN_ATTENTE_PAIEMENT":
            return
        # Compensation : on annule la réservation ET on libère la place.
        await annuler(conn, r, raison)
        await self.inventaire.liberer_place(str(r["evenement_id"]), r["numero_place"], r["id"])
        log(logger, logging.INFO, "réservation annulée (paiement refusé)", reservation_id=r["id"])

    async def expirer(self) -> int:
        """Annule les réservations restées sans paiement au-delà de leur échéance."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                lignes = await conn.fetch(
                    "SELECT * FROM reservations WHERE statut = 'EN_ATTENTE_PAIEMENT' "
                    "AND expire_a < now() - interval '5 seconds' ORDER BY expire_a LIMIT 100 "
                    "FOR UPDATE SKIP LOCKED")
                for r in lignes:
                    await annuler(conn, r, "délai de paiement dépassé")
        for r in lignes:
            try:
                await self.inventaire.liberer_place(str(r["evenement_id"]), r["numero_place"], r["id"])
            except grpc.aio.AioRpcError:
                pass  # l'inventaire libère aussi les blocages expirés de son côté
        return len(lignes)
