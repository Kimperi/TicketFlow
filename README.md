# TicketFlow

**Conception et déploiement cloud d'une plateforme de billetterie distribuée, résiliente et scalable,
basée sur les microservices.**

Mini-projet du module *Architectures et Services Distribués* (ENSA Fès).

Au moment de l'ouverture des ventes d'un grand match, des milliers de supporters cliquent sur la même
centaine de places. TicketFlow encaisse ce pic avec neuf microservices et garantit une règle :

> **Une place n'est jamais vendue deux fois**, même sous forte concurrence et en cas de panne.

| Essai | Résultat |
|---|---|
| Rush : 2 000 clients pour 100 places en 60 s (Docker Compose puis Kubernetes) | **100 places vendues, 0 doublon**, POST p95 1,04 s puis 0,33 s |
| Charge soutenue ≈ 200 req/s pendant 3 min, avec redémarrage de 6 pods en pleine charge | **42 217 requêtes, 0 échec**, p95 13 ms, gateway 2 → 6 réplicas (HPA) |
| 5 scénarios de chaos (paiement tué, inventaire arrêté, latence réseau, 2 membres etcd perdus, RabbitMQ arrêté) | règle métier tenue dans les 5 cas |
| Perte d'un membre etcd pendant des réservations (Kubernetes) | 12/12 scénarios réussis, 0 erreur |

## Aperçu

| Plan des places pendant une vente | Tableau de bord administrateur (temps réel) |
|---|---|
| ![Plan des places : vendues, bloquées, libres](docs/images/app/03-plan-des-places.png) | ![Statistiques en direct depuis Kafka](docs/images/app/09-admin-tableau-de-bord.png) |
| **Billet PDF avec QR code signé** | **Grafana pendant un rush de 2 000 clients** |
| ![Billet PDF](docs/images/app/07-billet-pdf.png) | ![Grafana](docs/images/app/12-grafana-trafic.png) |

Toutes les captures du parcours (inscription, réservation, e-mail, RabbitMQ, Prometheus) sont dans
[`docs/images/app/`](docs/images/app/).

## Architecture

```mermaid
flowchart LR
    client([Navigateur / k6]) -->|HTTP| front[frontend<br/>React]
    client -->|REST + JWT| gw[gateway<br/>JWT · 429 · disjoncteur]
    front --> gw
    gw --> auth[auth]
    gw --> cat[catalogue<br/>AP + cache]
    gw --> res[reservation<br/>saga · outbox]
    gw --> notif[notification<br/>PDF · QR]
    gw --> ana[analytics<br/>SSE]
    cat -->|gRPC| inv[inventaire<br/>CP]
    res -->|gRPC| inv
    inv --- etcd[(etcd ×3<br/>Raft)]
    res <-->|AMQP| mq{{RabbitMQ<br/>exchange topic}}
    cat --> mq
    mq <--> pay[paiement<br/>banque simulée]
    mq --> inv
    mq --> notif
    mq --> pont[pont-kafka]
    pont --> kafka[(Kafka<br/>journal)]
    kafka --> ana
    gw --- redis[(Redis)]
    cat --- redis
    ana --- redis
```

