# Rapport — TicketFlow

**Conception et déploiement cloud d'une plateforme de billetterie distribuée, résiliente et scalable,
basée sur les microservices.**

Module *Architectures et Services Distribués* — ENSA Fès — décembre 2026.

---

## 1. Introduction

Lors de l'ouverture des ventes d'un événement très demandé, des milliers de personnes tentent
d'acheter en même temps une centaine de places. Une billetterie doit alors :

- **ne jamais vendre une place deux fois** : c'est la seule erreur impardonnable ;
- **rester disponible** malgré le pic et malgré la panne d'un composant ;
- **absorber la charge** en ajoutant des machines, sans réécrire le système.

Ces trois exigences tirent dans des directions opposées : la cohérence stricte demande de la
coordination, qui coûte de la disponibilité et de la latence. TicketFlow est l'occasion de mettre en
œuvre, sur un cas concret, les mécanismes du cours qui permettent d'arbitrer ces tensions :
microservices, communication synchrone et asynchrone, théorème CAP, consensus, verrou distribué,
saga, patterns de résilience, orchestration et déploiement cloud.

Le résultat est une plateforme de neuf microservices, testée par des scénarios bout en bout, des tests
de charge et des pannes provoquées, qui fonctionne à l'identique sous Docker Compose, sur un cluster
Kubernetes local (k3d) et, par le même chart Helm, sur Amazon EKS.

## 2. Besoins

### 2.1 Fonctionnels

| # | Besoin | Acteur |
|---|---|---|
| F1 | Créer un compte, se connecter | client |
| F2 | Consulter les événements et le plan des places en temps (quasi) réel | visiteur |
| F3 | Réserver une place ; elle est bloquée pendant le paiement | client |
| F4 | Payer ; en cas de refus, la place est libérée | client, banque |
| F5 | Recevoir le billet (PDF avec QR code signé) par e-mail et le télécharger | client |
| F6 | Créer un événement | administrateur |
| F7 | Suivre les ventes en direct ; recalculer les statistiques depuis l'historique | administrateur |

### 2.2 Non fonctionnels

| # | Exigence | Mesure retenue |
|---|---|---|
| NF1 | **Zéro survente** | vérifiée en base après chaque test de charge et de panne |
| NF2 | Tenue de charge | 2 000 clients pour 100 places en 60 s ; POST p95 < 2 s ; < 1 % d'erreurs |
| NF3 | Tolérance aux pannes | perte d'un réplica, d'un membre etcd, du broker, du service de paiement |
| NF4 | Scalabilité horizontale | services sans état, réplicas ajoutés automatiquement (HPA) |
| NF5 | Observabilité | métriques, logs corrélés, tableau de bord |
| NF6 | Sécurité | aucun secret dans le code ni les images ; pas de clé AWS ; conteneurs non root |
| NF7 | Coût maîtrisé | démonstration AWS à quelques dollars, alertes de budget |

## 3. Architecture

### 3.1 Découpage

Le découpage suit les sous-domaines métier et, surtout, leurs **besoins de cohérence différents** :

| Service | Responsabilité | Cohérence | Stockage |
|---|---|---|---|
| gateway | point d'entrée unique : routage, JWT, limitation de débit, disjoncteur | — | Redis |
| auth | comptes, JWT | forte (locale) | PostgreSQL |
| catalogue | événements et prix | **AP** : une donnée vieille de 30 s est acceptable | PostgreSQL + cache Redis |
| inventaire | état de chaque place | **CP** : en cas de doute, refuser | PostgreSQL + etcd |
| reservation | réservations, orchestration de la saga | à terme (saga) | PostgreSQL |
| paiement | banque simulée | locale + idempotence | PostgreSQL |
| notification | billet PDF, e-mail | locale + idempotence | volume / S3 |
| pont-kafka | copie des événements vers le journal | au moins une fois | — |
| analytics | statistiques en direct | **à terme** | Redis |

