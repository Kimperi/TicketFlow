# catalogue

Événements, lieux et prix. **Choix AP** (cours IV.1) : afficher un prix vieux de 30 secondes n'est pas
grave, on privilégie donc la disponibilité et la latence.

## API

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/evenements` | liste (cache Redis, TTL `CACHE_TTL_S`) |
| GET | `/evenements/{id}` | détail |
| GET | `/evenements/{id}/places` | plan des places, demandé à l'inventaire en **gRPC** (`EtatPlaces`) |
| POST | `/evenements` | création (rôle `admin`) : publie `evenement.cree` via l'**outbox** |

**Repli** (cours V.3) : si l'inventaire ne répond pas, `/places` renvoie la dernière version en cache
avec `disponibilite_approximative: true` au lieu d'une erreur. La disponibilité exacte reste vérifiée
par l'inventaire au moment de réserver.

## Messages

Publie `evenement.cree` (consommé par inventaire, qui crée les places, et par pont-kafka).

## Données

Base PostgreSQL `catalogue` : tables `evenements` et `outbox` (lib commune). Cache Redis (base 0).

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `postgresql://catalogue:catalogue@localhost:5432/catalogue` | base du service |
| `REDIS_URL` | `redis://localhost:6379/0` | cache |
| `CACHE_TTL_S` | 30 | fraîcheur maximale acceptée |
| `INVENTAIRE_GRPC` | `localhost:50051` | inventaire (DNS « headless » en Kubernetes : round robin entre réplicas) |
| `RABBITMQ_URL` | `amqp://…@localhost:5672/` | broker |

## Tests

Couvert par `make e2e` (création d'événement, plan des places) et `make chaos-inventaire` (repli).
