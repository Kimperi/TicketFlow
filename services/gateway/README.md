# gateway

Point d'entrée unique de la plateforme (cours II.1, *API Gateway*). Les clients ne parlent qu'à
la gateway ; les services internes ne sont pas exposés.

## Responsabilités

| Fonction | Détail | Cours |
|---|---|---|
| Routage | `/api/<préfixe>` → service interne (tableau ci-dessous), préfixe `/api` retiré | II.1 |
| Authentification | vérifie le JWT **localement** (clé partagée, HS256) sans appeler auth ; pose `X-Utilisateur-Id/Email/Nom/Role` et **supprime** ceux envoyés par le client (usurpation) | II.1 |
| Limitation de débit | seau à jetons dans Redis (script Lua atomique), partagé entre réplicas ; clé `u:<id>` si connecté, IP sinon ; HTTP **429** + `Retry-After` | V.3 |
| Disjoncteur | un par service en aval : 5 échecs → ouvert 15 s (503 immédiat), puis semi-ouvert | V.3 |
| Délais | 5 s par requête, 1 s pour se connecter ; flux SSE relayés au fil de l'eau | V.3 |
| Traçabilité | `X-Correlation-Id` créé ou propagé, présent dans tous les logs JSON | V.1 |

Si Redis tombe, la limitation de débit est **désactivée** plutôt que de tout bloquer : choix assumé
de disponibilité.

## Routes

| Préfixe | Service | Accès |
|---|---|---|
| `/api/auth/` | auth | public |
| `/api/evenements` | catalogue | GET public, autres méthodes : connecté (admin vérifié par catalogue) |
| `/api/reservations`, `/api/mes-reservations` | reservation | connecté |
| `/api/billets/` | notification | connecté |
| `/api/stats/flux` (SSE), `/api/stats`, `/api/admin/` | analytics | admin |

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `AUTH_URL`, `CATALOGUE_URL`, `RESERVATION_URL`, `NOTIFICATION_URL`, `ANALYTICS_URL` | `http://localhost:800x` | services en aval |
| `JWT_SECRET` | *(à fournir)* | clé de vérification des JWT (Secret Kubernetes) |
| `REDIS_URL` | `redis://localhost:6379/1` | seaux de la limitation de débit |
| `RL_CAPACITE`, `RL_DEBIT` | 20, 10/s | taille et remplissage du seau |
| `DISJONCTEUR_SEUIL`, `DISJONCTEUR_DELAI_S` | 5, 30 (15 dans Compose et le chart Helm) | ouverture du disjoncteur |
| `TIMEOUT_S`, `POOL_PAR_SERVICE` | 5.0, 100 | délai et connexions par service |

## Métriques propres

`gateway_rejets_total{raison}` (non_authentifie, interdit, limite_debit, disjoncteur_ouvert),
`disjoncteur_etat{cible}` (0 fermé, 1 semi-ouvert, 2 ouvert), plus les métriques HTTP communes.

## Tests

`tests/test_disjoncteur.py` (transitions fermé → ouvert → semi-ouvert → fermé) et
`tests/test_routes.py` (accès public/connecté/admin, en-têtes usurpés supprimés, 429).
Scénarios réels : `make chaos-inventaire` (disjoncteur), `make rush` (429 sous charge).
