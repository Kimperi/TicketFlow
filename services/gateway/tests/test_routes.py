import jwt
import pytest
from fastapi.testclient import TestClient

import app.main as gw


class LimiteurOk:
    async def consommer(self, identite):
        return True, 10


@pytest.fixture
def client(monkeypatch):
    # On n'exécute pas le lifespan (pas de Redis) : on injecte un état minimal.
    gw.etat.clear()
    gw.etat.update({"limiteur": LimiteurOk(), "clients": {}, "disjoncteurs": {}})
    return TestClient(gw.app)


def jeton(role="client"):
    return jwt.encode({"sub": "u1", "email": "a@b.ma", "nom": "A", "role": role}, gw.JWT_SECRET, algorithm="HS256")


def test_route_inconnue(client):
    assert client.get("/api/inexistant").status_code == 404


def test_reservation_exige_un_jeton(client):
    assert client.post("/api/reservations", json={}).status_code == 401


def test_jeton_falsifie_refuse(client):
    faux = jwt.encode({"sub": "u1", "email": "x", "role": "admin"}, "mauvais-secret", algorithm="HS256")
    r = client.get("/api/mes-reservations", headers={"Authorization": f"Bearer {faux}"})
    assert r.status_code == 401


def test_stats_reservees_aux_admins(client):
    r = client.get("/api/stats", headers={"Authorization": f"Bearer {jeton('client')}"})
    assert r.status_code == 403


def test_creation_evenement_exige_connexion(client):
    assert client.post("/api/evenements", json={}).status_code == 401
