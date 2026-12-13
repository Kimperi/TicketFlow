# Déroulé de la démonstration (soutenance)

Durée visée : **15 minutes** de démonstration, puis les questions. Tout se fait en local avec Docker
Compose ; les parties Kubernetes et AWS sont facultatives selon le temps et la machine.

## Avant la soutenance

| Quand | Action | Vérification |
|---|---|---|
| la veille | `make up && make seed`, puis `make e2e` | 6 tests réussis |
| la veille | `make rush` une fois (images k6 téléchargées, système « chaud ») | `RÉSULTAT : ZÉRO SURVENTE ✔` |
| 15 min avant | `make up` (si arrêté) et `make seed` | <http://localhost:3000> affiche « Match MAS – WAC » |
| 15 min avant | ouvrir les onglets ci-dessous, Grafana sur « Last 15 minutes » | le tableau de bord se rafraîchit toutes les 5 s |
| *(option AWS)* 40 min avant | `make aws-up` | adresse publique affichée à la fin ; **`make aws-down` juste après la soutenance** |

Onglets à préparer :

1. l'application : <http://localhost:3000> ;
2. Grafana : <http://localhost:3001> ;
3. Mailpit : <http://localhost:8025> ;
4. la console RabbitMQ : <http://localhost:15672> (`ticketflow` / `ticketflow`), onglet *Queues* ;
5. deux terminaux à la racine du dépôt.

Plan B si une commande échoue en direct : les résultats mesurés et les captures sont dans
[resilience.md](resilience.md), [kubernetes.md](kubernetes.md) et [observabilite.md](observabilite.md).

## 1. Le problème et l'architecture (2 min)

- La règle : *une place n'est jamais vendue deux fois*, même avec 2 000 clients pour 100 places et
  des pannes.