Chaque service a sa propre base PostgreSQL (6 bases, aucun service ne lit celle d'un autre).
Prometheus relève les métriques de tous les services, Grafana les affiche
([docs/observabilite.md](docs/observabilite.md)).

### Le parcours d'une réservation

1. La **gateway** vérifie le JWT, applique la limitation de débit et transmet à **reservation**.
2. **reservation** demande à **inventaire** de bloquer la place (gRPC, deadline, retries avec gigue).
3. **inventaire** prend un **verrou etcd** sur la place, puis l'écrit en base avec un **jeton de
   clôture** : deux lignes de défense contre la survente ([docs/inventaire.md](docs/inventaire.md)).
4. **reservation** enregistre la réservation et l'événement `reservation.creee` dans la même
   transaction (**outbox**) et répond **202** : la suite est asynchrone.
5. **paiement** accepte ou refuse ; **reservation** vend la place ou la libère (**compensation**) ;
   **notification** envoie le billet PDF. Détail : [docs/saga.md](docs/saga.md).
6. **pont-kafka** recopie chaque événement dans Kafka ; **analytics** en tire des statistiques en direct.

## Services

| Service | Rôle | Stockage | Interfaces |
|---|---|---|---|
| [gateway](services/gateway/README.md) | point d'entrée, JWT, limitation de débit, disjoncteur | Redis | REST |
| [auth](services/auth/README.md) | comptes, émission des JWT | PostgreSQL | REST |
| [catalogue](services/catalogue/README.md) | événements, prix (choix **AP**) | PostgreSQL + cache Redis | REST, client gRPC, RabbitMQ |
| [inventaire](services/inventaire/README.md) | état des places (choix **CP**) | PostgreSQL + etcd | gRPC, RabbitMQ |
| [reservation](services/reservation/README.md) | saga, outbox, idempotence | PostgreSQL | REST, client gRPC, RabbitMQ |
| [paiement](services/paiement/README.md) | banque simulée | PostgreSQL | RabbitMQ |
| [notification](services/notification/README.md) | billet PDF + QR code signé, e-mail | volume local / S3 | RabbitMQ, REST |
| [pont-kafka](services/pont-kafka/README.md) | copie des événements RabbitMQ vers Kafka | — | RabbitMQ → Kafka |
| [analytics](services/analytics/README.md) | statistiques temps réel | Redis | Kafka, REST + SSE |

Code partagé : [libs/commun](libs/commun/README.md). Interface web : [frontend](frontend/README.md).

## Les concepts du cours, et où les trouver

| Concept | Mise en œuvre | Code |
|---|---|---|
| Microservices, une base par service, services sans état | 9 services, 6 bases, configuration par l'environnement | `services/`, `deploy/compose/postgres-init.sql` |
| API Gateway, jeton signé | JWT vérifié localement, en-têtes d'identité réécrits | `services/gateway/app/main.py` |
| REST et gRPC | REST à l'extérieur, gRPC (contrat protobuf, deadlines) entre services | `proto/inventaire.proto`, `libs/commun/commun/client_inventaire.py` |
| Messagerie AMQP | exchange topic, files quorum, ack manuel, DLQ | `libs/commun/commun/messagerie.py` |
| Saga et compensations | saga orchestrée par reservation | `services/reservation/app/saga.py` |
| Outbox | événement écrit dans la transaction métier, relais avec confirmations | `libs/commun/commun/outbox.py` |
| Idempotence | `Idempotency-Key` ; table `messages_traites` ; `message_id` dans Redis | `services/reservation/app/main.py`, `libs/commun/commun/db.py` |
| Théorème CAP | catalogue AP (cache, repli) ; inventaire CP (refuse sans quorum) | `services/catalogue/`, `services/inventaire/` |
| Verrou distribué, jeton de clôture | etcd (bail, transaction) + UPDATE conditionnel | `services/inventaire/app/verrou.py`, `depot.py` |
| Consensus Raft | etcd à 3 membres (quorum 2) | `deploy/compose/docker-compose.yml`, chart Helm |
| Timeouts, retries avec gigue, disjoncteur, repli, limitation de débit | sur chaque appel distant | `libs/commun/commun/resilience.py`, `services/gateway/app/` |
| Journal d'événements | Kafka (KRaft), partition par événement, groupe de consommateurs, relecture | `services/pont-kafka/`, `services/analytics/` |
| Observabilité | métriques Prometheus, logs JSON, `correlation_id`, Grafana | `libs/commun/commun/web.py`, `logs.py` |
| Orchestration | Kubernetes : sondes, HPA, PodDisruptionBudget, mises à jour progressives | `deploy/helm/ticketflow/` |
| Cloud | EKS, RDS, S3, ECR, Terraform, GitHub Actions avec OIDC | `deploy/terraform/`, `.github/workflows/` |

## Démarrer

### Prérequis

| | Windows 10/11 | macOS | Linux |
|---|---|---|---|
| Docker | Docker Desktop, moteur **WSL 2**, intégration WSL activée pour Ubuntu | Docker Desktop | Docker Engine + plugin Compose v2 |
| Terminal | **Ubuntu sous WSL 2** : les commandes `make` et les scripts sont en bash | Terminal | Terminal |
| Outils | dans Ubuntu : `sudo apt install make git python3-venv` | `xcode-select --install` (make, git) + Python 3.12 ou 3.13 | `make`, `git`, Python 3.12 ou 3.13 avec `venv` |

- **Ressources de Docker** : au moins 4 CPU et 4 Go de mémoire, 6 Go pour Kubernetes (Docker Desktop : *Settings →
  Resources*), et 20 Go d'espace disque libre (images et volumes).
- **Windows** : cloner le dépôt *dans* Ubuntu (`~/ticketflow`), pas sous `/mnt/c/…` (lent, et droits
  des fichiers incorrects).
- **Ports** à laisser libres : 2379, 3000, 3001, 5432, 5672, 6379, 8025, 8080, 8474, 9090, 9094, 15672.
  Un PostgreSQL déjà installé sur la machine occupe souvent le 5432 : l'arrêter le temps de la démo.
- **Configuration** : rien à ajouter en local, chaque paramètre a une valeur par défaut. Pour en changer
  (secret JWT, mots de passe, taux de refus des paiements…), copier `.env.example` en
  `deploy/compose/.env`.
- k6 (tests de charge) tourne dans un conteneur : rien à installer.
- Kubernetes local : en plus, [k3d](https://k3d.io) 5.x, `kubectl` et Helm ≥ 3.16. AWS : voir
  [docs/aws.md](docs/aws.md).

### Lancer

```bash
make up      # construit et démarre la pile complète (≈ 25 conteneurs)
make seed    # compte admin + événement « Match MAS – WAC » (100 places)
```

| Adresse | Quoi |
|---|---|
| <http://localhost:3000> | application (admin : `admin@ticketflow.ma` / `admin123`, compte de démonstration local) |
| <http://localhost:8080/api/evenements> | API via la gateway |
| <http://localhost:3001> | Grafana, tableau de bord TicketFlow |
| <http://localhost:9090> | Prometheus |
| <http://localhost:15672> | console RabbitMQ (`ticketflow` / `ticketflow`) |
| <http://localhost:8025> | Mailpit : les e-mails et billets envoyés |

Tests :

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
make lint test          # ruff + tests unitaires
make test-integration   # concurrence réelle sur PostgreSQL + etcd
make e2e                # 6 scénarios de saga bout en bout
make rush               # rush k6 + vérification « zéro survente »
make chaos              # 5 pannes réelles
```

Kubernetes local (k3d) : `make k8s-up`, puis `make k8s-e2e`, `make k8s-rush`, `make k8s-charge` —
voir [docs/kubernetes.md](docs/kubernetes.md). `make help` liste toutes les commandes.

## Déploiement AWS

Infrastructure en Terraform (`deploy/terraform/`), même chart Helm sur EKS, RDS pour PostgreSQL, S3
pour les billets, CI/CD GitHub Actions **sans clé AWS** (OIDC) : [docs/aws.md](docs/aws.md).

`make aws-up` crée des ressources **payantes** (≈ 0,32 $/h) ; toujours finir par `make aws-down`.
Estimation détaillée et garde-fous : [docs/cout-aws.md](docs/cout-aws.md).

## Documentation

| Document | Contenu |
|---|---|
| [docs/rapport.md](docs/rapport.md) | rapport du projet : besoins, architecture, choix, résultats, limites |
| [docs/demo.md](docs/demo.md) | déroulé de la démonstration (soutenance) |
| [docs/inventaire.md](docs/inventaire.md) | verrou etcd, jeton de clôture, UPDATE conditionnel |
| [docs/saga.md](docs/saga.md) | saga, événements, garanties de livraison |
| [docs/resilience.md](docs/resilience.md) | patterns de résilience, test de charge, chaos |
| [docs/kubernetes.md](docs/kubernetes.md) | chart Helm, sondes, HPA, essais sur k3d |
| [docs/observabilite.md](docs/observabilite.md) | métriques, logs, tableau de bord Grafana |
| [docs/aws.md](docs/aws.md), [docs/cout-aws.md](docs/cout-aws.md) | déploiement EKS et coût |

## Structure du dépôt

```
services/<nom>/     app/, tests/, Dockerfile, requirements.txt, README.md
libs/commun/        code partagé (web, logs, messagerie, outbox, gRPC)
proto/              contrat gRPC de l'inventaire
frontend/           React + nginx
deploy/compose/     Docker Compose (local)
deploy/helm/        chart Helm (k3d et EKS) et tableau de bord Grafana
deploy/terraform/   infrastructure AWS
deploy/aws/         compléments Kubernetes propres à EKS (StorageClass, Traefik)
tests/e2e, tests/load, scripts/chaos   tests bout en bout, charge, pannes
docs/               documentation et rapport
```
