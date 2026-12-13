# auth

Comptes utilisateurs et émission de **JWT** (cours II.1). Le jeton est signé (HS256) : la gateway le
vérifie seule, sans appeler auth, ce qui garde tous les services **sans état** et retire auth du
chemin critique d'une réservation.

## API

| Méthode | Route | Réponse |
|---|---|---|
| POST | `/auth/inscription` `{email, nom, mot_de_passe}` | 201 + jeton ; 409 si l'email existe |
| POST | `/auth/connexion` `{email, mot_de_passe}` | 200 + jeton ; 401 sinon |

Le jeton contient `sub` (identifiant), `email`, `nom`, `role` (`client` ou `admin`) et expire au bout de
`JWT_DUREE_MIN` minutes. Les emails listés dans `ADMIN_EMAILS` reçoivent le rôle `admin`.

## Données

Base PostgreSQL `auth`, table `utilisateurs` (`schema.sql`). Mots de passe hachés avec **argon2id**
(paramètres OWASP), hachage exécuté hors de la boucle asyncio (`asyncio.to_thread`).

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `postgresql://auth:auth@localhost:5432/auth` | base du service |
| `JWT_SECRET` | *(à fournir)* | clé de signature, partagée avec la gateway |
| `JWT_DUREE_MIN` | 120 | durée de validité du jeton |
| `ADMIN_EMAILS` | `admin@ticketflow.ma` | comptes administrateurs |

## Tests

`tests/test_jeton.py` : contenu et expiration du JWT. Le parcours inscription → connexion est
couvert par `make e2e`.