Chaque service possède **sa** base (6 bases PostgreSQL logiques) et n'accède jamais à celle d'un
autre : les services communiquent uniquement par leurs interfaces. Ils sont **sans état** (l'état est
en base, dans Redis ou dans le JWT), ce qui permet d'en lancer autant de réplicas que nécessaire.

Le schéma d'ensemble figure dans le [README](../README.md#architecture).

### 3.2 Communication

| Type | Technologie | Utilisée pour | Pourquoi |
|---|---|---|---|
| Synchrone, externe | REST/JSON via la gateway | navigateur, k6 | universel, facile à tester |
| Synchrone, interne | **gRPC** (protobuf) | catalogue et reservation → inventaire | contrat typé (`proto/inventaire.proto`), deadlines natives, HTTP/2, faible latence sur le chemin critique |
| Asynchrone, tâches | **RabbitMQ** (AMQP), exchange topic `evenements` | étapes de la saga, création des places, e-mails | découplage temporel : un service en panne retrouve ses messages à son retour |
| Asynchrone, journal | **Kafka** (KRaft), topic `ventes` partitionné par événement | statistiques | historique conservé et **relisible** ; plusieurs lecteurs indépendants |

Règle suivie : une interaction est **synchrone seulement si l'utilisateur attend la réponse pour
continuer** (savoir si sa place est bloquée). Tout le reste (paiement, billet, statistiques) est
asynchrone : la réservation répond **202 Accepted** en quelques dizaines de millisecondes.

### 3.3 Déploiement

| Environnement | Rôle | Particularités |
|---|---|---|
| Docker Compose | développement, tests, chaos | ≈ 25 conteneurs ; toxiproxy pour injecter de la latence |
| k3d (Kubernetes local) | validation Kubernetes | 1 serveur + 2 agents ; chart Helm ; HPA, PDB, sondes |
| AWS EKS | démonstration cloud | même chart (`values-aws.yaml`) ; RDS, S3, ECR ; Terraform ; GitHub Actions (OIDC) |

## 4. Choix de conception

### 4.1 Le cœur du problème : bloquer une place sans jamais la vendre deux fois

L'inventaire tourne en **plusieurs réplicas** (disponibilité, charge). Deux réplicas peuvent donc
recevoir au même instant une demande pour la même place. Deux lignes de défense
([inventaire.md](inventaire.md)) :

1. **Verrou distribué etcd** (exclusion mutuelle entre réplicas). Le verrou est une clé
   `places/<événement>/<numéro>` créée par une **transaction** etcd (« créer si absente ») et attachée à
   un **bail** (TTL) : si le réplica meurt, le verrou disparaît seul. etcd est répliqué par **Raft** sur
   trois membres : un verrou n'est accordé que si une **majorité** (2/3) l'a enregistré.
2. **UPDATE conditionnel + jeton de clôture**. Un verrou peut expirer alors que son détenteur croit
   encore le tenir (pause du ramasse-miettes, partition réseau). La révision etcd du verrou sert de
   **jeton de clôture** monotone, écrit avec la place ; l'écriture n'a lieu que si la place est libre
   **et** si le jeton est plus récent que le dernier écrit. Le retardataire est rejeté.

La seconde ligne suffit à garantir la règle (la base fait foi) ; la première évite que deux réplicas
fassent le travail en parallèle et donne un comportement prévisible sous contention. Les tests
d'intégration le démontrent sur un vrai PostgreSQL et un vrai etcd : 200 demandes concurrentes sur la
même place, **un seul gagnant**, avec et sans verrou ; un client « réveillé » avec un vieux jeton est
refusé.

Pourquoi etcd plutôt qu'un verrou Redis ? Redis, même avec Redlock, ne fournit ni consensus ni jeton
monotone : il ne protège pas contre un détenteur en retard. etcd est **linéarisable** et sa révision
est exactement le jeton dont on a besoin.

