# notification

Génère le **billet PDF** avec un **QR code signé** et l'envoie par e-mail quand une réservation est
confirmée.

## Messages

Consomme `reservation.confirmee` (file `notification.reservations`). Consommateur **idempotent** :
le billet n'est enregistré qu'une fois même si le message est livré plusieurs fois. L'e-mail peut
exceptionnellement partir deux fois (livraison « au moins une fois ») ; le test
`test_message_duplique_un_seul_effet` vérifie le cas habituel.

## Billet

- PDF A5 (reportlab), nom de l'événement (lu chez catalogue), place, montant ;
- QR code contenant `reservation_id` + signature **HMAC-SHA256** (`BILLET_SECRET`) : un contrôleur
  vérifie l'authenticité sans base de données.

## API

`GET /billets/{reservation_id}` : téléchargement par le propriétaire uniquement (en-tête
`X-Utilisateur-Id` posé par la gateway). En stockage S3, redirection vers une **URL pré-signée** de
5 minutes.

## Stockage

| `STOCKAGE` | Où | Identifiants |
|---|---|---|
| `local` (Compose, k3d) | volume `DOSSIER_BILLETS` | — |
| `s3` (EKS) | bucket privé `S3_BUCKET`, préfixe `billets/` | **EKS Pod Identity** : aucune clé AWS |

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `postgresql://notification:notification@localhost:5432/notification` | billets émis, `messages_traites` |
| `RABBITMQ_URL`, `PREFETCH` | — , 5 | broker |
| `CATALOGUE_URL` | `http://catalogue:8000` | nom de l'événement |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_TLS`, `SMTP_UTILISATEUR`, `SMTP_MOT_DE_PASSE`, `EXPEDITEUR` | Mailpit local | envoi des e-mails |
| `BILLET_SECRET` | *(à fournir)* | clé HMAC du QR code |
| `STOCKAGE`, `DOSSIER_BILLETS`, `S3_BUCKET`, `AWS_REGION` | `local`, `/tmp/billets`, —, `eu-west-3` | stockage |

## Tests

`make e2e` : billet PDF disponible après paiement, e-mail reçu dans Mailpit (http://localhost:8025),
un seul e-mail pour un message dupliqué.
