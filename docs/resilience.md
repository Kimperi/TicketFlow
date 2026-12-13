# Résilience, test de charge et chaos (étape 5)

> Objectif : prouver, mesures à l'appui, que la règle métier centrale (« une place n'est
> jamais vendue deux fois ») tient **sous forte charge** et **pendant des pannes réelles**,
> et que le système se dégrade proprement au lieu de s'effondrer.

## 1. Patterns de résilience : où et comment

| Pattern (cours V.3) | Où dans le code | Réglage |
|---|---|---|
| **Timeout / deadline** | gRPC reservation → inventaire (`client_inventaire.py`) ; catalogue → `EtatPlaces` ; gateway → services (httpx) ; inventaire → etcd | 1,5 s (`INVENTAIRE_DEADLINE_S`) ; 0,3 s ; 5 s ; 2 s |
| **Retry + backoff exponentiel + gigue** | `commun/resilience.py` : client gRPC (sur `UNAVAILABLE` seulement), consommateurs RabbitMQ (nack après attente), connexions PostgreSQL / Kafka au démarrage, connexion RabbitMQ en arrière-plan (tentatives illimitées) | `uniform(0, min(max, base·2ⁿ))` (*full jitter*) |
| **Disjoncteur** | `gateway/app/disjoncteur.py`, un par service en aval | 5 échecs (`DISJONCTEUR_SEUIL`), 15 s ouvert (`DISJONCTEUR_DELAI_S`) |
| **Cloisons (bulkhead)** | gateway : un client HTTP et un pool de connexions **par** service | 100 connexions (`POOL_PAR_SERVICE`) |
| **Repli (fallback)** | catalogue : plan des places servi depuis Redis, marqué `disponibilite_approximative` | cache 1 h |
| **Limitation de débit** | gateway : seau à jetons atomique (script Lua dans Redis), 429 + `Retry-After` | 20 jetons, 10/s (`RL_CAPACITE`, `RL_DEBIT`) |
| **Idempotence** | `Idempotency-Key` (reservation), table `messages_traites` (consommateurs), `vu:<message_id>` (analytics) | – |
| **Compensation** | saga orchestrée (`reservation/app/saga.py`) + **compensation différée** quand l'issue d'un appel est inconnue | 4 essais avec gigue |
| **Files durables + DLQ** | quorum queues, ack manuel, `x-delivery-limit` | 5 livraisons puis `<file>.dlq` |
| **Outbox** | `commun/outbox.py` : l'événement est écrit dans la même transaction que la donnée | relais toutes les 100 ms |
| **Choix CP** | inventaire : sans quorum etcd, **refus** de bloquer une place (UNAVAILABLE → 503) | – |
| **Readiness graduée** | `creer_app(verifications=…, informations=…)` : RabbitMQ n'est **pas** bloquant pour reservation, catalogue, inventaire, notification (l'outbox absorbe la panne) | – |

## 2. Test de charge « ouverture des ventes »

```bash
make up && make seed
make rush                          # 2 000 clients sur 60 s, 100 places, puis vérification
VUS=500 PLACES=50 DUREE=30s make rush
```

