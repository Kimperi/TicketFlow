#!/usr/bin/env python3
"""Données de démonstration : un compte admin et l'événement « Match MAS – WAC ».

Passe par l'API publique (gateway), comme un vrai client. Idempotent : peut être relancé.
Utilise uniquement la bibliothèque standard.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

ADMIN = {"email": "admin@ticketflow.ma", "mot_de_passe": "admin123", "nom": "Admin TicketFlow"}
EVENEMENTS = [
    {"nom": "Match MAS – WAC", "lieu": "Complexe sportif de Fès", "date_evenement": "2027-03-14T20:00:00+01:00",
     "prix_dh": 50, "nombre_places": 100, "description": "Botola Pro – 22e journée"},
    {"nom": "Festival des Musiques Sacrées", "lieu": "Bab Al Makina, Fès",
     "date_evenement": "2027-06-05T21:00:00+01:00",
     "prix_dh": 200, "nombre_places": 60, "description": "Soirée d'ouverture"},
]


def appel(gateway: str, methode: str, chemin: str, corps=None, jeton=None):
    donnees = json.dumps(corps).encode() if corps is not None else None
    requete = urllib.request.Request(gateway + chemin, data=donnees, method=methode)
    requete.add_header("Content-Type", "application/json")
    if jeton:
        requete.add_header("Authorization", f"Bearer {jeton}")
    try:
        with urllib.request.urlopen(requete, timeout=10) as reponse:
            return reponse.status, json.loads(reponse.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"null")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway", default="http://localhost:8080")
    gateway = parser.parse_args().gateway

    for _ in range(30):  # attendre que la gateway réponde
        try:
            urllib.request.urlopen(gateway + "/api/evenements", timeout=2)  # gateway et catalogue prêts
            break
        except OSError:
            time.sleep(2)

    code, reponse = appel(gateway, "POST", "/api/auth/inscription", ADMIN)
    if code == 409:
        code, reponse = appel(gateway, "POST", "/api/auth/connexion",
                              {"email": ADMIN["email"], "mot_de_passe": ADMIN["mot_de_passe"]})
    if code not in (200, 201):
        print(f"Échec de connexion admin : {code} {reponse}", file=sys.stderr)
        return 1
    jeton = reponse["jeton"]
    print(f"✔ admin : {ADMIN['email']} / {ADMIN['mot_de_passe']}")

    _, existants = appel(gateway, "GET", "/api/evenements")
    noms = {e["nom"] for e in existants or []}
    for evenement in EVENEMENTS:
        if evenement["nom"] in noms:
            print(f"• déjà présent : {evenement['nom']}")
            continue
        code, cree = appel(gateway, "POST", "/api/evenements", evenement, jeton)
        if code != 201:
            print(f"Échec création {evenement['nom']} : {code} {cree}", file=sys.stderr)
            return 1
        print(f"✔ événement créé : {cree['nom']} ({cree['nombre_places']} places) id={cree['id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
