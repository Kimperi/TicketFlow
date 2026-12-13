#!/usr/bin/env python3
"""Vérifie en base, après un test de charge, qu'AUCUNE place n'a été vendue deux fois.

Chaque service a sa propre base : on interroge les trois (inventaire, reservation, paiement)
et on croise les résultats. Bibliothèque standard uniquement ; les requêtes passent par psql
dans le conteneur PostgreSQL (ou dans le pod, avec --kubernetes).

Usage : python3 tests/load/verifier_survente.py [--evenement NOM_OU_ID] [--kubernetes]
"""
import argparse
import subprocess
import sys
import time
from collections import Counter

COMPOSE = ["docker", "compose", "-f", "deploy/compose/docker-compose.yml", "exec", "-T", "postgres"]
KUBECTL = ["kubectl", "-n", "ticketflow", "exec", "-i", "postgres-0", "--"]


def sql(prefixe: list[str], base: str, requete: str) -> list[list[str]]:
    sortie = subprocess.run(prefixe + ["psql", "-U", "postgres", "-d", base, "-At", "-F", "\t", "-c", requete],
                            capture_output=True, text=True, check=True).stdout
    return [ligne.split("\t") for ligne in sortie.strip().splitlines() if ligne]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evenement", help="nom ou id (par défaut : dernier « Rush k6 »)")
    parser.add_argument("--kubernetes", action="store_true")
    args = parser.parse_args()
    prefixe = KUBECTL if args.kubernetes else COMPOSE

    filtre = (f"id::text = '{args.evenement}' OR nom = '{args.evenement}'" if args.evenement
              else "nom LIKE 'Rush k6%'")
    lignes = sql(prefixe, "catalogue",
                 f"SELECT id, nom, nombre_places FROM evenements WHERE {filtre} ORDER BY cree_a DESC LIMIT 1")
    if not lignes:
        print("Aucun événement à vérifier (lancez d'abord `make rush`).")
        return 1
    evenement_id, nom, capacite = lignes[0][0], lignes[0][1], int(lignes[0][2])
    print(f"Vérification de « {nom} » ({capacite} places)\n")

    # 1. Attendre que la saga soit terminée (plus aucune réservation en attente de paiement).
    for _ in range(90):
        en_attente = int(sql(prefixe, "reservation", "SELECT count(*) FROM reservations WHERE "
                             f"evenement_id = '{evenement_id}' AND statut = 'EN_ATTENTE_PAIEMENT'")[0][0])
        if en_attente == 0:
            break
        print(f"  … {en_attente} réservation(s) encore en attente de paiement")
        time.sleep(2)
    time.sleep(3)  # laisser passer les derniers remboursements

    places = sql(prefixe, "inventaire", "SELECT numero, statut, coalesce(reservation_id, '') FROM places "
                 f"WHERE evenement_id = '{evenement_id}'")
    reservations = sql(prefixe, "reservation", "SELECT id, numero_place, statut FROM reservations "
                       f"WHERE evenement_id = '{evenement_id}'")
    paiements = {r[0]: r[1] for r in sql(prefixe, "paiement", "SELECT reservation_id, statut FROM paiements "
                                         f"WHERE evenement_id = '{evenement_id}'")}

    vendues = {int(n): rid for n, statut, rid in places if statut == "VENDUE"}
    confirmees = {rid: int(n) for rid, n, statut in reservations if statut == "CONFIRMEE"}
    annulees = {rid for rid, _n, statut in reservations if statut == "ANNULEE"}
    doublons = [n for n, c in Counter(confirmees.values()).items() if c > 1]

    verifications = [
        ("places vendues ≤ capacité", len(vendues) <= capacite, f"{len(vendues)} / {capacite}"),
        ("aucune place confirmée pour deux réservations", not doublons, f"doublons : {doublons or 'aucun'}"),
        ("place VENDUE ⇔ réservation CONFIRMEE (même réservation)",
         {rid: n for n, rid in vendues.items()} == confirmees,
         f"{len(vendues)} vendues, {len(confirmees)} confirmées"),
        ("toute réservation confirmée a un paiement ACCEPTE",
         all(paiements.get(rid) == "ACCEPTE" for rid in confirmees),
         f"{sum(paiements.get(rid) == 'ACCEPTE' for rid in confirmees)} / {len(confirmees)}"),
        ("aucun client débité pour une réservation annulée",
         all(paiements.get(rid) != "ACCEPTE" for rid in annulees),
         f"{sum(paiements.get(rid) == 'REMBOURSE' for rid in annulees)} remboursement(s)"),
        ("aucune réservation bloquée en attente", all(s != "EN_ATTENTE_PAIEMENT" for _r, _n, s in reservations),
         f"{len(reservations)} réservations au total"),
    ]
    refus = sum(1 for s in paiements.values() if s == "REFUSE")
    print(f"{'Vérification':<60} Résultat")
    print("-" * 90)
    for libelle, ok, detail in verifications:
        print(f"{libelle:<60} {'✔' if ok else '✘'}  {detail}")
    print(f"\nRéservations : {len(reservations)} · confirmées : {len(confirmees)} · annulées : {len(annulees)} "
          f"(dont {refus} paiement(s) refusé(s) par la banque simulée)")
    ok = all(v[1] for v in verifications)
    print("\nRÉSULTAT :", "ZÉRO SURVENTE ✔" if ok else "INCOHÉRENCE DÉTECTÉE ✘")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
