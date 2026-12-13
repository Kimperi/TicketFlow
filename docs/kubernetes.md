# TicketFlow sur Kubernetes (k3d + Helm)

Ce document décrit le déploiement de TicketFlow sur Kubernetes : le chart Helm, les choix faits pour
chaque composant, et les essais réalisés sur un cluster local k3d (charge, autoscaling, mises à jour
et pannes). Le même chart sert au déploiement AWS (EKS) de l'étape suivante, avec `values-aws.yaml`.

## Démarrage

Prérequis : Docker, [k3d](https://k3d.io) ≥ 5.7, kubectl, Helm ≥ 3.16, Python 3, curl.

```bash
make k8s-up       # cluster k3d (1 serveur + 2 agents) + images + chart Helm + données de démo
make k8s-e2e      # scénarios bout en bout de la saga contre le cluster
make k8s-rush     # rush k6 (2 000 clients / 100 places / 60 s) + vérification « zéro survente »
make k8s-charge   # charge soutenue de 4 min pour voir l'autoscaling (HPA)
make k8s-down     # supprime le cluster
```

L'application est servie par l'Ingress sur <http://localhost:8081> (`PORT_HTTP` pour changer de port).
Grafana : `kubectl -n ticketflow port-forward svc/grafana 3001:3000` puis <http://localhost:3001> (tableau de
bord décrit dans [observabilite.md](observabilite.md)).