### 4.2 Le théorème CAP, appliqué service par service

Pendant une partition, il faut choisir entre cohérence et disponibilité. TicketFlow ne fait pas un
choix global mais **un choix par donnée** :

- **catalogue = AP**. Le nom d'un match ou un prix peut avoir 30 s de retard (cache Redis). Si
  l'inventaire est injoignable, le plan des places est servi depuis le cache, marqué
  `disponibilite_approximative` : l'utilisateur voit quelque chose plutôt qu'une erreur ;
- **inventaire = CP**. Sans quorum etcd ou sans base, l'inventaire **refuse** de bloquer (503). On
  préfère une indisponibilité partielle et momentanée à une survente.

Le scénario `make chaos-etcd` montre les deux côtés : avec 2 membres etcd sur 3 arrêtés, les
réservations sont refusées, mais le plan reste consultable.

### 4.3 La saga de réservation

Une réservation touche trois bases (reservation, inventaire, paiement). Une transaction distribuée
(2PC) verrouillerait les trois et dépendrait d'un coordinateur. On utilise une **saga orchestrée**
par reservation ([saga.md](saga.md)) : une suite de transactions locales reliées par des événements,
avec des **compensations** :

```
POST /reservations ─▶ BloquerPlace (gRPC) ─▶ réservation EN_ATTENTE_PAIEMENT + outbox ─▶ 202
                                                       │ reservation.creee
                                                       ▼
                                   paiement ─▶ paiement.accepte ──▶ VendrePlace ─▶ CONFIRMEE ─▶ billet
                                            └▶ paiement.refuse ───▶ LibererPlace ─▶ ANNULEE (compensation)
         paiement accepté après expiration du blocage ─▶ ANNULEE + paiement.rembourser (compensation)
```

Trois mécanismes rendent la saga fiable malgré les pannes :

| Mécanisme | Problème résolu |
|---|---|
| **Outbox** | « écrire en base puis publier » peut échouer entre les deux. L'événement est inséré dans la même transaction que la réservation ; un relais le publie ensuite, avec accusé du broker. |
| **Livraison au moins une fois + consommateurs idempotents** | Un message peut être livré deux fois (reconnexion, redémarrage). Chaque consommateur enregistre le `message_id` dans `messages_traites` **dans la même transaction** que son effet : le second passage ne fait rien. |
| **`Idempotency-Key`** | Un client qui renvoie son POST (délai dépassé, double clic) obtient la même réponse, pas une seconde réservation. |

Le choix « orchestrée » plutôt que « chorégraphiée » : l'état de la saga est à un seul endroit, plus
simple à comprendre, à tester et à déboguer ; paiement et notification restent découplés.

### 4.4 Résilience

Chaque appel distant a un **délai**, et les échecs transitoires sont **retentés** avec un backoff
exponentiel et une **gigue** complète (pour ne pas synchroniser les clients). Le détail est dans
[resilience.md](resilience.md) ; les points structurants :

- **Délais emboîtés** : un délai interne doit être plus court que celui de l'appelant. La deadline gRPC
  de reservation (1,5 s) est plus longue que le délai de connexion à etcd (0,3 s), pour que
  l'inventaire bascule sur un autre membre etcd **avant** que reservation n'abandonne.
- **« Délai dépassé » n'est pas « échec »** : un `BloquerPlace` peut réussir côté inventaire alors que
  reservation a abandonné. reservation programme alors une **libération différée** (idempotente, et
  limitée à *sa* réservation) pour ne pas laisser la place bloquée dix minutes.
- **Disjoncteur** dans la gateway, un par service : après 5 échecs, réponse 503 immédiate pendant 15 s
  au lieu d'empiler des requêtes vers un service en panne, puis appel d'essai.
- **Limitation de débit** par seau à jetons dans Redis (script Lua atomique, partagé par les réplicas
  de gateway), par utilisateur ou par IP ; 429 avec `Retry-After`.
