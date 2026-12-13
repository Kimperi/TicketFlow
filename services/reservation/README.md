# reservation

Point de départ et **orchestrateur de la saga** de réservation (cours III.3). Détail des étapes,
événements et compensations : [docs/saga.md](../../docs/saga.md).

## API

| Méthode | Route | Réponse |
|---|---|---|
| POST | `/reservations` `{evenement_id, numero_place}` + en-tête `Idempotency-Key` | **202** (saga lancée) ; 409 place prise ; 422 clé réutilisée pour une autre requête ; 503 inventaire indisponible |
| GET | `/reservations/{id}` | état : `EN_ATTENTE_PAIEMENT`, `CONFIRMEE`, `ANNULEE` |
| GET | `/mes-reservations` | réservations de l'utilisateur connecté |

## Déroulement d'un POST

1. **Idempotence** : la clé `Idempotency-Key` est réservée ; une requête rejouée reçoit la même réponse.
2. `BloquerPlace` en **gRPC** : deadline 1,5 s, nouvelles tentatives avec **gigue** sur un autre
   réplica si `UNAVAILABLE`. Un délai dépassé n'est pas un échec certain : la place est libérée
   **plus tard** (compensation différée) pour ne pas la laisser bloquée.
3. Transaction locale : réservation + événement `reservation.creee` dans l'**outbox** + réponse
   mémorisée pour la clé.
4. 202 : la suite est asynchrone (paiement → confirmation ou annulation).

## Messages

- consomme `paiement.accepte` / `paiement.refuse` (file `reservation.paiements`, idempotent via
  `messages_traites`) → `VendrePlace` ou `LibererPlace`, puis `reservation.confirmee` / `reservation.annulee` ;
- publie `paiement.rembourser` (compensation) si un paiement accepté arrive pour une réservation déjà
  annulée ou dont le blocage a expiré : on ne peut pas « dé-payer », on rembourse.

Une tâche de fond (toutes les 5 s) annule les réservations restées en attente au-delà de leur blocage.

## Données

Base PostgreSQL `reservation` : `reservations` (index unique « une confirmation par place », dernier
filet contre la survente), `cles_idempotence`, `outbox`, `messages_traites`.

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `postgresql://reservation:reservation@localhost:5432/reservation` | base du service |
| `INVENTAIRE_GRPC` | `localhost:50051` | inventaire |
| `INVENTAIRE_DEADLINE_S` | 1.5 | deadline gRPC de `BloquerPlace` |
| `DUREE_BLOCAGE_S` | 600 | durée du blocage d'une place |
| `RABBITMQ_URL`, `PREFETCH` | — , 10 | broker, messages en vol par consommateur |

## Tests

`make e2e` (6 scénarios de saga), `make rush` (vérification zéro survente), `make chaos-paiement`,
`make chaos-latence`, `make chaos-rabbitmq`.
