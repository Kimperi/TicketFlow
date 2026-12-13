"""Tests unitaires du verrou etcd, avec un faux etcd (httpx.MockTransport)."""
import json

import httpx
import pytest

from app.verrou import EtcdIndisponible, VerrouEtcd, VerrouOccupe


class FauxEtcd:
    """Simule le strict nécessaire de l'API v3 : bail, transaction, révocation."""

    def __init__(self):
        self.cles: dict[str, str] = {}
        self.revision = 100
        self.baux = 0

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        corps = json.loads(requete.content or b"{}")
        chemin = requete.url.path
        if chemin == "/v3/lease/grant":
            self.baux += 1
            return httpx.Response(200, json={"ID": str(self.baux), "TTL": str(corps["TTL"])})
        if chemin == "/v3/kv/txn":
            cle = corps["compare"][0]["key"]
            if cle in self.cles:
                return httpx.Response(200, json={"header": {"revision": str(self.revision)}})
            self.revision += 1
            self.cles[cle] = corps["success"][0]["request_put"]["lease"]
            return httpx.Response(200, json={"header": {"revision": str(self.revision)}, "succeeded": True})
        if chemin == "/v3/lease/revoke":  # révoquer un bail supprime les clés qui lui sont attachées
            self.cles = {cle: bail for cle, bail in self.cles.items() if bail != corps["ID"]}
            return httpx.Response(200, json={})
        return httpx.Response(404)


@pytest.fixture
def etcd():
    return FauxEtcd()


async def test_jetons_strictement_croissants(etcd):
    verrou = VerrouEtcd(["http://etcd"], transport=httpx.MockTransport(etcd))
    jetons = []
    for _ in range(3):
        async with verrou.verrouiller("/place/1") as jeton:
            jetons.append(jeton)
    assert jetons == sorted(jetons) and len(set(jetons)) == 3


async def test_verrou_deja_pris(etcd):
    verrou = VerrouEtcd(["http://etcd"], transport=httpx.MockTransport(etcd))
    async with verrou.verrouiller("/place/1"):
        with pytest.raises(VerrouOccupe):
            async with verrou.verrouiller("/place/1", essais=2, pause_s=0):
                pass
    # Libéré à la sortie du bloc : on peut le reprendre.
    async with verrou.verrouiller("/place/1"):
        pass


async def test_bascule_sur_un_autre_noeud(etcd):
    def transport(requete):
        if requete.url.host == "etcd1":
            raise httpx.ConnectError("nœud en panne")
        return etcd(requete)

    verrou = VerrouEtcd(["http://etcd1", "http://etcd2"], transport=httpx.MockTransport(transport))
    async with verrou.verrouiller("/place/1") as jeton:
        assert jeton > 0


async def test_noeud_injoignable_bascule_avant_la_deadline_grpc(etcd):
    # Pod etcd supprimé : son IP ne répond plus, la connexion expire (ConnectTimeout).
    def transport(requete):
        if requete.url.host == "etcd1":
            raise httpx.ConnectTimeout("pas de réponse au SYN")
        return etcd(requete)

    verrou = VerrouEtcd(["http://etcd1", "http://etcd2"], transport=httpx.MockTransport(transport))
    async with verrou.verrouiller("/place/1") as jeton:
        assert jeton > 0


async def test_delai_de_connexion_court_puis_normal_si_aucun_autre_noeud(etcd):
    # Un seul nœud, sain mais saturé par une rafale de connexions : le délai court expire,
    # le second passage réessaie le même nœud avec le délai normal.
    delais = []

    def transport(requete):
        delais.append(requete.extensions["timeout"]["connect"])
        if len(delais) == 1:
            raise httpx.ConnectTimeout("rafale")
        return etcd(requete)

    verrou = VerrouEtcd(["http://etcd"], transport=httpx.MockTransport(transport))
    # Le délai court doit rester très inférieur à la deadline de reservation (1,5 s).
    assert verrou.connexion_s <= 0.5
    async with verrou.verrouiller("/place/1") as jeton:
        assert jeton > 0
    assert delais[:2] == [verrou.connexion_s, verrou.timeout_s]


async def test_aucun_noeud_disponible():
    def transport(_requete):
        raise httpx.ConnectError("panne totale")

    verrou = VerrouEtcd(["http://etcd1", "http://etcd2"], transport=httpx.MockTransport(transport))
    with pytest.raises(EtcdIndisponible):
        async with verrou.verrouiller("/place/1"):
            pass


async def test_liberer_ne_supprime_pas_le_verrou_d_un_autre(etcd):
    """Notre bail a expiré et un autre client a pris le verrou : libérer ne doit pas le lui voler."""
    verrou = VerrouEtcd(["http://etcd"], transport=httpx.MockTransport(etcd))
    bail_a, _ = await verrou.acquerir("/place/1")
    etcd.cles.clear()                               # expiration du bail de A (TTL)
    bail_b, _ = await verrou.acquerir("/place/1")   # B prend le verrou
    await verrou.liberer("/place/1", bail_a)        # A, en retard, « libère »
    assert etcd.cles  # le verrou de B est toujours là
    await verrou.liberer("/place/1", bail_b)
    assert not etcd.cles
