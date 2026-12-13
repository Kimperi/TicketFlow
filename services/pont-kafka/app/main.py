"""Pont RabbitMQ → Kafka (cours VI.1).

RabbitMQ sert aux TÂCHES : un message est traité puis supprimé.
Kafka est un JOURNAL : les événements sont conservés (7 jours ici) et peuvent être relus.

Le pont lit TOUS les événements (liaison « # ») et les écrit dans le topic « ventes » avec la
clé = evenement_id : tous les messages d'un même événement vont dans la même partition, donc
leur ORDRE est conservé (l'ordre n'est garanti qu'à l'intérieur d'une partition).

Garantie : on n'acquitte le message RabbitMQ qu'après l'accusé de Kafka (acks=all) :
au moins une fois. Le producteur idempotent évite les doublons dus aux renvois internes.
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from aiokafka import AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import KafkaConnectionError, TopicAlreadyExistsError
from prometheus_client import Counter

from commun.config import env, env_int
from commun.logs import configurer_logs, log
from commun.messagerie import Bus, Message
from commun.resilience import attente_avec_gigue
from commun.web import creer_app

configurer_logs("pont-kafka")
logger = logging.getLogger("pont-kafka")

RABBITMQ_URL = env("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
KAFKA_BOOTSTRAP = env("KAFKA_BOOTSTRAP", "localhost:9094")
TOPIC = env("KAFKA_TOPIC", "ventes")
PARTITIONS = env_int("KAFKA_PARTITIONS", 3)
REPLICATION = env_int("KAFKA_REPLICATION", 1)

RELAYES = Counter("pont_messages_relayes_total", "Messages copiés de RabbitMQ vers Kafka", ["type"])
etat: dict = {}


async def creer_topic() -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=KAFKA_BOOTSTRAP)
    await admin.start()
    try:
        await admin.create_topics([NewTopic(TOPIC, num_partitions=PARTITIONS, replication_factor=REPLICATION)])
        log(logger, logging.INFO, "topic créé", topic=TOPIC, partitions=PARTITIONS)
    except TopicAlreadyExistsError:
        pass
    finally:
        await admin.close()


async def demarrer_producteur() -> AIOKafkaProducer:
    for n in range(60):
        producteur = AIOKafkaProducer(bootstrap_servers=KAFKA_BOOTSTRAP, acks="all", enable_idempotence=True,
                                      linger_ms=5)
        try:
            await producteur.start()
            await creer_topic()
            return producteur
        except (KafkaConnectionError, OSError) as exc:
            await producteur.stop()
            log(logger, logging.WARNING, "Kafka indisponible, nouvelle tentative", tentative=n + 1, erreur=str(exc))
            await asyncio.sleep(attente_avec_gigue(n, base=0.5, maximum=5))
    raise RuntimeError("Impossible de se connecter à Kafka")


async def relayer(message: Message) -> None:
    cle = str(message.payload.get("evenement_id", "sans-evenement")).encode()
    await etat["producteur"].send_and_wait(
        TOPIC, value=message.vers_json(), key=cle,
        headers=[("type", message.type.encode()), ("correlation_id", message.correlation_id.encode())])
    RELAYES.labels(message.type).inc()


@asynccontextmanager
async def lifespan(_app):
    etat["producteur"] = await demarrer_producteur()
    etat["bus"] = Bus(RABBITMQ_URL, "pont-kafka")
    # prefetch=1 : on garde l'ordre d'arrivée des messages.
    etat["bus"].lancer([("pont-kafka", relayer, 1)])
    yield
    await etat["bus"].arreter()
    await etat["producteur"].stop()


async def verifier_kafka():
    await etat["producteur"].client.fetch_all_metadata()


app = creer_app("pont-kafka", lifespan=lifespan,
                verifications={"rabbitmq": lambda: etat["bus"].verifier(), "kafka": verifier_kafka})
