# analytics

Statistiques de ventes **en temps réel**, calculées depuis le journal Kafka (cours VI.1).

## API

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/stats` | par événement et au total : réservations, places vendues, annulations, paiements acceptés/refusés, remboursements, chiffre d'affaires, taux de remplissage |
| GET | `/stats/flux` | même chose en **Server-Sent Events** (tableau de bord admin en direct) |
| POST | `/admin/rejouer` | efface les statistiques et **relit tout le journal** depuis l'offset 0 |

Accès réservé au rôle `admin` (vérifié par la gateway).

## Fonctionnement

- groupe de consommateurs `analytics` : chaque partition est lue par un seul membre ; ajouter des
  réplicas répartit les partitions ;
- « au moins une fois » : traitement **puis** enregistrement de l'offset ; un doublon est écarté par
  son `message_id` (script Lua atomique dans Redis) ;
- **cohérence éventuelle** : le tableau de bord peut avoir quelques secondes de retard
  (`analytics_kafka_lag`) ;
- `/admin/rejouer` montre ce que RabbitMQ ne permet pas : recalculer un état à partir de l'historique.

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `KAFKA_BOOTSTRAP` | `localhost:9094` | Kafka |
| `KAFKA_TOPIC` | `ventes` | topic lu |
| `REDIS_URL` | `redis://localhost:6379/2` | statistiques et `message_id` déjà vus |

## Tests

Démonstration : `make e2e` puis http://localhost:3000 (compte admin), carte « Relire le journal Kafka ».
