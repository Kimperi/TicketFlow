# paiement

**Banque simulée**. Participant de la saga (cours III.3) : reçoit `reservation.creee`, répond
`paiement.accepte` ou `paiement.refuse`, et rembourse sur demande (compensation).

## Messages

| Consomme (file `paiement.reservations`) | Publie |
|---|---|
| `reservation.creee` | `paiement.accepte` ou `paiement.refuse` |
| `paiement.rembourser` | `paiement.rembourse` |

La file est une **work queue** : les réplicas se partagent les messages. Chaque message est traité
dans une transaction avec la table `messages_traites` : un message livré deux fois ne débite pas
deux fois (« au moins une fois » + idempotence).

Cartes de test : un email contenant `+refus` est toujours refusé, `+accepte` toujours accepté ;
sinon refus aléatoire avec la probabilité `TAUX_ECHEC`.

## API

`GET /paiements/{reservation_id}` : paiement d'une réservation (diagnostic, vérification du rush).

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `postgresql://paiement:paiement@localhost:5432/paiement` | tables `paiements`, `outbox`, `messages_traites` |
| `RABBITMQ_URL`, `PREFETCH` | — , 20 | broker, messages en vol |
| `TAUX_ECHEC` | 0.2 | part des paiements refusés |
| `LATENCE_MIN_S`, `LATENCE_MAX_S` | 0.1, 0.8 | délai simulé de la banque |

## Tests

`make e2e` (paiement accepté, refusé, message dupliqué) et `make chaos-paiement` (tous les réplicas
tués pendant 20 s : les messages attendent dans la file, rien n'est perdu).
