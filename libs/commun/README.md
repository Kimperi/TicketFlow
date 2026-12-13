# libs/commun

Code partagé par tous les services Python (installé en mode éditable : `pip install -e libs/commun`).
Chaque mécanisme transversal n'est écrit **qu'une fois**, ce qui garantit le même comportement partout.

| Module | Contenu | Cours |
|---|---|---|
| `web.py` | création de l'application FastAPI : `correlation_id`, métriques HTTP (`http_requetes_total`, `http_duree_secondes`), `/health`, `/ready` gradué, `/metrics` | V.1 |
| `logs.py` | logs JSON structurés avec `correlation_id` (variable de contexte asyncio) | V.1 |
| `config.py` | lecture de l'environnement (`env`, `env_int`, `env_float`, `env_bool`) : aucun secret dans le code | 12-factor |
| `db.py` | pool asyncpg, schéma appliqué au démarrage, **consommation idempotente** (table `messages_traites` dans la même transaction que l'effet) | III.3 |
| `outbox.py` | table `outbox` + relais qui publie avec *publisher confirms* | III.3 |
| `messagerie.py` | enveloppe des messages, topologie RabbitMQ (exchange topic `evenements`, files quorum, DLQ), connexion en arrière-plan avec gigue | III.2 |
| `client_inventaire.py` | client gRPC de l'inventaire : deadline, nouvelles tentatives avec gigue, round robin | V.3 |
| `resilience.py` | `attente_avec_gigue` (*full jitter*) | V.3 |
| `grpc_util.py` | propagation du `correlation_id` dans les métadonnées gRPC | V.1 |
| `rpc/` | code généré depuis `proto/inventaire.proto` (`make proto`) | II.2 |

Tests : `tests/test_commun.py` (`make test`).