- **Cloisons** : un pool de connexions par service en aval ; un service lent n'épuise pas les
  connexions des autres.
- **Readiness graduée** : RabbitMQ n'est pas une dépendance bloquante pour reservation, car l'outbox
  absorbe sa panne ; retirer le pod du Service à ce moment aggraverait la panne.
- **Démarrage sans dépendances** : chaque service démarre et répond même si RabbitMQ est absent ; la
  connexion se fait en arrière-plan.

### 4.5 Observabilité

Trois outils ([observabilite.md](observabilite.md)) : métriques Prometheus exposées par chaque service
(HTTP, gRPC, messages, verrous, paiements, lag Kafka), logs JSON portant un `correlation_id` propagé à
travers HTTP, gRPC et RabbitMQ, et un tableau de bord Grafana provisionné « as code » (28 panneaux en 6 rangées,
identique en local et sur Kubernetes). Pendant les essais, il montre en direct le HPA ajouter des
pods, le disjoncteur s'ouvrir et se refermer, et l'élection d'un nouveau leader Raft.

### 4.6 Kubernetes

Le chart Helm ([kubernetes.md](kubernetes.md)) décrit 14 Deployments et 4 StatefulSets (PostgreSQL,
RabbitMQ, Kafka, etcd à 3 membres). Choix
principaux :

- **sondes** séparées : *startup* (démarrage lent toléré), *liveness* (processus vivant), *readiness*
  (dépendances critiques) ;