**Scénario** (`tests/load/rush.js`, k6) : le `setup` crée un événement neuf et 200 comptes
clients (par lots, en respectant le rate limiting de l'inscription). Puis 2 000 clients
arrivent à **débit constant** sur 60 s (exécuteur `constant-arrival-rate` : modèle *ouvert*,
les clients arrivent sans attendre que les précédents aient fini). Chacun lit le plan,
choisit une place libre au hasard, la réserve avec une `Idempotency-Key`, et réessaie
(jusqu'à 6 fois) en cas de 409 / 429 / 503.

**Seuils k6** : `http_req_failed < 1 %` (409 et 429 sont des réponses *normales* sous
concurrence, pas des erreurs) et `p95(POST /reservations) < 2 s`.

**Vérification** (`tests/load/verifier_survente.py`, `make verifier`) : une fois la saga
terminée, le script croise les **trois bases** (inventaire, reservation, paiement) :

| Contrôle | Pourquoi |
|---|---|
| places vendues ≤ capacité | pas de survente globale |
| aucune place confirmée pour deux réservations | pas de double vente d'un siège |
| place `VENDUE` ⇔ réservation `CONFIRMEE` (même id) | inventaire et saga cohérents |
| toute réservation confirmée a un paiement `ACCEPTE` | pas de billet gratuit |
| aucun client débité pour une réservation annulée | compensations appliquées |
| aucune réservation restée `EN_ATTENTE_PAIEMENT` | la saga se termine toujours |

### Résultat final (machine de développement : 4 vCPU, 25 conteneurs + k6)

```
     conflits_409...................: 136
   ✓ duree_post_reservation.........: avg=306ms  med=208ms  p(90)=750ms  p(95)=1.04s  max=1.33s
     http_req_duration..............: avg=66ms   med=9ms    p(90)=185ms  p(95)=315ms
   ✓ http_req_failed................: 0.03%   1 out of 2622
     reservations_reussies..........: 119
     salle_complete.................: 1881

places vendues ≤ capacité                                    ✔  100 / 100
aucune place confirmée pour deux réservations                ✔  doublons : aucun
place VENDUE ⇔ réservation CONFIRMEE (même réservation)      ✔  100 vendues, 100 confirmées
toute réservation confirmée a un paiement ACCEPTE            ✔  100 / 100
aucun client débité pour une réservation annulée             ✔  0 remboursement(s)
aucune réservation bloquée en attente                        ✔  119 réservations au total

Réservations : 119 · confirmées : 100 · annulées : 19 (dont 19 paiement(s) refusé(s) par la banque simulée)
RÉSULTAT : ZÉRO SURVENTE ✔
```

119 réservations acceptées pour 100 places : les 19 paiements refusés par la banque simulée
(`TAUX_ECHEC = 0,2`) ont libéré leur place, qui a été revendue à un autre client.

### Ce que la charge nous a appris (itérations successives)

| # | Changement | POST p95 | Échecs HTTP | Places vendues | Survente |
|---|---|---|---|---|---|
| 0 | 2 000 clients **simultanés**, gateway d'origine | 12,25 s | – | 97 / 100 | 0 |
| 1 | middleware ASGI pur, réponses non streamées, arrivées étalées sur 60 s | 1,61 s | 4,6 % | **86** / 100 | 0 |
| 2 | **compensation différée** après un délai dépassé | 4,49 s | 4,7 % | 100 / 100 | 0 |
| 3 | round-robin réel entre les réplicas d'inventaire + **pré-vérification sans verrou** | 1,94 s | 0,11 % | 100 / 100 | 0 |
| 4 | pile complète reconstruite (readiness graduée, corrections RabbitMQ) : résultat ci-dessus | **1,04 s** | **0,03 %** | 100 / 100 | 0 |

La règle métier a tenu à **chaque** itération : les problèmes rencontrés concernaient la
performance et la disponibilité, jamais la cohérence. C'est exactement ce qu'on attend
d'un composant CP protégé par deux lignes de défense (verrou etcd + UPDATE conditionnel
avec jeton de clôture).

1. **La gateway était le goulot d'étranglement** (un seul processus Python à 94 % de CPU,
   112 req/s). Le middleware `@app.middleware("http")` de Starlette recopie chaque corps de
   réponse dans un flux intermédiaire, et relayer toutes les réponses en *streaming* coûte
   cher. Un middleware ASGI pur et des réponses lues d'un bloc (le streaming est réservé au
   SSE) : **168 req/s (+50 %)**. En production, on ajoute des réplicas (HPA).
2. **« Délai dépassé » ≠ « échec »** (cours I : on ne distingue pas un nœud lent d'un nœud
   mort). Sous charge, des appels `BloquerPlace` dépassaient la deadline… mais avaient
   **réussi** côté inventaire : 14 places restaient bloquées pour rien jusqu'à l'expiration
   (10 min), d'où 86 ventes seulement. Correctif : quand l'issue est inconnue, reservation
   programme un `LibererPlace` différé (idempotent, et qui ne libère que pour CETTE
   réservation). Résultat : 100 / 100.
