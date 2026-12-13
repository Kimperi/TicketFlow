#!/usr/bin/env python3
"""Chaos n°4 — pannes de nœuds etcd (consensus Raft, cours V.2).

Cluster de 3 nœuds : quorum = 2.
- 1 nœud tombe : le quorum est conservé, les réservations continuent ;
- 2 nœuds tombent : plus de quorum, plus aucun verrou ne peut être accordé. L'inventaire
  (choix CP du théorème CAP) REFUSE de bloquer des places plutôt que de risquer une survente ;
  la lecture du plan, elle, reste possible ;
- les nœuds reviennent : Raft se resynchronise, le service reprend sans intervention.
"""
import sys

from _commun import (
    attendre,
    compose,
    compose_sortie,
    conclure,
    constater,
    info,
    jeton_admin,
    nouveau_client,
    nouvel_evenement,
    requete,
    reserver,
    titre,
)


def statut_cluster() -> None:
    try:
        sortie = compose_sortie("exec", "-T", "etcd1", "etcdctl", "--command-timeout=2s", "endpoint", "status",
                                "--cluster", "-w", "table")
        for ligne in sortie.splitlines():
            info(ligne)
    except Exception:  # noqa: BLE001
        info("(statut du cluster indisponible : quorum perdu)")


def cluster_sain() -> bool:
    sortie = compose_sortie("exec", "-T", "etcd1", "etcdctl", "--command-timeout=2s", "endpoint", "health",
                            "--cluster")
    return sortie.count("is healthy") == 3


titre("Préparation : un événement de 10 places, cluster etcd sain")
evenement = nouvel_evenement(jeton_admin(), "Chaos etcd")
client = nouveau_client("chaos.etcd")
statut_cluster()

try:
    titre("Panne d'un nœud : docker compose kill etcd3 (il reste 2/3 nœuds = quorum)")
    compose("kill", "etcd3")
    r = reserver(client, evenement, 1)
    info(f"place 1 → HTTP {r.code} en {r.duree_ms:.0f} ms")
    constater(r.code == 202, "réservation acceptée : Raft tolère la perte d'un nœud sur trois")

    titre("Panne d'un 2e nœud : docker compose kill etcd2 (1/3 nœud = PLUS de quorum)")
    compose("kill", "etcd2")
    r = reserver(client, evenement, 2)
    info(f"place 2 → HTTP {r.code} en {r.duree_ms:.0f} ms : {r.corps.get('detail', '')}")
    constater(r.code == 503, "réservation REFUSÉE (CP) : pas de verrou sans quorum, donc pas de risque de survente")
    plan = requete("GET", f"/api/evenements/{evenement}/places")
    constater(plan.code == 200, "le plan des places reste consultable (lecture sans etcd)")
finally:
    titre("Rétablissement : docker compose start etcd2 etcd3")
    compose("start", "etcd2", "etcd3")

constater(attendre(cluster_sain, 30), "les 3 nœuds sont de nouveau sains (Raft resynchronisé)")
statut_cluster()
constater(attendre(lambda: reserver(client, evenement, 3).code == 202, 30, pas_s=2),
          "les réservations reprennent sans intervention")
sys.exit(conclure("Pannes de nœuds etcd"))
