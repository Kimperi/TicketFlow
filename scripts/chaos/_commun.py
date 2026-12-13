"""Outils communs aux scénarios de chaos (bibliothèque standard uniquement).

Chaque scénario : provoque une panne réelle (docker compose kill/stop, toxiproxy), observe
le comportement depuis l'extérieur (API publique, RabbitMQ, base), puis rétablit la situation.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

GATEWAY = os.environ.get("GATEWAY", "http://localhost:8080")
TOXIPROXY_API = os.environ.get("TOXIPROXY_API", "http://localhost:8474")
COMPOSE = ["docker", "compose", "-f", "deploy/compose/docker-compose.yml"]
ADMIN = {"email": os.environ.get("ADMIN_EMAIL", "admin@ticketflow.ma"),
         "mot_de_passe": os.environ.get("ADMIN_MOT_DE_PASSE", "admin123")}
_echecs: list[str] = []


def titre(texte: str) -> None:
    print(f"\n\033[1;34m▶ {texte}\033[0m", flush=True)


def info(texte: str) -> None:
    print(f"  · {texte}", flush=True)


def constater(condition: bool, texte: str) -> bool:
    symbole = "\033[32m✔" if condition else "\033[31m✘"
    print(f"  {symbole}\033[0m {texte}", flush=True)
    if not condition:
        _echecs.append(texte)
    return condition


def conclure(scenario: str) -> int:
    print()
    if _echecs:
        print(f"\033[1;31m✘ {scenario} : {len(_echecs)} constat(s) en échec\033[0m")
        return 1
    print(f"\033[1;32m✔ {scenario} : comportement conforme\033[0m")
    return 0


@dataclass
class Reponse:
    code: int
    corps: dict | list | str
    entetes: dict
    duree_ms: float


def requete(methode: str, url: str, corps=None, jeton: str | None = None, entetes: dict | None = None,
            timeout: float = 20) -> Reponse:
    if not url.startswith("http"):
        url = GATEWAY + url
    donnees = json.dumps(corps).encode() if corps is not None else None
    req = urllib.request.Request(url, data=donnees, method=methode)
    req.add_header("Content-Type", "application/json")
    if jeton:
        req.add_header("Authorization", f"Bearer {jeton}")
    for cle, valeur in (entetes or {}).items():
        req.add_header(cle, valeur)
    debut = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code, brut, h = r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as err:
        code, brut, h = err.code, err.read(), dict(err.headers)
    duree = (time.perf_counter() - debut) * 1000
    try:
        contenu = json.loads(brut) if brut else {}
    except ValueError:
        contenu = brut.decode(errors="replace")
    return Reponse(code, contenu, {k.lower(): v for k, v in h.items()}, duree)


def compose(*args: str, env: dict | None = None) -> None:
    subprocess.run(COMPOSE + list(args), check=True, capture_output=True,
                   env={**os.environ, **(env or {})})


def compose_sortie(*args: str) -> str:
    return subprocess.run(COMPOSE + list(args), check=True, capture_output=True, text=True).stdout


def attendre(condition, delai_s: float, pas_s: float = 0.5) -> bool:
    fin = time.monotonic() + delai_s
    while time.monotonic() < fin:
        try:
            if condition():
                return True
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(pas_s)
    return False


def jeton_admin() -> str:
    r = requete("POST", "/api/auth/connexion", ADMIN)
    if r.code != 200:
        sys.exit("Admin introuvable : lancez `make up` puis `make seed`.")
    return r.corps["jeton"]


def nouveau_client(prefixe: str, carte: str = "+accepte") -> str:
    """Crée un client ; « +accepte » dans l'email = carte de test toujours acceptée par la banque."""
    email = f"{prefixe}.{uuid.uuid4().hex[:8]}{carte}@exemple.ma"
    r = requete("POST", "/api/auth/inscription", {"email": email, "mot_de_passe": "secret123", "nom": prefixe})
    assert r.code == 201, r
    return r.corps["jeton"]


def nouvel_evenement(admin: str, nom: str, places: int = 10) -> str:
    r = requete("POST", "/api/evenements", {
        "nom": f"{nom} {time.strftime('%H:%M:%S')}", "lieu": "Banc d'essai chaos",
        "date_evenement": "2027-06-01T20:00:00Z", "prix_dh": 100, "nombre_places": places}, admin)
    assert r.code == 201, r
    evenement_id = r.corps["id"]
    assert attendre(lambda: requete("GET", f"/api/evenements/{evenement_id}/places").code == 200, 30), \
        "l'inventaire n'a pas créé les places"
    return evenement_id


def reserver(jeton: str, evenement_id: str, numero: int) -> Reponse:
    return requete("POST", "/api/reservations", {"evenement_id": evenement_id, "numero_place": numero}, jeton,
                   {"Idempotency-Key": str(uuid.uuid4())})


def statut_reservation(jeton: str, reservation_id: str) -> str:
    return requete("GET", f"/api/reservations/{reservation_id}", jeton=jeton).corps["statut"]


def statut_place(evenement_id: str, numero: int) -> str:
    plan = requete("GET", f"/api/evenements/{evenement_id}/places").corps
    return next(p["statut"] for p in plan["places"] if p["numero"] == numero)


def file_rabbitmq(nom: str) -> int:
    """Messages dans une file (rabbitmqctl est exact ; l'API de gestion a quelques secondes de retard)."""
    sortie = compose_sortie("exec", "-T", "rabbitmq", "rabbitmqctl", "list_queues", "-q", "--no-table-headers",
                            "name", "messages")
    for ligne in sortie.splitlines():
        champs = ligne.split()
        if champs and champs[0] == nom:
            return int(champs[1])
    return 0


def metrique_gateway(nom: str, etiquette: str) -> float | None:
    with urllib.request.urlopen(f"{GATEWAY}/metrics", timeout=5) as r:
        for ligne in r.read().decode().splitlines():
            if ligne.startswith(nom) and etiquette in ligne:
                return float(ligne.rsplit(" ", 1)[1])
    return None


def sql(base: str, requete_sql: str) -> str:
    return compose_sortie("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", base, "-At", "-c",
                          requete_sql).strip()
