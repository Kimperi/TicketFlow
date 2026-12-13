"""Verrou distribué etcd avec jeton de clôture (cours V.2).

etcd est une base clé-valeur répliquée par Raft (CP) : une écriture n'est validée que si
une majorité de nœuds l'accepte. On l'utilise via son API HTTP/JSON v3 (pas de dépendance
à une bibliothèque cliente).

Algorithme :
1. on obtient un BAIL (lease) de quelques secondes : si le processus meurt ou se fige, le
   verrou disparaît tout seul à l'expiration du bail ;
2. transaction atomique : « si la clé n'existe pas (create_revision = 0), créer la clé
   attachée au bail » ;
3. si la transaction réussit, la RÉVISION etcd de cette écriture sert de JETON DE CLÔTURE :
   elle est strictement croissante dans tout le cluster.

Pourquoi un jeton ? Un client peut obtenir le verrou, se figer (pause du ramasse-miettes),
perdre son bail, puis se réveiller et écrire alors qu'un autre détient le verrou. La base
refuse toute écriture dont le jeton est plus petit que le dernier vu (voir depot.py).
"""
import asyncio
import base64
import logging
from contextlib import asynccontextmanager

import httpx
from prometheus_client import Counter, Histogram

from commun.logs import log

logger = logging.getLogger("inventaire.verrou")
VERROUS = Counter("verrous_etcd_total", "Tentatives d'acquisition de verrou etcd", ["resultat"])
DUREE_ETCD = Histogram("etcd_requete_duree_secondes", "Durée des requêtes HTTP vers etcd", ["operation"],
                       buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))


class VerrouOccupe(Exception):
    """Un autre client détient déjà le verrou."""


class EtcdIndisponible(Exception):
    """Aucun nœud etcd n'a répondu (ou pas de quorum)."""


def b64(texte: str) -> str:
    return base64.b64encode(texte.encode()).decode()


class VerrouEtcd:
    def __init__(self, endpoints: list[str], timeout_s: float = 2.0, connexion_s: float = 0.3,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.endpoints = endpoints
        self.timeout_s = timeout_s
        self.connexion_s = connexion_s
        self.client = httpx.AsyncClient(timeout=timeout_s, transport=transport)
        self._prefere = 0  # index du dernier nœud qui a répondu

    async def fermer(self) -> None:
        await self.client.aclose()

    async def _post(self, chemin: str, corps: dict) -> dict:
        """Envoie la requête au nœud préféré, puis bascule sur les autres en cas d'échec.

        1er passage : délai de CONNEXION court. Un nœud dont le pod a été supprimé ne répond
        plus au SYN ; attendre le délai normal (2 s) dépasserait la deadline gRPC de l'appelant
        (1,5 s) au lieu de basculer vite sur un autre membre (cours V.2, timeouts).
        2e passage, seulement pour les nœuds qui ont expiré à la connexion : délai normal. Une
        rafale de connexions peut ralentir un nœud sain ; s'il n'y a pas d'autre nœud, on patiente.
        """
        derniere_erreur: Exception | None = None
        n = len(self.endpoints)
        a_essayer = [(self._prefere + i) % n for i in range(n)]
        for connexion_s in (self.connexion_s, self.timeout_s):
            lents: list[int] = []
            for index in a_essayer:
                try:
                    with DUREE_ETCD.labels(chemin.rsplit("/", 1)[-1]).time():
                        reponse = await self.client.post(
                            self.endpoints[index] + chemin, json=corps,
                            timeout=httpx.Timeout(self.timeout_s, connect=connexion_s))
                    if reponse.status_code >= 500:
                        raise EtcdIndisponible(reponse.text[:200])
                    reponse.raise_for_status()
                    self._prefere = index
                    return reponse.json()
                except (httpx.HTTPError, EtcdIndisponible) as exc:
                    derniere_erreur = exc
                    if isinstance(exc, httpx.ConnectTimeout):
                        lents.append(index)
                    log(logger, logging.WARNING, "nœud etcd en échec, bascule", noeud=self.endpoints[index],
                        erreur=repr(exc)[:200])
            a_essayer = lents
            if not a_essayer:
                break
        raise EtcdIndisponible(str(derniere_erreur))

    async def acquerir(self, cle: str, ttl_s: int = 5) -> tuple[str, int] | None:
        """Retourne (id_bail, jeton_cloture) ou None si le verrou est déjà pris."""
        bail = (await self._post("/v3/lease/grant", {"TTL": ttl_s}))["ID"]
        reponse = await self._post("/v3/kv/txn", {
            "compare": [{"key": b64(cle), "result": "EQUAL", "target": "CREATE", "create_revision": "0"}],
            "success": [{"request_put": {"key": b64(cle), "value": b64("verrou"), "lease": bail}}],
            "failure": [],
        })
        if reponse.get("succeeded"):
            VERROUS.labels("acquis").inc()
            return bail, int(reponse["header"]["revision"])
        VERROUS.labels("occupe").inc()
        await self._revoquer(bail)
        return None

    async def liberer(self, cle: str, bail: str) -> None:
        # On RÉVOQUE le bail au lieu de supprimer la clé : etcd efface alors les seules clés
        # attachées à CE bail. Un deleterange sur la clé pourrait effacer le verrou d'un autre
        # détenteur si notre bail avait déjà expiré. Et c'est un aller-retour de moins.
        await self._revoquer(bail)

    async def _revoquer(self, bail: str) -> None:
        try:
            await self._post("/v3/lease/revoke", {"ID": bail})
        except EtcdIndisponible:
            pass  # le bail expirera tout seul (TTL)

    async def sante(self) -> bool:
        for endpoint in self.endpoints:
            try:
                reponse = await self.client.get(endpoint + "/health")
                if reponse.json().get("health") == "true":
                    return True
            except (httpx.HTTPError, ValueError):
                continue
        return False

    @asynccontextmanager
    async def verrouiller(self, cle: str, ttl_s: int = 5, essais: int = 3, pause_s: float = 0.05):
        """Usage : async with verrou.verrouiller(cle) as jeton: ..."""
        for n in range(essais):
            resultat = await self.acquerir(cle, ttl_s)
            if resultat:
                bail, jeton = resultat
                try:
                    yield jeton
                finally:
                    try:
                        await self.liberer(cle, bail)
                    except EtcdIndisponible:
                        pass  # le bail expirera
                return
            if n < essais - 1:
                await asyncio.sleep(pause_s * (n + 1))
        raise VerrouOccupe(cle)
