"""Serveur gRPC de l'inventaire (cours III.2)."""
import logging
import time
import uuid

import asyncpg
import grpc
from prometheus_client import Counter, Histogram

from commun.grpc_util import CLE_CORRELATION
from commun.logs import correlation_id, log
from commun.rpc import inventaire_pb2 as pb
from commun.rpc import inventaire_pb2_grpc as pb_grpc

from . import depot
from .verrou import EtcdIndisponible, VerrouEtcd, VerrouOccupe

logger = logging.getLogger("inventaire.service")

APPELS = Counter("grpc_serveur_appels_total", "Appels gRPC reçus", ["methode", "code"])
DUREE = Histogram("grpc_serveur_duree_secondes", "Durée des appels gRPC", ["methode"],
                  buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
CONFLITS = Counter("places_conflits_total", "Tentatives de blocage refusées", ["raison"])

DUREE_MAX_S = 1800


class Intercepteur(grpc.aio.ServerInterceptor):
    """Autour de chaque appel : correlation_id, métriques, logs (cours III.2 : intercepteurs)."""

    async def intercept_service(self, continuation, details):
        gestionnaire = await continuation(details)
        if gestionnaire is None or gestionnaire.unary_unary is None:
            return gestionnaire
        methode = details.method.rsplit("/", 1)[-1]
        cid = dict(details.invocation_metadata or ()).get(CLE_CORRELATION, "-")
        appel_original = gestionnaire.unary_unary

        async def appel(requete, contexte):
            jeton = correlation_id.set(cid)
            debut = time.perf_counter()
            code = "OK"
            try:
                return await appel_original(requete, contexte)
            except grpc.aio.AbortError:
                code = contexte.code().name if contexte.code() else "UNKNOWN"
                raise
            except Exception:
                code = "INTERNAL"
                raise
            finally:
                APPELS.labels(methode, code).inc()
                DUREE.labels(methode).observe(time.perf_counter() - debut)
                correlation_id.reset(jeton)

        return grpc.unary_unary_rpc_method_handler(
            appel, request_deserializer=gestionnaire.request_deserializer,
            response_serializer=gestionnaire.response_serializer)


def valider_uuid(valeur: str) -> str:
    try:
        return str(uuid.UUID(valeur))
    except ValueError:
        return ""


class ServiceInventaire(pb_grpc.InventaireServicer):
    def __init__(self, pool: asyncpg.Pool, verrou: VerrouEtcd):
        self.pool = pool
        self.verrou = verrou

    async def BloquerPlace(self, requete: pb.DemandeBlocage, contexte):
        evenement_id = valider_uuid(requete.evenement_id)
        if not evenement_id or requete.numero_place < 1 or not requete.reservation_id:
            await contexte.abort(grpc.StatusCode.INVALID_ARGUMENT, "requête invalide")
        duree = min(max(requete.duree_secondes or 600, 10), DUREE_MAX_S)
        cle = f"/ticketflow/verrous/places/{evenement_id}/{requete.numero_place}"
        try:
            # Raccourci : sous forte demande, la plupart des requêtes visent une place qui vient
            # d'être prise. Inutile alors de solliciter etcd (3 écritures Raft) pour la refuser.
            await depot.verifier_disponible(self.pool, evenement_id, requete.numero_place, requete.reservation_id)
            # 1re ligne de défense : verrou distribué etcd (exclusion mutuelle entre réplicas).
            async with self.verrou.verrouiller(cle) as jeton:
                # 2e ligne de défense : UPDATE conditionnel + jeton de clôture.
                blocage = await depot.bloquer(self.pool, evenement_id, requete.numero_place,
                                              requete.reservation_id, duree, jeton)
        except VerrouOccupe:
            CONFLITS.labels("verrou_occupe").inc()
            await contexte.abort(grpc.StatusCode.ABORTED, "place en cours de réservation par un autre client")
        except depot.PlaceIntrouvable:
            await contexte.abort(grpc.StatusCode.NOT_FOUND, "place introuvable")
        except depot.PlaceIndisponible as exc:
            CONFLITS.labels("deja_prise").inc()
            await contexte.abort(grpc.StatusCode.FAILED_PRECONDITION, f"place indisponible ({exc.statut})")
        except depot.JetonPerime as exc:
            CONFLITS.labels("jeton_perime").inc()
            log(logger, logging.WARNING, "écriture refusée par le jeton de clôture", detail=str(exc))
            await contexte.abort(grpc.StatusCode.FAILED_PRECONDITION, "jeton de clôture périmé")
        except (EtcdIndisponible, OSError, asyncpg.PostgresConnectionError) as exc:
            # CP : sans quorum etcd, on refuse plutôt que de risquer une survente.
            log(logger, logging.ERROR, "dépendance indisponible", erreur=repr(exc)[:200])
            await contexte.abort(grpc.StatusCode.UNAVAILABLE, "verrou ou base indisponible")
        log(logger, logging.INFO, "place bloquée", evenement_id=evenement_id, numero=blocage.numero,
            reservation_id=requete.reservation_id, jeton=jeton)
        return pb.ResultatBlocage(place_id=blocage.place_id, numero_place=blocage.numero,
                                  prix_centimes=blocage.prix_centimes, expire_a=blocage.expire_a.isoformat(),
                                  jeton_cloture=jeton)

    async def VendrePlace(self, requete: pb.OperationPlace, contexte):
        evenement_id = valider_uuid(requete.evenement_id)
        if not evenement_id:
            await contexte.abort(grpc.StatusCode.INVALID_ARGUMENT, "evenement_id invalide")
        try:
            statut = await depot.vendre(self.pool, evenement_id, requete.numero_place, requete.reservation_id)
        except depot.PlaceIntrouvable:
            await contexte.abort(grpc.StatusCode.NOT_FOUND, "place introuvable")
        except depot.PlaceIndisponible as exc:
            await contexte.abort(grpc.StatusCode.FAILED_PRECONDITION, f"blocage expiré ou perdu ({exc.statut})")
        return pb.Ack(ok=True, statut=statut)

    async def LibererPlace(self, requete: pb.OperationPlace, contexte):
        evenement_id = valider_uuid(requete.evenement_id)
        if not evenement_id:
            await contexte.abort(grpc.StatusCode.INVALID_ARGUMENT, "evenement_id invalide")
        try:
            statut = await depot.liberer(self.pool, evenement_id, requete.numero_place, requete.reservation_id)
        except depot.PlaceIntrouvable:
            await contexte.abort(grpc.StatusCode.NOT_FOUND, "place introuvable")
        return pb.Ack(ok=True, statut=statut)

    async def EtatPlaces(self, requete: pb.EvenementId, contexte):
        evenement_id = valider_uuid(requete.evenement_id)
        if not evenement_id:
            await contexte.abort(grpc.StatusCode.INVALID_ARGUMENT, "evenement_id invalide")
        lignes = await depot.plan(self.pool, evenement_id)
        if not lignes:
            await contexte.abort(grpc.StatusCode.NOT_FOUND, "aucune place pour cet événement")
        return pb.PlanPlaces(evenement_id=evenement_id,
                             places=[pb.Place(numero=lg["numero"], statut=lg["statut"]) for lg in lignes])
