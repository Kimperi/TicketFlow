# Projet TicketFlow

Titre : **TicketFlow : conception et déploiement cloud d'une plateforme de billetterie distribuée, résiliente et scalable, basée sur les microservices.**

Contexte : mini-projet du module « Architectures et Services Distribués » (ENSA Fès). Le but est de démontrer les concepts du cours : microservices, REST, gRPC, RabbitMQ (AMQP), saga, outbox, idempotence, CAP, verrou distribué etcd + jeton de clôture, consensus Raft, Kafka, Kubernetes (sondes, HPA), résilience (timeouts, retries avec gigue, disjoncteur, repli, rate limiting), déploiement AWS.

## Règle métier centrale

Une place ne doit JAMAIS être vendue deux fois, même sous forte concurrence et en cas de panne.
Cycle d'une place : `LIBRE → BLOQUEE (durée limitée) → VENDUE`, ou `BLOQUEE → LIBRE` (paiement refusé ou expiration).

## Stack (versions exactes figées, jamais "latest")

- Python 3.12, FastAPI, Pydantic v2, asyncpg (SQL explicite, schéma `schema.sql` appliqué au démarrage)
- gRPC : grpcio + grpcio-tools ; contrat dans `proto/`, code généré dans `libs/commun/commun/rpc/` (`make proto`)
- RabbitMQ 4.0 (aio-pika), Kafka 3.9 mode KRaft image `apache/kafka` (aiokafka), Redis 7.4, PostgreSQL 16, etcd 3.5 (API HTTP/JSON v3 via httpx)
- Tests : pytest, pytest-asyncio ; charge : k6
- Docker Compose (local), k3d (Kubernetes local), AWS EKS, Terraform, Helm, GitHub Actions
- Observabilité : Prometheus + Grafana, logs JSON avec `correlation_id`

## Services

| Service | Rôle | Stockage | Interfaces |
|---|---|---|---|
| gateway | point d'entrée, JWT, rate limiting, disjoncteur | Redis | REST |
| auth | comptes, émission JWT | PostgreSQL | REST |
| catalogue | événements, salles, prix (choix AP) | PostgreSQL + cache Redis | REST, client gRPC, RabbitMQ |
| inventaire | état des places (choix CP) | PostgreSQL + etcd | gRPC serveur, RabbitMQ |
| reservation | saga, outbox, idempotence | PostgreSQL | REST, client gRPC, RabbitMQ |
| paiement | banque simulée | PostgreSQL | RabbitMQ |
| notification | billet PDF + QR code, email | volume local / S3 en prod | RabbitMQ, REST |
| pont-kafka | copie tous les événements RabbitMQ vers Kafka | – | RabbitMQ → Kafka |
| analytics | statistiques temps réel | Redis | Kafka, REST + SSE |

## Conventions

- Un dossier par service : `services/<nom>/` avec `app/`, `tests/`, `Dockerfile`, `requirements.txt` (versions figées), `README.md`
- Le code partagé (logs, métriques, messagerie, outbox, idempotence, stubs gRPC) est dans `libs/commun`
- Une base de données par service ; aucun service ne lit la base d'un autre
- Services sans état ; configuration par variables d'environnement ; aucun secret dans le code, le dépôt ou l'image
- Chaque service expose `/health` (liveness), `/ready` (readiness), `/metrics`
- Messages : exchange topic durable `evenements`, messages persistants, ack manuel, prefetch=1, DLQ par file ; chaque message contient `message_id`, `correlation_id`, `type`, `occurred_at`, `payload` (le payload contient toujours `evenement_id`)
- Tous les consommateurs sont idempotents (table `messages_traites`, ou Redis pour analytics)
- Dockerfile : image slim, utilisateur non root, `.dockerignore` ; contexte de build = racine du dépôt
- Vocabulaire métier en français (reservation, place, evenement) ; commentaires courts qui citent le concept du cours quand c'est pertinent, ex. « # Pattern outbox (cours III.3) »
- Fin de chaque étape : tests verts, `make up` fonctionne, README à jour, commit git avec un message clair

## Règles AWS

- Ne jamais lancer `terraform apply`/`destroy` sans demande explicite : `make aws-up`/`aws-down` demandent confirmation
- Aucune clé AWS dans le code ou la CI : OIDC pour GitHub Actions, EKS Pod Identity pour les pods
- Toute ressource porte le tag `Project=ticketflow` ; budget d'alerte 5 $ / 10 $

## Documentation

`docs/` : rapport.md (rapport du projet), demo.md (déroulé de soutenance), inventaire.md, saga.md, resilience.md,
kubernetes.md, observabilite.md, aws.md, cout-aws.md. Tableau de bord Grafana : `deploy/helm/ticketflow/files/dashboards/ticketflow.json`
(une seule source, montée aussi par Docker Compose).

## Commandes utiles

```bash
make up          # construit et démarre toute la pile (Docker Compose)
make seed        # crée l'admin et l'événement « Match MAS – WAC » (100 places)
make test        # tests unitaires
make test-integration  # tests contre la pile démarrée (PostgreSQL, etcd, RabbitMQ…)
make e2e         # scénarios bout en bout de la saga
make rush        # test de charge k6 + vérification « zéro survente »
make chaos       # 5 scénarios de pannes réelles (paiement, inventaire, latence, etcd, RabbitMQ)
make k8s-up      # cluster k3d + chart Helm (deploy/helm/ticketflow) + données de démo
make k8s-e2e     # scénarios bout en bout contre le cluster
make k8s-rush    # rush k6 contre le cluster + vérification zéro survente
make k8s-charge  # charge soutenue pour observer le HPA (kubectl -n ticketflow get hpa -w)
make k8s-down    # supprime le cluster k3d
make aws-plan    # aperçu Terraform (ne crée rien) ; make aws-up / make aws-down : PAYANT (docs/cout-aws.md)
```
