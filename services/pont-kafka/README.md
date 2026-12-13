# pont-kafka

Copie **tous** les événements métier de RabbitMQ vers Kafka (cours VI.1).

- **RabbitMQ** sert aux **tâches** : un message est traité puis supprimé.
- **Kafka** est un **journal** : les événements sont conservés (7 jours) et peuvent être relus par
  n'importe quel consommateur, y compris un service qui n'existait pas encore.

## Fonctionnement

- file `pont-kafka` liée à l'exchange `evenements` avec la clé `#` (tout) ;
- écriture dans le topic `ventes` avec la **clé `evenement_id`** : tous les messages d'un événement
  vont dans la même partition, donc leur **ordre** est conservé ;
- le message RabbitMQ n'est acquitté qu'**après** l'accusé de Kafka (`acks=all`) : au moins une fois ;
  le producteur **idempotent** évite les doublons dus aux renvois internes ;
- prefetch 1 : un seul message en vol, l'ordre de la file est respecté.

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `RABBITMQ_URL` | `amqp://…@localhost:5672/` | broker source |
| `KAFKA_BOOTSTRAP` | `localhost:9094` | Kafka (mode KRaft, sans ZooKeeper) |
| `KAFKA_TOPIC` | `ventes` | topic cible (créé au démarrage s'il manque) |
| `KAFKA_PARTITIONS`, `KAFKA_REPLICATION` | 3, 1 | création du topic |

## Tests

Couvert par la démonstration analytics (`make e2e` puis tableau de bord admin) et par
`make chaos-rabbitmq` (aucun événement perdu après l'arrêt du broker).
