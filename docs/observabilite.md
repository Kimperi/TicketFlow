# Observabilité : métriques, logs, tableau de bord

Un système distribué ne se débogue pas avec un débogueur : on le **regarde** fonctionner (cours V.1).
TicketFlow utilise deux des trois piliers de l'observabilité, et une version légère du troisième :

| Pilier | Outil | Où |
|---|---|---|
| **Métriques** | Prometheus (relevé toutes les 5 s) + Grafana | `/metrics` de chaque service, etcd |
| **Logs** | une ligne JSON par événement, sur la sortie standard | `libs/commun/commun/logs.py` |
| **Traces** (version légère) | un `correlation_id` suit la requête à travers HTTP, gRPC et RabbitMQ | en-tête `X-Correlation-Id`, métadonnées gRPC, enveloppe des messages |

Pas de traçage distribué complet (OpenTelemetry, Jaeger) : le `correlation_id` suffit à reconstituer le
parcours d'une réservation dans les logs, sans composant supplémentaire. C'est l'extension naturelle
du projet (voir [rapport.md](rapport.md), « Limites »).

## Ouvrir le tableau de bord

| Environnement | Adresse |
|---|---|
| Docker Compose | <http://localhost:3001> (Prometheus : <http://localhost:9090>) |
| k3d / EKS | `kubectl -n ticketflow port-forward svc/grafana 3001:3000` puis <http://localhost:3001> |

Le tableau de bord **TicketFlow** est la page d'accueil de Grafana. Il est provisionné « as code » :
un seul fichier, `deploy/helm/ticketflow/files/dashboards/ticketflow.json`, est monté par Docker
Compose et embarqué par le chart Helm (ConfigMap). Une modification faite dans l'interface n'est pas
conservée : il faut l'exporter dans ce fichier.

## Ce que montre chaque rangée

| Rangée | Panneaux | Question à laquelle elle répond |
|---|---|---|
| **Vue d'ensemble** | requêtes/s et latence p95 de la gateway, % d'erreurs 5xx, billets émis, doublons évités, pods actifs | « Tout va bien ? » en un coup d'œil |
| **Trafic HTTP** | requêtes/s et p95 par service ; réponses de la gateway par code ; rejets de la gateway (JWT, rôle, 429, disjoncteur) | Qui est lent ? Qui refuse quoi ? |
| **Résilience et mise à l'échelle** | état des disjoncteurs (frise fermé / semi-ouvert / ouvert) ; réplicas par service ; appels gRPC par code ; p95 du serveur gRPC | Le disjoncteur s'ouvre-t-il ? Le HPA ajoute-t-il des pods ? |
| **Inventaire (CP)** | verrous etcd acquis / occupés ; blocages refusés par raison (`deja_prise`, `verrou_occupe`, `jeton_perime`) ; p95 etcd ; **leader Raft** (frise) ; membres etcd joignables ; élections | La règle « jamais deux fois » tient-elle ? Qui est leader ? |
| **Saga et messagerie** | messages publiés par type ; consommés par file et résultat (`ok`, `echec`, `dlq`) ; paiements ; outbox ; billets | La saga avance-t-elle ? Des messages partent-ils en DLQ ? |
| **Kafka et analytics** | événements copiés vers Kafka ; **lag** du consommateur ; doublons écartés | Le journal suit-il ? |

Captures prises sur le cluster k3d après un rush de 1 000 clients pour 100 places, puis la suppression
du pod etcd leader :

![Vue d'ensemble et trafic HTTP](images/grafana-vue-ensemble.png)

![Élection Raft et saga](images/grafana-raft-saga.png)

Sur la seconde, la frise « Leader Raft » montre l'élection : `etcd-0`, leader, est supprimé ; il revient
comme suiveur et `etcd-1` devient leader, sans perte de quorum (deux membres sur trois restent joignables ;
« Élections Raft » en compte une). En dessous, la saga du rush : `reservation.creee` → `paiement.accepte`/`refuse` →
`reservation.confirmee`/`annulee`, recopiés dans Kafka.

Les métriques viennent du code commun (`http_*` dans `web.py`, `messages_*` dans `messagerie.py`,
`outbox_relayes_total`, `grpc_client_appels_total`) et de métriques métier propres à chaque service
(liste dans le README de chaque service). Prometheus ajoute le label `service` : par nom DNS dans
Docker Compose (`deploy/observabilite/prometheus.yml`), par le label `app.kubernetes.io/name` du pod
dans Kubernetes (découverte `kubernetes_sd`, Role limité au namespace). Les mêmes requêtes PromQL
fonctionnent donc dans les deux environnements.

### Ce que l'on voit pendant les démonstrations

| Action | Effet sur le tableau de bord |
|---|---|
| `make rush` / `make k8s-rush` | pic de requêtes, 409 et « doublons évités » qui montent, verrous `occupe`, puis saga : `reservation.creee` → `paiement.*` → `reservation.confirmee`, billets émis = places vendues |
| `make k8s-charge` | requêtes/s stables, la courbe « réplicas » de gateway passe de 2 à 6 |
| `make chaos-inventaire` | frise du disjoncteur `reservation` : fermé → **ouvert** (rouge) → semi-ouvert → fermé ; rejets `disjoncteur_ouvert` |
| `kubectl -n ticketflow delete pod etcd-0` (s'il est leader) | frise Raft : un autre membre devient leader ; « membres etcd » passe à 2 (orange) puis revient à 3 ; « élections » +1 |
| `make chaos-paiement` | consommés `paiement.reservations` à zéro pendant la panne, puis rattrapage |

## Logs JSON et `correlation_id`

Chaque ligne de log est un objet JSON : `ts`, `niveau`, `service`, `logger`, `message`,
`correlation_id`, et des champs propres à l'événement (`reservation_id`, `place`…). La gateway crée
l'identifiant (ou reprend celui du client) et le renvoie dans l'en-tête de réponse
`X-Correlation-Id` ; il est ensuite propagé dans les appels HTTP, les métadonnées gRPC et chaque
message RabbitMQ.

Suivre une réservation de bout en bout :

```bash
CID=$(curl -s -D - -o /dev/null -X POST http://localhost:8080/api/reservations \
  -H "Authorization: Bearer $JETON" -H "Idempotency-Key: $(uuidgen)" \
  -H "Content-Type: application/json" -d '{"evenement_id": "…", "numero_place": 12}' \
  | awk 'tolower($1) == "x-correlation-id:" {print $2}' | tr -d '\r')
docker compose -f deploy/compose/docker-compose.yml logs --no-log-prefix | grep "$CID"
```

On voit défiler, dans l'ordre : gateway → reservation → inventaire (gRPC) → paiement (message) →
reservation (confirmation) → notification (billet envoyé), chacun avec le même identifiant.

## Sondes de santé

Chaque service expose `/health` (le processus répond : *liveness*) et `/ready` (ses dépendances
critiques répondent : *readiness*). La readiness est **graduée** : une dépendance non critique
(RabbitMQ pour reservation, qui continue d'accepter des commandes grâce à l'outbox) est affichée
mais ne retire pas le pod du Service, ce qui aggraverait la panne au lieu de l'absorber. Détail :
[kubernetes.md](kubernetes.md#sondes--startup-liveness-readiness).
