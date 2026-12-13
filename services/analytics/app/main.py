"""Service analytics : statistiques de ventes en temps réel, calculées depuis le journal Kafka.

- groupe de consommateurs « analytics » : chaque partition du topic est lue par un seul
  membre du groupe (cours VI.1) ; ajouter des réplicas répartit les partitions ;
- « au moins une fois » : on traite PUIS on enregistre l'offset ; un doublon éventuel est
  écarté grâce au message_id (script Lua atomique dans Redis) ;
- cohérence ÉVENTUELLE : le tableau de bord peut avoir quelques secondes de retard ;
- POST /admin/rejouer : efface les statistiques et RELIT tout le journal depuis l'offset 0.
  C'est impossible avec RabbitMQ (un message lu est supprimé) : c'est la force de Kafka.
"""
import asyncio
import json
import logging
from contextlib import asynccontextmanager

import redis.asyncio as redis
from aiokafka import AIOKafkaConsumer
from aiokafka.errors import KafkaConnectionError
from fastapi.responses import StreamingResponse
from prometheus_client import Counter, Gauge

from commun.config import env
from commun.logs import configurer_logs, log
from commun.resilience import attente_avec_gigue
from commun.web import creer_app

configurer_logs("analytics")
logger = logging.getLogger("analytics")

KAFKA_BOOTSTRAP = env("KAFKA_BOOTSTRAP", "localhost:9094")
TOPIC = env("KAFKA_TOPIC", "ventes")
REDIS_URL = env("REDIS_URL", "redis://localhost:6379/2")

LAG = Gauge("analytics_kafka_lag", "Messages Kafka pas encore traités (lag du groupe)")
TRAITES = Counter("analytics_evenements_total", "Événements Kafka traités", ["type", "resultat"])

# Applique les compteurs UNE seule fois par message_id, de façon atomique.
SCRIPT_APPLIQUER = """
if redis.call('SET', KEYS[1], '1', 'NX', 'EX', 604800) then
  for i = 1, #ARGV, 2 do
    redis.call('HINCRBY', KEYS[2], ARGV[i], ARGV[i + 1])
  end
  return 1
end
return 0
"""

INCREMENTS = {
    "reservation.creee": lambda p: {"reservations": 1},
    "reservation.confirmee": lambda p: {"places_vendues": 1},
    "reservation.annulee": lambda p: {"annulations": 1},
    "paiement.accepte": lambda p: {"paiements_acceptes": 1, "chiffre_affaires_centimes": p["montant_centimes"]},
    "paiement.refuse": lambda p: {"paiements_refuses": 1},
    "paiement.rembourse": lambda p: {"remboursements": 1, "chiffre_affaires_centimes": -p["montant_centimes"]},
}
CHAMPS = ["reservations", "places_vendues", "annulations", "paiements_acceptes", "paiements_refuses",
          "remboursements", "chiffre_affaires_centimes"]

etat: dict = {"rejouer": asyncio.Event(), "pret": False}


async def appliquer(r: redis.Redis, evenement: dict) -> bool:
    p = evenement["payload"]
    evenement_id = p.get("evenement_id")
    if not evenement_id:
        return False
    cle_stats = f"stats:{evenement_id}"
    if evenement["type"] == "evenement.cree":
        await r.hset(cle_stats, mapping={"nom": p.get("nom", ""), "capacite": p.get("nombre_places", 0)})
        await r.sadd("evenements", evenement_id)
        return True
    calcul = INCREMENTS.get(evenement["type"])
    if not calcul:
        return False
    args = [x for champ, valeur in calcul(p).items() for x in (champ, int(valeur))]
    await r.sadd("evenements", evenement_id)
    return bool(await etat["script"](keys=[f"vu:{evenement['message_id']}", cle_stats], args=args))


async def effacer_statistiques(r: redis.Redis) -> None:
    async for cle in r.scan_iter(match="stats:*", count=500):
        await r.delete(cle)
    async for cle in r.scan_iter(match="vu:*", count=1000):
        await r.delete(cle)
    await r.delete("evenements")


