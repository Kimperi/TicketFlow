# inventaire

**Source de vérité de l'état des places**. **Choix CP** (cours IV.1) : en cas de doute (etcd sans
quorum, PostgreSQL injoignable), l'inventaire **refuse** plutôt que de risquer une double vente.
Explication détaillée : [docs/inventaire.md](../../docs/inventaire.md).

## Interfaces

**gRPC** (port 50051, contrat `proto/inventaire.proto`) :

| Méthode | Effet |
|---|---|
| `BloquerPlace` | `LIBRE → BLOQUEE` pour une durée limitée ; renvoie prix, expiration et **jeton de clôture** |
| `VendrePlace` | `BLOQUEE → VENDUE` (paiement accepté) |
| `LibererPlace` | `BLOQUEE → LIBRE` (paiement refusé, compensation) |
| `EtatPlaces` | plan d'un événement (lecture) |

Toutes les opérations sont **idempotentes** pour une même `reservation_id` (rejouer un appel après un
délai dépassé ne change rien).

**HTTP** (port 8000) : `/health`, `/ready`, `/metrics`, `/etcd` (santé du cluster etcd).

**RabbitMQ** : consomme `evenement.cree` (file `inventaire.evenements`) pour créer les places.

## Deux lignes de défense contre la survente

1. **Verrou distribué etcd** (cours V.2) sur `places/<evenement>/<numero>`, avec bail (TTL) : un seul
   réplica traite une place à la fois. etcd réplique par **Raft** : sans quorum (2/3), pas de verrou,
   donc pas de vente.
2. **UPDATE conditionnel + jeton de clôture** : la révision etcd du verrou est écrite avec la place ;
   un détenteur de verrou expiré (pause GC, partition) dont le jeton est plus ancien est rejeté.

Une **pré-vérification sans verrou** écarte d'abord les places déjà prises (la plupart des demandes
pendant un rush) sans solliciter etcd. Une tâche de fond libère les blocages expirés.

Client etcd : API HTTP/JSON v3 (`app/verrou.py`). Délai de connexion court (0,3 s) pour basculer vite
sur un autre membre, puis second passage avec le délai normal si aucun membre n'a répondu.

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `postgresql://inventaire:inventaire@localhost:5432/inventaire` | table `places` |
| `ETCD_ENDPOINTS` | `http://localhost:2379` | membres etcd, séparés par des virgules |
| `RABBITMQ_URL` | `amqp://…@localhost:5672/` | broker |
| `PORT_GRPC`, `PORT_HTTP` | 50051, 8000 | ports |

## Tests

- `tests/test_verrou.py` (unitaires, etcd simulé) : acquisition, occupation, bascule de membre, délais ;
- `tests/integration/test_concurrence.py` (`make test-integration`, vrais PostgreSQL + etcd) :
  200 demandes concurrentes sur la même place → **une seule** réussit, jeton périmé rejeté ;
- `make chaos-etcd` : perte de 1 puis 2 membres sur 3.