- Le schéma du [README](../README.md#architecture) : 9 services, une base par service, REST à
  l'extérieur, gRPC vers l'inventaire, RabbitMQ pour la saga, Kafka pour le journal.
- Les deux choix CAP : catalogue **AP** (un prix vieux de 30 s n'est pas grave), inventaire **CP**
  (en cas de doute, on refuse).

## 2. Parcours d'un client (3 min)

Dans l'application :

1. *Connexion* → onglet *Inscription* (par exemple `ali+accepte@test.ma` : `+accepte` force le paiement
   accepté par la banque simulée ; `+refus` force le refus).
2. Ouvrir « Match MAS – WAC » : plan des places en couleur.
3. Cliquer une place libre → réponse **202** : la réservation est *en attente de paiement*, la place
   passe en « bloquée » avec un compte à rebours.
4. Quelques instants plus tard : *confirmée*. *Mes billets* → télécharger le **PDF** (QR code signé).
5. Mailpit : l'e-mail avec le billet en pièce jointe.

À dire : le POST ne fait que *bloquer* la place et enregistrer la réservation ; le paiement, la
confirmation et l'e-mail sont **asynchrones** (saga orchestrée, outbox, RabbitMQ). Recommencer avec
un compte `+refus` : la réservation est *annulée* et la place redevient libre (**compensation**).

## 3. Le rush : 2 000 clients, 100 places (4 min)

Terminal 1 :

```bash
make rush
```

Pendant les 60 s, sur Grafana :

- « Débit gateway » et « Réponses de la gateway par code » : 202, **409** (place déjà prise),
  **429** (limitation de débit) ;
- « Verrous etcd » (`occupe`) et « Doublons évités » qui montent ;
- puis la rangée *Saga* : `reservation.creee` → `paiement.*` → `reservation.confirmee`.

À la fin, la vérification lit directement les bases :

```
places vendues ≤ capacité                                    ✔  100 / 100
aucune place confirmée pour deux réservations                ✔  doublons : aucun
RÉSULTAT : ZÉRO SURVENTE ✔
```

À dire : deux lignes de défense ([inventaire.md](inventaire.md)) — le **verrou etcd** (exclusion
mutuelle entre réplicas) et l'**UPDATE conditionnel avec jeton de clôture** (un détenteur de verrou
expiré ne peut plus écrire). Plus de 100 réservations sont acceptées : les paiements refusés ont
libéré leur place, revendue ensuite.

## 4. Pannes en direct (4 min)

Choisir deux scénarios selon le temps ; chacun s'explique seul et conclut par ✔ ou ✘.

| Commande | Ce qu'on montre | Où regarder |
|---|---|---|
| `make chaos-etcd` | 1 membre etcd sur 3 arrêté : tout continue (quorum 2/3). 2 membres arrêtés : l'inventaire **refuse** de bloquer (choix CP) mais le plan reste lisible. Retour des membres : reprise sans intervention | terminal ; Grafana « Membres etcd » (vert → orange → rouge → vert) |
| `make chaos-inventaire` | inventaire arrêté : le catalogue répond avec la dernière version en cache (**repli**), le **disjoncteur** de la gateway s'ouvre (503 immédiats), puis se referme au retour | Grafana « Disjoncteurs » (fermé → ouvert → semi-ouvert → fermé) |
| `make chaos-paiement` | tous les réplicas de paiement tués : les messages **attendent dans la file**, rien n'est perdu ; traitement au redémarrage | console RabbitMQ : `paiement.reservations` monte puis redescend |
| `make chaos-rabbitmq` | broker arrêté : les réservations sont **toujours acceptées** (outbox), puis publiées au retour du broker | terminal |

## 5. Kafka : rejouer l'histoire (1 min)

Se connecter en admin (`admin@ticketflow.ma` / `admin123`) → *Tableau de bord* : statistiques en
direct (Server-Sent Events). Carte « Relire le journal Kafka » → **Rejouer** : les compteurs repartent de zéro et
se reconstruisent en relisant Kafka depuis l'offset 0 — impossible avec RabbitMQ, où un message lu
est supprimé.

## 6. Kubernetes et cloud (1 à 3 min, facultatif)

Si le cluster k3d est démarré (`make k8s-up`, à faire avant la soutenance) :

```bash
kubectl -n ticketflow get pods -o wide        # réplicas répartis sur les nœuds
kubectl -n ticketflow get hpa -w              # terminal 1
make k8s-charge                               # terminal 2 : gateway passe de 2 à 6 réplicas
kubectl -n ticketflow delete pod etcd-0       # élection Raft visible dans Grafana
```

AWS : montrer `deploy/terraform/` (VPC sans NAT, EKS, RDS, S3, ECR, OIDC), le workflow
`.github/workflows/deploy.yml` (aucune clé AWS : jeton OIDC échangé contre un rôle de 1 h) et le
budget ([cout-aws.md](cout-aws.md) : ≈ 0,32 $/h, alertes à 5 $ et 10 $). Si `make aws-up` a été lancé,
refaire le parcours client sur l'adresse publique du Load Balancer, puis **`make aws-down`**.

## Questions probables

| Question | Réponse courte |
|---|---|
| Pourquoi etcd et pas un verrou Redis ? | Redis (même Redlock) ne fournit pas de jeton monotone fiable ni de consensus : une pause du client peut faire coexister deux détenteurs. etcd est répliqué par Raft (linéarisable) et sa révision sert de **jeton de clôture**. |
| Le verrou suffit-il ? | Non : un verrou expire (pause GC, partition). C'est l'UPDATE conditionnel qui garantit la règle, avec le jeton qui rejette l'écrivain en retard. Les tests d'intégration le montrent. |
| Pourquoi une saga et pas une transaction distribuée (2PC) ? | 2PC bloque les trois bases et dépend d'un coordinateur ; une saga enchaîne des transactions locales et **compense** en cas d'échec. On accepte une cohérence à terme (*en attente de paiement*). |
| Et si le paiement est accepté après l'expiration du blocage ? | reservation ne peut plus vendre la place : elle annule et publie `paiement.rembourser` (compensation). Vérifié par `make verifier` : aucun client débité pour une réservation annulée. |
| « Exactement une fois » ? | Non garanti par le réseau : livraison **au moins une fois** + consommateurs **idempotents** (`messages_traites`, `Idempotency-Key`, `message_id`) = effet unique. |
| Pourquoi RabbitMQ **et** Kafka ? | RabbitMQ pour les **tâches** (une commande, un traitement, puis suppression) ; Kafka pour le **journal** (conservé, relisible, plusieurs lecteurs indépendants). |
| Que se passe-t-il si etcd perd le quorum ? | L'inventaire refuse les blocages (CP) : indisponibilité partielle plutôt que survente. La lecture du plan reste possible (catalogue AP). |
| Pourquoi pas de NAT Gateway sur AWS ? | ≈ 35 $/mois de plus pour une démo ; nœuds en sous-réseau public sans port entrant ouvert, RDS privé. Choix documenté dans [cout-aws.md](cout-aws.md). |
| Limites ? | Voir [rapport.md](rapport.md#6-limites-et-perspectives) : traces distribuées, RDS mono-zone, disjoncteur par instance, mesures sur une seule machine. |