3. **Répartition de charge** : reservation passait par toxiproxy, qui ouvre *un seul*
   tunnel TCP vers *une* réplique. La seconde réplique d'inventaire ne recevait aucun
   blocage. Les appels vont désormais directement à `dns:///inventaire:50051` avec la
   politique gRPC `round_robin` ; toxiproxy n'est utilisé que pendant `make chaos-latence`.
4. **Ne pas payer le consensus pour rien** : la plupart des POST visent une place qui vient
   d'être prise (le plan du client a quelques centaines de ms de retard). Chacun coûtait
   pourtant 3 écritures Raft (bail, transaction, révocation) avant d'être refusé.
   Une lecture préalable, sans verrou, refuse ces demandes immédiatement ; l'UPDATE
   conditionnel sous verrou reste la seule vérification qui fait foi. 503 : 140 → 2.

### Défauts trouvés en chemin (et corrigés)

- **Files RabbitMQ perdues après un redémarrage du broker.** aio-pika ne garde que des
  références *faibles* vers les files déclarées : nos objets locaux étaient ramassés par le
  GC et **jamais redéclarés** à la reconnexion. Corrigé dans `Bus` (références fortes, canal
  de topologie gardé ouvert). En prime, `hostname: rabbitmq` dans Compose : RabbitMQ range ses
  données sous `rabbit@<hôte>`, un nom d'hôte aléatoire donnait un nœud vierge à chaque
  recréation du conteneur. Vérifié par le scénario `make chaos-rabbitmq`.
- **Libération du verrou etcd dangereuse.** `deleterange` sur la clé pouvait effacer le
  verrou d'un **autre** client si notre bail avait déjà expiré. On révoque désormais le bail :
  etcd ne supprime que les clés attachées à *ce* bail (test `test_liberer_ne_supprime_pas_le_verrou_d_un_autre`).

## 3. Chaos : pannes réelles, comportement observé

Chaque scénario provoque une vraie panne (`docker compose kill/stop`, toxiproxy), observe
le système depuis l'extérieur (API publique, RabbitMQ, base), puis rétablit la situation.
Code de sortie ≠ 0 si un comportement attendu n'est pas constaté.

```bash
make chaos            # les 5 scénarios
make chaos-etcd       # un seul
```

### 3.1 `make chaos-paiement` : tous les réplicas de paiement tués pendant 20 s

```
▶ Pendant la panne : 5 réservations
  · place 1 → HTTP 202 en 37 ms   (…places 2 à 5 : 20 à 27 ms)
  ✔ les 5 réservations sont acceptées (202) malgré la panne
  ✔ 5 demande(s) de paiement en attente dans la file durable
  ✔ les réservations attendent leur paiement (EN_ATTENTE_PAIEMENT)
▶ Rétablissement : docker compose start paiement
  ✔ les 5 réservations sont CONFIRMEES après le retour du service
  ✔ la file est vidée
```
**Couplage temporel faible** : le client n'attend jamais la banque ; la file durable
absorbe la panne. Détail observé : juste après le `SIGKILL`, RabbitMQ croit encore les
consommateurs vivants pendant 3 à 4 s et peut leur livrer un message ; non acquitté (ack
manuel), ce message revient en file dès que la fermeture des connexions est constatée. Le
scénario attend donc ce retour (15 s au plus) au lieu d'un délai fixe de 2 s, qui s'est révélé
trop juste.

### 3.2 `make chaos-inventaire` : inventaire complètement arrêté

```
  ✔ plan servi depuis le cache, marqué approximatif (HTTP 200, 7 ms)
  · tentative 1 → HTTP 503 en    39 ms : Inventaire momentanément indisponible, réessayez
  · …tentatives 2 à 5 : 503 en 52 à 143 ms
  · tentative 6 → HTTP 503 en     2 ms : Service reservation momentanément indisponible (disjoncteur ouvert)
  ✔ toutes refusées proprement en 503 (aucune place vendue à l'aveugle)
  ✔ disjoncteur de la gateway : OUVERT
  ✔ réservation de nouveau acceptée après 10 s
  ✔ appel d'essai réussi : le disjoncteur s'est refermé
```
**CAP en action** : le catalogue (AP) reste disponible avec une donnée possiblement
périmée ; la réservation (CP) refuse. Le disjoncteur répond en 2 ms au lieu de
solliciter un service en difficulté.

