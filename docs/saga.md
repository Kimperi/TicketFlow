# La saga de réservation

Une réservation touche **trois services** qui ont chacun **leur base** : reservation, inventaire
et paiement. Une transaction distribuée classique (verrouiller les trois bases) serait lente et
fragile. On utilise donc une **saga** (cours III.3) : une suite de **transactions locales**,
reliées par des **événements**, avec des **compensations** en cas d'échec.

## Scénario nominal et compensations

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant G as Gateway
    participant R as reservation
    participant I as inventaire
    participant Q as RabbitMQ (exchange topic « evenements »)
    participant P as paiement
    participant N as notification

    C->>G: POST /api/reservations (JWT, Idempotency-Key)
    G->>R: POST /reservations (+ X-Utilisateur-*, X-Correlation-Id)
    R->>R: réserve la clé d'idempotence
    R->>I: gRPC BloquerPlace (deadline 1,5 s, retries + gigue)
    I-->>R: OK (prix, expire_a, jeton de clôture)
    Note over R: Transaction locale :<br/>réservation EN_ATTENTE_PAIEMENT<br/>+ outbox « reservation.creee »<br/>+ réponse mémorisée pour la clé
    R-->>C: 202 Accepted
    R->>Q: relais outbox : reservation.creee
    Q->>P: reservation.creee (ack manuel, work queue)
    P->>P: banque simulée (latence, refus possible)
    Note over P: Transaction locale :<br/>paiement + outbox « paiement.accepte »
    P->>Q: paiement.accepte
    Q->>R: paiement.accepte
    R->>I: gRPC VendrePlace
    Note over R: Transaction locale :<br/>CONFIRMEE + outbox « reservation.confirmee »
    R->>Q: reservation.confirmee
    Q->>N: reservation.confirmee
    N->>N: billet PDF + QR signé, stockage, email

    alt paiement refusé
        P->>Q: paiement.refuse
        Q->>R: paiement.refuse
        R->>I: gRPC LibererPlace (compensation)
        Note over R: ANNULEE + outbox « reservation.annulee »
    else paiement arrivé après l'expiration du blocage
        R->>I: gRPC VendrePlace → FAILED_PRECONDITION
        Note over R: ANNULEE + outbox « paiement.rembourser »
        R->>Q: paiement.rembourser
        Q->>P: paiement.rembourser (compensation)
        P->>Q: paiement.rembourse
    end
```

## Les événements

| Événement | Producteur | Consommateurs | Contenu principal |
|---|---|---|---|
| `evenement.cree` | catalogue | inventaire (crée les places), pont-kafka | evenement_id, nombre_places, prix |
| `reservation.creee` | reservation | paiement, pont-kafka | reservation_id, evenement_id, place, montant, email |
| `paiement.accepte` / `paiement.refuse` | paiement | reservation, pont-kafka | reservation_id, paiement_id, raison |
| `reservation.confirmee` | reservation | notification, pont-kafka | reservation_id, place, email, nom, montant |
| `reservation.annulee` | reservation | pont-kafka | reservation_id, raison |
| `paiement.rembourser` | reservation | paiement | reservation_id, raison |
| `paiement.rembourse` | paiement | pont-kafka | reservation_id, montant |

Chaque message a la même enveloppe : `message_id`, `type`, `correlation_id`, `occurred_at`,
`payload` (qui contient toujours `evenement_id`, la clé de partition Kafka).

## Garanties de livraison

| Mécanisme | Où | Rôle |
|---|---|---|
| **Outbox** | catalogue, reservation, paiement | La donnée et l'événement sont écrits dans la même transaction ; un relais publie ensuite, au moins une fois. Pas de « donnée sans événement ». |
| **Publisher confirms** | relais outbox | La ligne n'est marquée publiée qu'après l'accusé du broker. |
| **Files quorum durables + messages persistants** | RabbitMQ | Survivent au redémarrage du broker. |
| **Ack manuel** | tous les consommateurs | Un consommateur qui plante avant l'ack → le message est redistribué. |
| **Consommateur idempotent** | table `messages_traites` (même transaction que l'effet) | « Au moins une fois » + idempotence = effet « exactement une fois ». |
| **DLQ** (`x-delivery-limit = 5`) | chaque file a sa `<file>.dlq` | Un message empoisonné ne bloque pas la file : après 5 essais (avec attente et gigue), il est isolé. |
| **Idempotency-Key** | POST /reservations | Un client qui renvoie sa requête (timeout, double clic) n'obtient pas deux réservations. |
| **Index unique « une confirmation par place »** | base reservation | Dernier filet de sécurité contre la survente. |

## Pourquoi orchestrée et pas chorégraphiée ?

Le service **reservation** connaît l'état de la saga (`EN_ATTENTE_PAIEMENT`, `CONFIRMEE`,
`ANNULEE`) et décide des compensations : c'est une saga **orchestrée**. C'est plus simple à
comprendre et à déboguer qu'une chorégraphie pure (chaque service réagissant seul), au prix d'un
service central plus « intelligent ». Les autres services restent découplés : paiement ne
connaît ni l'inventaire ni la notification.

## Tests qui le prouvent (`make e2e`)

| Test | Vérifie |
|---|---|
| `test_paiement_accepte_place_vendue_et_billet` | chemin nominal complet jusqu'au PDF |
| `test_paiement_refuse_compensation_place_liberee` | compensation : la place redevient réservable |
| `test_place_deja_prise_409` | pas de double réservation |
| `test_idempotency_key_meme_reponse` | même clé → même réponse ; autre contenu → 422 |
| `test_message_duplique_un_seul_effet` | un message livré 3 fois → 1 seul email |
| `test_message_empoisonne_part_en_dlq` | message invalide → DLQ après 5 livraisons |
