"""Outils des tests bout en bout : ils parlent à la pile démarrée (make up), comme un client."""
import os
import time
import uuid

import httpx
import pytest

GATEWAY = os.getenv("GATEWAY", "http://localhost:8080")
RABBITMQ_API = os.getenv("RABBITMQ_API", "http://localhost:15672")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
MAILPIT = os.getenv("MAILPIT", "http://localhost:8025")


@pytest.fixture(scope="session")
def api():
    with httpx.Client(base_url=GATEWAY + "/api", timeout=10) as client:
        try:
            client.get("/evenements").raise_for_status()
        except httpx.HTTPError:
            pytest.skip("pile non démarrée : lancez `make up && make seed`")
        yield client


def nouvel_utilisateur(api, suffixe: str = "") -> dict:
    email = f"test{suffixe}.{uuid.uuid4().hex[:8]}@exemple.ma"
    r = api.post("/auth/inscription", json={"email": email, "mot_de_passe": "secret123", "nom": "Test"})
    r.raise_for_status()
    return {"email": email, "entetes": {"Authorization": f"Bearer {r.json()['jeton']}"}}


@pytest.fixture(scope="session")
def admin(api):
    r = api.post("/auth/connexion", json={"email": "admin@ticketflow.ma", "mot_de_passe": "admin123"})
    if r.status_code != 200:
        pytest.skip("admin absent : lancez `make seed`")
    return {"Authorization": f"Bearer {r.json()['jeton']}"}


@pytest.fixture
def evenement(api, admin):
    """Un événement neuf de 10 places pour chaque test (isolation)."""
    r = api.post("/evenements", headers=admin, json={
        "nom": f"Test e2e {uuid.uuid4().hex[:6]}", "lieu": "Salle de test", "date_evenement": "2027-01-01T20:00:00Z",
        "prix_dh": 30, "nombre_places": 10})
    r.raise_for_status()
    evenement_id = r.json()["id"]
    attendre(lambda: api.get(f"/evenements/{evenement_id}/places").status_code == 200, "création des places")
    return evenement_id


def attendre(condition, description: str, delai_s: float = 20, pause_s: float = 0.3):
    fin = time.monotonic() + delai_s
    while time.monotonic() < fin:
        resultat = condition()
        if resultat:
            return resultat
        time.sleep(pause_s)
    raise AssertionError(f"délai dépassé en attendant : {description}")


def reserver(api, utilisateur, evenement_id, numero, cle=None):
    entetes = {**utilisateur["entetes"], "Idempotency-Key": cle or str(uuid.uuid4())}
    return api.post("/reservations", headers=entetes, json={"evenement_id": evenement_id, "numero_place": numero})


def statut_place(api, evenement_id, numero):
    places = api.get(f"/evenements/{evenement_id}/places").json()["places"]
    return next(p["statut"] for p in places if p["numero"] == numero)
