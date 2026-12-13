# Inventaire : pourquoi un verrou etcd ET un UPDATE conditionnel ?

L'inventaire est le seul service qui décide si une place est `LIBRE`, `BLOQUEE` ou `VENDUE`.
Sa règle : **une place ne doit jamais être vendue deux fois**. Nous avons choisi **CP** (cours IV.1) :
en cas de doute (etcd sans quorum, base injoignable), il répond `UNAVAILABLE` plutôt que de
risquer une survente.

## Le chemin d'un `BloquerPlace`

```mermaid
sequenceDiagram
    participant R as reservation
    participant I as inventaire (gRPC)
    participant E as etcd (3 nœuds, Raft)
    participant P as PostgreSQL
    R->>I: BloquerPlace(evenement, n°12, resa-42) deadline 1,5 s
    I->>P: SELECT statut (pré-vérification SANS verrou : déjà prise → refus immédiat)
    I->>E: lease/grant TTL=5 s
    I->>E: txn : si /verrous/places/…/12 n'existe pas → créer (bail)
    E-->>I: succeeded, révision = 1834  ← jeton de clôture
    I->>P: UPDATE places SET statut='BLOQUEE', jeton_cloture=1834 … WHERE statut='LIBRE' AND jeton_cloture < 1834
    P-->>I: 1 ligne modifiée
    I->>E: lease/revoke (libère le verrou : seules les clés de CE bail sont effacées)
    I-->>R: OK (prix, expire_a, jeton)
```

## Première ligne de défense : le verrou distribué etcd

- etcd réplique ses données avec **Raft** : une écriture n'est validée que par une **majorité**
  (2 nœuds sur 3). Avec 3 nœuds, on tolère **1 panne** ; avec 2 pannes, plus aucune écriture
  n'est possible (le côté minoritaire refuse) : c'est le comportement **CP**.
- Le verrou est une clé créée **seulement si elle n'existe pas** (`create_revision == 0`), dans
  une transaction atomique.
- La clé est attachée à un **bail** de 5 s : si le service plante en tenant le verrou, celui-ci
  disparaît tout seul.
- La **révision etcd** de l'écriture est **strictement croissante** dans tout le cluster : on
  l'utilise comme **jeton de clôture** (fencing token).

Si le verrou est déjà pris, on répond tout de suite `ABORTED` (« place en cours de réservation »).
Attendre serait inutile : celui qui détient le verrou va très probablement obtenir la place.

## Deuxième ligne de défense : l'UPDATE conditionnel et le jeton de clôture

Un verrou distribué **ne suffit pas**, à cause du scénario décrit dans le cours (V.2) :

1. Le client A obtient le verrou avec le jeton **10**.
2. A se fige (pause du ramasse-miettes, machine virtuelle suspendue…) plus longtemps que son bail.
3. Le bail expire ; B obtient le verrou avec le jeton **11**, bloque la place, puis sa réservation
   est annulée et la place redevient `LIBRE`.
4. A se réveille, **croit encore détenir le verrou** et écrit.

Sans protection, A bloquerait la place avec une décision prise sur un état périmé. Avec la
condition `jeton_cloture < :jeton`, PostgreSQL **refuse** l'écriture de A (10 < 11) : le stockage
lui-même fait respecter l'ordre des détenteurs du verrou.

```sql
UPDATE places
   SET statut = 'BLOQUEE', reservation_id = $3, jeton_cloture = $5,
       expire_a = now() + make_interval(secs => $4)
 WHERE evenement_id = $1 AND numero = $2
   AND (statut = 'LIBRE' OR (statut = 'BLOQUEE' AND expire_a < now()))
   AND jeton_cloture < $5;
```

Cet UPDATE est **atomique** sur la ligne : même si 200 requêtes arrivaient en même temps sans
verrou, une seule le verrait réussir. Le test
`services/inventaire/tests/integration/test_concurrence.py` le prouve dans les deux cas
(avec et sans verrou).

## Idempotence des opérations

Le client gRPC de `reservation` réessaie sur `UNAVAILABLE`. Une réponse peut se perdre alors
que l'opération a réussi (cours III.2 : « réponse perdue »). Les trois opérations sont donc
**idempotentes** :

| Opération | Si on la rejoue |
|---|---|
| `BloquerPlace` (même `reservation_id`) | renvoie le même blocage |
| `VendrePlace` | « déjà VENDUE par cette réservation » → OK |
| `LibererPlace` | déjà libre ou attribuée ailleurs → OK, sans rien modifier |

## Expiration

Une place `BLOQUEE` dont `expire_a` est dépassé est considérée comme libre (elle peut être
re-bloquée tout de suite), et une tâche de fond la remet à `LIBRE` toutes les 5 s.
`VendrePlace` refuse une place dont le blocage a expiré : la saga déclenche alors un
**remboursement** (voir [saga.md](saga.md)).

## Tests

| Test | Ce qu'il prouve |
|---|---|
| `test_200_clients_sur_la_meme_place_un_seul_gagnant` | verrou etcd + base : 1 seul gagnant |
| `test_200_clients_sans_verrou_la_base_garde_un_seul_gagnant` | l'UPDATE conditionnel suffit à garantir l'unicité |
| `test_client_reveille_avec_un_vieux_jeton_est_refuse` | le jeton de clôture bloque l'écriture périmée |
| `test_bloquer_est_idempotent_pour_la_meme_reservation` | une nouvelle tentative ne crée pas de conflit |
| `test_vendre_apres_expiration_est_refuse` | pas de vente sur un blocage expiré |
| `tests/test_verrou.py` (faux etcd) | jetons croissants, verrou occupé, bascule entre nœuds |