async def consommer() -> None:
    r: redis.Redis = etat["redis"]
    for n in range(60):
        consommateur = AIOKafkaConsumer(TOPIC, bootstrap_servers=KAFKA_BOOTSTRAP, group_id="analytics",
                                        enable_auto_commit=False, auto_offset_reset="earliest")
        try:
            await consommateur.start()
            break
        except (KafkaConnectionError, OSError) as exc:
            await consommateur.stop()
            log(logger, logging.WARNING, "Kafka indisponible, nouvelle tentative", tentative=n + 1, erreur=str(exc))
            await asyncio.sleep(attente_avec_gigue(n, base=0.5, maximum=5))
    else:
        raise RuntimeError("Impossible de se connecter à Kafka")
    etat["pret"] = True
    try:
        while True:
            if etat["rejouer"].is_set() and consommateur.assignment():
                await effacer_statistiques(r)
                await consommateur.seek_to_beginning()
                etat["rejouer"].clear()
                log(logger, logging.INFO, "relecture du journal Kafka depuis l'offset 0")
            lots = await consommateur.getmany(timeout_ms=500, max_records=500)
            for _partition, messages in lots.items():
                for brut in messages:
                    try:
                        evenement = json.loads(brut.value)
                        nouveau = await appliquer(r, evenement)
                        TRAITES.labels(evenement["type"], "applique" if nouveau else "ignore").inc()
                    except (ValueError, KeyError) as exc:
                        TRAITES.labels("illisible", "erreur").inc()
                        log(logger, logging.WARNING, "message Kafka illisible", offset=brut.offset, erreur=repr(exc))
            if lots:
                await consommateur.commit()  # offset enregistré APRÈS traitement
            lag = 0
            for tp in consommateur.assignment():
                fin = consommateur.highwater(tp)
                if fin is not None:
                    lag += max(0, fin - await consommateur.position(tp))
            LAG.set(lag)
    finally:
        await consommateur.stop()


async def statistiques() -> dict:
    r: redis.Redis = etat["redis"]
    resultat = []
    for evenement_id in await r.smembers("evenements"):
        brut = await r.hgetall(f"stats:{evenement_id}")
        ligne = {"evenement_id": evenement_id, "nom": brut.get("nom", "?"), "capacite": int(brut.get("capacite", 0))}
        ligne.update({champ: int(brut.get(champ, 0)) for champ in CHAMPS})
        ligne["chiffre_affaires_dh"] = ligne.pop("chiffre_affaires_centimes") / 100
        ligne["taux_remplissage"] = round(ligne["places_vendues"] / ligne["capacite"], 4) if ligne["capacite"] else 0
        resultat.append(ligne)
    resultat.sort(key=lambda e: e["nom"])
    totaux = {champ: sum(e[champ] for e in resultat) for champ in
              ["reservations", "places_vendues", "annulations", "paiements_acceptes", "paiements_refuses",
               "remboursements", "chiffre_affaires_dh"]}
    return {"evenements": resultat, "totaux": totaux, "lag_kafka": int(LAG._value.get())}


@asynccontextmanager
async def lifespan(_app):
    etat["redis"] = redis.from_url(REDIS_URL, decode_responses=True)
    etat["script"] = etat["redis"].register_script(SCRIPT_APPLIQUER)
    tache = asyncio.create_task(consommer())
    yield
    tache.cancel()
    await etat["redis"].aclose()


async def verifier_redis():
    await etat["redis"].ping()


async def verifier_kafka():
    if not etat["pret"]:
        raise RuntimeError("consommateur Kafka non démarré")


app = creer_app("analytics", lifespan=lifespan, verifications={"redis": verifier_redis, "kafka": verifier_kafka})


@app.get("/stats")
async def lire_statistiques():
    return await statistiques()


@app.get("/stats/flux")
async def flux_statistiques():
    """Server-Sent Events : une mise à jour par seconde pour le tableau de bord."""
    async def generer():
        while True:
            yield f"data: {json.dumps(await statistiques(), ensure_ascii=False)}\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(generer(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/admin/rejouer", status_code=202)
async def rejouer():
    etat["rejouer"].set()
    return {"detail": "Relecture du journal Kafka demandée : les statistiques vont être recalculées"}