`scripts/k8s-up.sh` est idempotent : relancé après une modification du code, il reconstruit les
images, les importe dans les nœuds et met à jour la release. Le tag des images (`local-<empreinte>`)
est dérivé de leur **contenu** : sans changement, Helm ne redémarre rien ; après un changement, les
pods sont remplacés progressivement. (Avec un tag fixe comme `dev`, Kubernetes ne verrait aucune
différence dans la spécification et garderait l'ancienne image.)

## Ce que contient le chart

`deploy/helm/ticketflow/` génère, pour l'environnement local :

| Objet | Nombre | Usage |
|---|---|---|
| Deployment | 14 | les 10 services applicatifs (sans état) + Redis, Mailpit, Prometheus, Grafana |
| StatefulSet | 4 | PostgreSQL, RabbitMQ, Kafka, etcd (3 membres) |
| Service | 18 | dont 2 *headless* (inventaire, etcd) |
| HorizontalPodAutoscaler | 2 | gateway, reservation |
| PodDisruptionBudget | 4 | gateway, inventaire, reservation, etcd |
| Ingress | 1 | `/api` → gateway, `/` → frontend (Traefik, fourni par k3s) |
| Job | 1 | `init-bases` : une base et un utilisateur par service |
| Secret / ConfigMap | 1 / 4 | secrets générés ; configuration commune ; provisioning Grafana |
| ServiceAccount, Role, RoleBinding | 2, 1, 1 | Prometheus (découverte des pods) ; notification (S3 sur AWS) |

Les services applicatifs sont décrits une seule fois dans `values.yaml` (`applications:`) et générés par
une boucle (`templates/applications.yaml`) : ajouter un service = ajouter quelques lignes de valeurs.

### Choix par composant

| Composant | Objet | Pourquoi |
|---|---|---|
| Services TicketFlow | Deployment | sans état (cours V.1) : n'importe quel réplica peut traiter n'importe quelle requête |
| PostgreSQL, RabbitMQ, Kafka | StatefulSet + volume | identité réseau stable (`kafka-0.kafka`) et disque qui suit le pod |
| etcd | StatefulSet de 3 membres | consensus Raft : quorum de 2, tolère la perte d'un membre (cours IV) |
| inventaire | Service **headless** | le DNS renvoie l'IP de chaque pod ; le client gRPC (`dns:///inventaire:50051`) répartit en *round robin*. Avec un ClusterIP, une connexion HTTP/2 unique enverrait tout vers un seul pod |
| gateway, reservation | HPA | ce sont eux qui consomment du CPU pendant un rush |
| Bases de données | Job `init-bases` | crée de façon idempotente rôles et bases ; fonctionne aussi bien sur le PostgreSQL du cluster que sur RDS |

Détails notables :

- **etcd** : `podManagementPolicy: Parallel` (les 3 membres doivent démarrer ensemble pour former le
  cluster Raft), `publishNotReadyAddresses` (ils doivent se joindre avant d'être prêts),
  anti-affinité pour placer un membre par nœud. Sur le cluster de test : `etcd-0` sur `agent-1`,
  `etcd-1` sur `server-0`, `etcd-2` sur `agent-0`.
- **Kafka** en mode KRaft (pas de ZooKeeper), adresse annoncée `kafka-0.kafka:9092`.
- **Secrets** : aucun dans le dépôt. Laissés vides dans les valeurs, ils sont **générés** au premier
  `helm install`, puis relus (`lookup`) à chaque mise à jour pour ne pas changer de mot de passe ; le
  Secret porte `helm.sh/resource-policy: keep`. En production, on peut fournir un Secret existant
  (`secrets.existant`).
- Le mot de passe de chaque base est injecté par `secretKeyRef`, puis interpolé par Kubernetes dans
  `DATABASE_URL` (`$(DB_MOT_DE_PASSE)`) : il n'apparaît jamais dans la spécification du pod.

## Sondes : startup, liveness, readiness

| Sonde | Point | Rôle |
|---|---|---|
| startup | `/health` | laisse jusqu'à 120 s au démarrage (connexion à la base, application du schéma) avant que la liveness ne s'applique |
| liveness | `/health` | redémarre un processus bloqué ; ne teste **aucune** dépendance (sinon une panne de PostgreSQL redémarrerait en boucle tous les pods) |
| readiness | `/ready` | retire le pod du Service tant qu'une dépendance **indispensable** manque |

La readiness est **graduée** (`creer_app(verifications=…, informations=…)`) :

- *bloquant* : PostgreSQL pour tous les services qui en ont une ; sans base, le pod ne peut rien faire ;
- *informatif* : RabbitMQ pour inventaire, catalogue, reservation, notification. Les écritures passent
  par l'outbox (cours III.3) : si RabbitMQ tombe, les messages s'accumulent en base et partent à son
  retour. Retirer ces pods du Service transformerait une panne partielle en panne totale.

`/ready` affiche les deux : `{"postgres": "ok", "rabbitmq": "ko: … (non bloquant)"}`.

## Mises à jour sans interruption

- `RollingUpdate` avec `maxSurge: 1, maxUnavailable: 0` : un nouveau pod doit être **prêt** avant
  qu'un ancien ne soit arrêté ; la capacité ne baisse jamais.
- `preStop: sleep 5` : à la suppression d'un pod, Kubernetes le retire des Endpoints **en même temps**
  qu'il envoie le signal d'arrêt. Les 5 s laissent à kube-proxy, Traefik et aux clients gRPC le temps de
  l'oublier ; ensuite seulement uvicorn reçoit SIGTERM et termine les requêtes en cours.
- `checksum/config` en annotation : modifier la ConfigMap déclenche un redéploiement progressif.
- PodDisruptionBudgets : `minAvailable: 1` (gateway, inventaire, reservation) et
  `maxUnavailable: 1` pour etcd, afin qu'une maintenance de nœud (`kubectl drain`) ne casse jamais le
  quorum.

## Autoscaling horizontal (HPA)

```yaml
metrics: cpu, averageUtilization: 60     # % des « requests » déclarées
minReplicas: 2, maxReplicas: 6
behavior:
  scaleUp:   { stabilizationWindowSeconds: 0,   policies: [+2 pods / 15 s] }   # réagir vite
  scaleDown: { stabilizationWindowSeconds: 120, policies: [−1 pod / 60 s] }    # éviter le « yoyo »
```

Deux réplicas minimum : un seul pod serait un point de panne unique, et le PDB `minAvailable: 1`
bloquerait alors toute maintenance.

## Essais réalisés

Cluster k3d `rancher/k3s:v1.31.4-k3s1`, 1 serveur + 2 agents, sur une machine de **4 cœurs** qui exécute
aussi k6. Les chiffres valent pour cette machine ; ce sont les ordres de grandeur et le comportement
qui comptent.

### 1. Saga bout en bout — `make k8s-e2e`

6/6 scénarios réussis (paiement accepté, paiement refusé → compensation, place déjà prise → 409,
`Idempotency-Key`, message empoisonné → DLQ, place libérée revendue).

### 2. Rush — `make k8s-rush`

| | Docker Compose (étape 5) | Kubernetes |
|---|---|---|
| clients / places / durée | 2 000 / 100 / 60 s | 2 000 / 100 / 60 s |
| POST /reservations p95 | 1,04 s | **0,33 s** |
| erreurs HTTP | 0,03 % | 0,04 % (1 requête : l'attente des places dans le `setup`, corrigée depuis) |
| places vendues / doublons | 100 / 0 | **100 / 0 — zéro survente** |

L'écart vient surtout des réplicas : 2 gateway, 2 inventaire et 2 reservation sur Kubernetes contre
un seul de chaque dans Compose, où la gateway saturait un cœur.

### 3. Charge soutenue, autoscaling et mise à jour en pleine charge — `make k8s-charge`

60 clients connectés consultent en boucle le plan des places (gateway → catalogue → inventaire en
gRPC) et leurs réservations (gateway → reservation → PostgreSQL) : montée de 30 s, plateau de 3 min à
100 itérations/s (≈ 200 requêtes/s), descente de 30 s. Pendant le plateau,
`kubectl rollout restart deployment/inventaire deployment/catalogue deployment/reservation`.

| Instant | gateway (CPU / réplicas) | reservation (CPU / réplicas) | Événement |
|---|---|---|---|
| 23:11:08 | 1 % / 2 | 9 % / 2 | début (montée) |
| 23:12:13 | 140 % / 3 | | le HPA ajoute des réplicas |
| 23:12:29 | 136 % / 5 | | |
| 23:12:44 | 98 % / 6 | | maximum atteint |
| 23:12:58 | | | rolling restart de 3 Deployments |
| 23:13:07 | | | les 3 Deployments sont à jour |
| 23:13:14 | | non mesuré / 3 | pods reservation remplacés : pas encore de mesure CPU |

Résultat k6 : **42 217 requêtes, 0 échec**, p95 = 13 ms, malgré l'ajout de 4 pods gateway et le
remplacement de 6 pods applicatifs pendant la charge. Après la charge, les réplicas redescendent d'un
pod par minute jusqu'à 2 (`kubectl get events --field-selector reason=SuccessfulRescale`).

Un premier essai identique avait porté gateway de 2 à 6 réplicas et reservation de 2 à 4.

### 4. Perte d'un membre etcd pendant des réservations

`kubectl delete pod etcd-0` puis immédiatement `make k8s-e2e`. Le StatefulSet recrée `etcd-0` avec son
volume ; il rejoint le cluster en une vingtaine de secondes. Pendant ce temps, le quorum (2/3) est
maintenu et le service inventaire bascule sur un autre membre.

Premier essai : **une** réservation a reçu un 503 après 1,5 s (voir ci-dessous). Après correction,
suppression successive de `etcd-0` puis `etcd-2` pendant deux exécutions de la suite : **12/12
scénarios réussis, aucun 503**. Tous les membres sont sains ensuite (`etcdctl endpoint health --cluster`).

### 5. Redémarrage complet du cluster

`k3d cluster stop` puis `k3d cluster start` : tous les pods redémarrent en même temps, dans le désordre,
et chaque service démarre donc sans ses dépendances (RabbitMQ, PostgreSQL, etcd…). C'est cet essai qui a
révélé les deux derniers défauts ci-dessous. Après correction : **tous les pods sont prêts 50 s après
le redémarrage**, sans aucun redémarrage en boucle, et `make k8s-e2e` passe (6/6).

## Ce que Kubernetes a révélé

**Le délai de connexion du client etcd était plus long que la deadline gRPC de l'appelant.** Après la
suppression d'un pod etcd, son IP disparaît : le SYN ne reçoit plus de réponse (ni acceptation ni
refus). Le client etcd attendait son délai global de 2 s avant de basculer, alors que reservation
abandonne l'appel gRPC à inventaire après 1,5 s → 503 (sans survente : la compensation différée de
l'étape 5 a libéré la place). Dans Docker Compose, un conteneur arrêté répond par un refus immédiat,
d'où un bug invisible jusque-là. Correction : délai de **connexion** séparé de 0,3 s (une connexion
dans le cluster prend quelques millisecondes), délai de lecture inchangé ; test unitaire
`test_noeud_injoignable_bascule_avant_la_deadline_grpc`. Leçon : dans une chaîne d'appels, les délais
internes doivent être plus courts que la deadline de l'appelant (cours V.3, *timeouts*).

**Le premier correctif était trop agressif.** Avec un délai de connexion de 0,3 s, le test
d'intégration « 200 clients sur la même place » échouait : une rafale de 100 connexions simultanées
vers un nœud etcd **sain** dépasse parfois 0,3 s, et avec un seul nœud il n'y a nulle part où basculer.
Version finale : premier passage sur tous les nœuds avec le délai court (bascule rapide), puis second
passage, uniquement sur les nœuds qui ont expiré à la connexion, avec le délai normal
(`test_delai_de_connexion_court_puis_normal_si_aucun_autre_noeud`). Un nœud qui *refuse* la connexion
n'est pas réessayé.

**RabbitMQ refusait de redémarrer : `.erlang.cookie must be accessible by owner only`.** Au remontage
d'un volume, kubelet réapplique `fsGroup` **récursivement** et ajoute les droits du groupe à tous les
fichiers ; Erlang refuse alors son cookie. Invisible au premier démarrage (le cookie est créé après le
montage), le défaut apparaît au premier redémarrage de nœud — sur EKS aussi. Corrections :
`fsGroupChangePolicy: OnRootMismatch` sur tous les pods à volume (kubelet ne repasse plus sur les
fichiers si la racine du volume est déjà correcte ; montage plus rapide en prime), et remise du cookie
en `600` au démarrage de RabbitMQ pour réparer les volumes déjà touchés.

**Un StatefulSet ne remplace pas un pod déjà en échec.** Le correctif déployé, `rabbitmq-0` restait en
`CrashLoopBackOff` sur l'ancienne révision : avec `podManagementPolicy: OrderedReady`, le contrôleur
attend qu'un pod soit prêt avant de le mettre à jour. Il faut supprimer le pod à la main
(`kubectl delete pod rabbitmq-0`) ; c'est le comportement documenté de Kubernetes (*forced rollback*).

**Un service démarré pendant une panne de RabbitMQ redémarrait en boucle.** La readiness graduée
(RabbitMQ « non bloquant ») ne protégeait que les pods déjà démarrés : au démarrage, chaque service
attendait RabbitMQ (jusqu'à ~5 min) avant que uvicorn ne réponde, la sonde de démarrage (120 s) tuait
le conteneur, et ainsi de suite. Un pod créé pendant la panne (scale-up du HPA, nœud perdu) n'aurait
donc jamais servi, alors que l'outbox lui permet d'accepter des réservations sans broker. Correction :
`Bus.lancer()` connecte RabbitMQ **en arrière-plan** (tentatives illimitées avec gigue) puis abonne les
consommateurs ; en attendant, `publier()` échoue proprement et l'outbox garde les messages. Test
unitaire `test_bus_demarre_sans_rabbitmq_et_ne_bloque_pas` ; le scénario `make chaos-rabbitmq`
redémarre désormais reservation **pendant** la panne et vérifie qu'il redevient prêt et accepte des
réservations.

**`kubectl port-forward` et les sondes TCP.** Une connexion TCP ouverte puis fermée sans handshake sur
le port AMQP est réinitialisée par RabbitMQ, ce qui arrête `kubectl port-forward`. `scripts/k8s-e2e.sh`
attend donc les tunnels avec des requêtes HTTP (API de gestion RabbitMQ, Mailpit).

## Sécurité des pods

- Images TicketFlow sans root (`runAsNonRoot`, UID 10001), système de fichiers racine en **lecture
  seule** (un `emptyDir` pour `/tmp`), toutes les *capabilities* retirées, `seccompProfile:
  RuntimeDefault`, `allowPrivilegeEscalation: false`. Le frontend utilise `nginx-unprivileged` (port 8080).
- `enableServiceLinks: false` : pas de variables `KAFKA_PORT=tcp://…` injectées automatiquement, qui
  entreraient en collision avec la configuration des services.
- Prometheus n'a qu'un **Role** limité au namespace (lecture des pods), pas de ClusterRole.
- En local, `imagePullPolicy: Never` : les images sont importées dans les nœuds, jamais téléchargées
  d'un registre.

## Limites connues

- PostgreSQL, RabbitMQ, Kafka et Redis ont **un seul réplica** dans le cluster : c'est un choix de
  coût pour une démonstration. Sur AWS, PostgreSQL est remplacé par RDS (managé) ; un RabbitMQ à
  3 nœuds (quorum queues) et Kafka à 3 brokers seraient l'étape suivante.
- Les volumes `local-path` de k3d sont liés à un nœud : arrêter le nœud qui porte PostgreSQL
  arrête l'application. Sur EKS, un volume EBS est lié à une zone de disponibilité.
- Le HPA ne suit que le CPU. Une métrique applicative (longueur de file, latence p95) via un adaptateur
  de métriques serait plus fine pour reservation.
- Pas de NetworkPolicies : tous les pods du namespace peuvent se joindre.

## Dépannage

| Symptôme | Cause / remède |
|---|---|
| `port is already allocated` à la création du cluster | `PORT_HTTP=8082 make k8s-up` |
| pods `ErrImageNeverPull` | images non importées : relancer `make k8s-up` |
| Docker derrière un proxy d'entreprise | `BUILD_ARGS="--build-arg HTTPS_PROXY=…"` et `K3D_OPTIONS="-e HTTPS_PROXY=…@all"` |
| `kafka-0` redémarre (OOMKilled) | Docker Desktop : allouer plus de mémoire à Docker (6 Go conseillés) |