### 3.3 `make chaos-latence` : latence réseau vers l'inventaire (toxiproxy)

```
  · place 1 → HTTP 202 en 52 ms                   (référence)
  · place 2 → HTTP 202 en 339 ms                  (+300 ms : plus lent, mais accepté)
  · place 3 → HTTP 503 en 1517 ms                 (+3 000 ms : coupé par la deadline de 1,5 s)
  · place 3 juste après la panne : BLOQUEE (le blocage a peut-être abouti)
  ✔ la compensation différée a libéré la place 3
```
Sans deadline, la requête aurait attendu 3 s (ou indéfiniment) en immobilisant une
connexion. La place 3 montre concrètement qu'un délai dépassé n'est **pas** un échec :
l'inventaire l'avait bel et bien bloquée.

### 3.4 `make chaos-etcd` : 1 puis 2 nœuds etcd sur 3

```
▶ Panne d'un nœud : docker compose kill etcd3 (il reste 2/3 nœuds = quorum)
  ✔ réservation acceptée : Raft tolère la perte d'un nœud sur trois
▶ Panne d'un 2e nœud : docker compose kill etcd2 (1/3 nœud = PLUS de quorum)
  · place 2 → HTTP 503 en 1513 ms
  ✔ réservation REFUSÉE (CP) : pas de verrou sans quorum, donc pas de risque de survente
  ✔ le plan des places reste consultable (lecture sans etcd)
▶ Rétablissement : docker compose start etcd2 etcd3
  ✔ les 3 nœuds sont de nouveau sains (Raft resynchronisé)
```
`etcdctl endpoint status` montre l'**élection** : avant la panne, leader `etcd1` au
terme 2 ; après, leader `etcd2` au terme 3. Avec 2n + 1 nœuds, Raft tolère n pannes.

### 3.5 `make chaos-rabbitmq` : broker arrêté pendant des réservations

```
  · place 1 → HTTP 202 en 26 ms   (…places 2 et 3 : 27 ms)
  ✔ les réservations sont acceptées (202) sans broker
  ✔ 3 événement(s) conservé(s) dans l'outbox, en attente de publication
▶ Pendant la panne : redémarrage du service reservation
  ✔ reservation (2 réplicas) redémarre et redevient prêt sans RabbitMQ
  · /ready : {"pret":true,"dependances":{"postgres":"ok","rabbitmq":"ko: RuntimeError (non bloquant)"}}
  · place 4 → HTTP 202 en 28 ms
  ✔ le service redémarré accepte des réservations
▶ Rétablissement : docker compose start rabbitmq
  ✔ le relais a publié tout l'outbox
  ✔ la saga s'est terminée : les 4 réservations sont CONFIRMEES
```
**Pattern outbox** : sans lui, il faudrait choisir entre « écrire en base puis publier »
(événement perdu si le broker tombe entre les deux) et refuser les commandes pendant la
panne. Ici, aucune perte et aucune indisponibilité. Le redémarrage de reservation pendant la
panne a été ajouté à l'étape 6 : sur Kubernetes, un service qui attendait RabbitMQ au démarrage
était tué en boucle par sa sonde de démarrage (voir [kubernetes.md](kubernetes.md)). La
connexion se fait désormais en arrière-plan (`Bus.lancer()`).

## 4. Limites et suites possibles

- Les mesures de charge sont faites sur **une seule machine** (4 vCPU) qui héberge aussi
  k6 : les chiffres absolus sont pessimistes. Sur Kubernetes, l'HPA ajoute des réplicas de
  gateway et de reservation (étape 6).
- Les disjoncteurs sont **par instance** de gateway (état en mémoire) : avec N réplicas,
  chacune apprend la panne de son côté. C'est le comportement habituel (Envoy, Resilience4j).
- Chaos sur Kubernetes : `kubectl delete pod` sur l'inventaire pendant `make rush` montre
  le PodDisruptionBudget et les sondes de readiness (étape 6).