- **HPA** (`autoscaling/v2`) sur la gateway et reservation, avec une politique de descente lente ;
- **PodDisruptionBudget** : une maintenance de nœud ne retire jamais tous les réplicas d'un service ;
- **mises à jour progressives** sans interruption (`maxUnavailable: 0`, pause avant arrêt pour que le
  Service retire le pod d'abord) ;
- **sécurité des pods** : utilisateur non root, système de fichiers en lecture seule, capabilities
  retirées, profil seccomp ;
- tags d'images dérivés du contenu, pour qu'un changement de code soit toujours redéployé.

### 4.7 Cloud AWS

L'infrastructure est décrite en **Terraform** ([aws.md](aws.md)) : VPC sur deux zones, EKS 1.36 avec
trois nœuds `t3.medium`, RDS PostgreSQL privé avec TLS obligatoire, bucket S3 privé pour les billets,
registres ECR, alertes de budget. Le même chart Helm est déployé avec `values-aws.yaml`.

Sécurité : **aucune clé AWS** n'existe dans le projet. GitHub Actions obtient des identifiants de
1 heure par **OIDC**, limités au dépôt et à l'environnement `aws` ; le pod notification accède à S3 par
**EKS Pod Identity**, limité à `PutObject`/`GetObject` sous `billets/`.

Coût ([cout-aws.md](cout-aws.md)) : **≈ 0,32 $/h**, soit ≈ 1,30 $ pour une démonstration de 4 h.
Choix d'économie assumés : pas de NAT Gateway, RDS mono-zone, une instance RDS pour les six bases,
NLB plutôt qu'ALB. Alertes AWS Budgets à 5 $ et 10 $ ; `make aws-down` supprime aussi les ressources
créées par Kubernetes (Load Balancer, volumes EBS), que Terraform ne connaît pas.

## 5. Validation

### 5.1 Stratégie de test

| Niveau | Contenu | Commande |
|---|---|---|
| Unitaire (23 tests) | disjoncteur, routes et contrôle d'accès de la gateway, JWT, client etcd (bascule, délais, libération), bus RabbitMQ | `make test` |
| Intégration (5 tests) | concurrence réelle sur PostgreSQL + etcd : 200 clients / 1 place, jeton périmé, idempotence, expiration | `make test-integration` |
| Bout en bout (6 scénarios) | saga complète, compensation, 409, `Idempotency-Key`, message dupliqué, message empoisonné → DLQ | `make e2e`, `make k8s-e2e` |
| Charge | rush (k6, modèle ouvert) + vérification en base ; charge soutenue | `make rush`, `make k8s-rush`, `make k8s-charge` |
| Chaos (5 scénarios) | pannes réelles, chacune avec ses assertions | `make chaos` |
| Statique | ruff, `helm lint`, `terraform validate` | CI GitHub Actions |

La **vérification de survente** (`tests/load/verifier_survente.py`) lit directement les bases
après la fin de la saga : places vendues ≤ capacité, aucune place confirmée pour deux réservations,
place vendue ⇔ réservation confirmée, toute confirmation a un paiement accepté, aucun client débité
pour une réservation annulée, aucune réservation restée en attente.

### 5.2 Résultats

Machine de développement : 4 vCPU, qui exécute aussi k6. Les ordres de grandeur comptent plus que les
valeurs absolues.

**Rush (2 000 clients, 100 places, 60 s)**

| | Docker Compose | Kubernetes (k3d) |
|---|---|---|
| POST /reservations p95 | 1,04 s | **0,33 s** |
| Erreurs HTTP | 0,03 % | 0,04 % |
| Places vendues / doublons | 100 / **0** | 100 / **0** |

Côté Compose, 119 réservations ont été acceptées pour 100 places : les 19 paiements refusés par la
banque simulée ont libéré leur place, revendue à d'autres clients.

**Charge soutenue sur Kubernetes** (≈ 200 requêtes/s pendant 3 min, redémarrage progressif de trois
Deployments en pleine charge) : **42 217 requêtes, 0 échec**, p95 = 13 ms ; le HPA porte la gateway de
2 à 6 réplicas, puis redescend à 2 après la charge.

**Chaos** (Docker Compose)

| Scénario | Comportement observé |
|---|---|
| Tous les réplicas de paiement tués 20 s | réservations acceptées (202), messages conservés dans la file durable, toutes confirmées au retour |
| Inventaire arrêté | plan servi depuis le cache (repli) ; réservations refusées en 503, aucune vente à l'aveugle ; disjoncteur ouvert puis refermé |
| +3 s de latence vers l'inventaire | 503 après la deadline de 1,5 s ; la compensation différée libère la place |
| 1 puis 2 membres etcd sur 3 arrêtés | 1 : réservations acceptées ; 2 : réservations refusées (CP), plan consultable ; retour automatique |
| RabbitMQ arrêté | réservations acceptées (outbox) ; un réplica de reservation redémarré pendant la panne redevient prêt ; saga terminée au retour du broker |

**Kubernetes** : perte d'un membre etcd pendant les tests bout en bout, 12/12 scénarios réussis sans
erreur ; redémarrage complet du cluster, tous les pods prêts en 50 s, sans redémarrage en boucle.

### 5.3 Ce que les essais ont révélé

Les tests de charge et de panne ont trouvé des défauts qu'aucun test unitaire ne montrait. Tous
concernaient la **disponibilité** ou la **performance**, **jamais la cohérence** : la règle métier a
tenu à chaque itération. Les plus instructifs :

| Défaut | Cause | Correction |
|---|---|---|
| 86 places vendues sur 100 | un délai dépassé n'est pas un échec : des blocages réussis restaient orphelins | libération différée idempotente |
| La gateway saturait à 112 req/s | middleware qui recopiait chaque réponse en flux | middleware ASGI pur, réponses lues d'un bloc : 168 req/s (+50 %) |
| Un réplica d'inventaire inutilisé | proxy TCP unique devant l'inventaire | résolution DNS + équilibrage `round_robin` côté client gRPC |
| Chaque refus coûtait 3 écritures Raft | verrou pris avant de constater que la place était prise | lecture préalable sans verrou ; l'UPDATE sous verrou reste seul juge (503 : 140 → 2) |
| Files RabbitMQ perdues après redémarrage du broker | références faibles dans la bibliothèque cliente | références fortes, redéclaration à la reconnexion |
| Libération de verrou dangereuse | suppression de la clé, même si notre bail avait expiré | révocation du bail : seule *notre* clé disparaît |
| 503 à la perte d'un pod etcd (Kubernetes seulement) | délai de connexion etcd (2 s) plus long que la deadline de l'appelant (1,5 s) | connexion en 0,3 s puis second passage au délai normal |
| RabbitMQ ne redémarrait plus | `fsGroup` réappliqué récursivement : cookie Erlang trop ouvert | `fsGroupChangePolicy: OnRootMismatch` |
| Services en redémarrage en boucle pendant une panne de RabbitMQ | attente du broker avant de répondre aux sondes | connexion en arrière-plan ; l'outbox garde les messages |

## 6. Limites et perspectives

| Limite | Perspective |
|---|---|
| Traçage limité au `correlation_id` dans les logs | OpenTelemetry + Jaeger/Tempo pour visualiser chaque span |
| RabbitMQ, Kafka, Redis à un seul réplica (coût) | RabbitMQ à 3 nœuds (files quorum déjà utilisées), Kafka à 3 brokers, Redis Sentinel ou ElastiCache |
| RDS mono-zone | Multi-AZ en production (bascule automatique) |
| Disjoncteurs par instance de gateway | acceptable (comportement d'Envoy, Resilience4j) ; un maillage de services (Istio, Linkerd) les centraliserait |
| HPA sur le CPU uniquement | métriques applicatives (longueur de file, p95) via un adaptateur Prometheus ou KEDA |
| Pas de NetworkPolicies | n'autoriser que les flux prévus (gateway → services, services → bases) |
| Mesures sur une seule machine de 4 vCPU | rejouer le rush sur EKS, k6 lancé depuis une autre machine |
| Déploiement AWS validé statiquement (`terraform validate`, `helm lint`) mais pas exécuté | premier `make aws-up` : vérifier versions d'add-ons et de charts, puis `make aws-down` |
| Paiement simulé | prestataire réel avec webhooks signés ; la saga et l'idempotence sont déjà prêtes pour cela |

## 7. Conclusion

TicketFlow montre que la règle « une place n'est jamais vendue deux fois » peut être tenue **sous
charge et pendant des pannes** sans sacrifier toute la disponibilité, à condition de choisir la
cohérence **là où elle compte** : forte et consensuelle pour l'inventaire (etcd, Raft, jeton de
clôture), à terme pour la saga, approximative pour le catalogue et les statistiques.

Le projet a surtout confirmé une leçon du cours : dans un système distribué, les difficultés
apparaissent aux frontières — un délai dépassé dont on ignore l'issue, un message livré deux fois,
un délai interne plus long que celui de l'appelant, un composant qui démarre avant ses dépendances.
Ce sont les tests de charge et de panne, plus que les tests unitaires, qui les ont révélées.

## Annexe A — Versions

| Composant | Version |
|---|---|
| Python, FastAPI, grpcio | 3.12, 0.115, 1.68 |
| PostgreSQL, Redis, RabbitMQ, Kafka (KRaft), etcd | 16, 7.4, 4.0, 3.9, 3.5.17 |
| Prometheus, Grafana, k6 | 3.0.1, 11.4.0, 0.55.0 |
| k3s (k3d), Helm | 1.31.4, 3.16 |
| Kubernetes sur EKS, Terraform, provider AWS | 1.36, ≥ 1.9 (testé 1.17.3), 6.75.0 |
| React, Vite | 18.3.1, 5.4.11 |

## Annexe B — Reproduire les résultats

```bash
make up && make seed
make lint test test-integration e2e
make rush
make chaos
make k8s-up && make k8s-e2e && make k8s-rush && make k8s-charge
make aws-plan                      # aperçu, gratuit ; make aws-up / aws-down : payant
```
