# Coût du déploiement AWS

TicketFlow sur AWS est une **démonstration** : l'infrastructure est créée avant la présentation
(`make aws-up`, ~20 min) et détruite juste après (`make aws-down`). On paie à l'heure, pas au mois.

## Ce qui est facturé (région Paris, eu-west-3)

Prix publics à la demande relevés en décembre 2026 (hors taxes, en dollars). Ils évoluent : vérifier
avec l'[AWS Pricing Calculator](https://calculator.aws/) avant une démonstration.

| Ressource | Quantité | Prix unitaire | Par heure |
|---|---|---|---|
| Plan de contrôle EKS (support standard) | 1 | 0,10 $/h | 0,100 $ |
| Nœuds EC2 t3.medium (2 vCPU, 4 Gio) | 3 | 0,0472 $/h | 0,142 $ |
| RDS PostgreSQL db.t4g.micro, mono-zone | 1 | 0,018 $/h | 0,018 $ |
| Network Load Balancer (Traefik) | 1 | ≈ 0,025 $/h + trafic | ≈ 0,025 $ |
| Adresses IPv4 publiques (3 nœuds + 2 pour le NLB) | 5 | 0,005 $/h | 0,025 $ |
| Volumes EBS gp3 (3 × 20 Go de nœuds + ~6 Go de PVC) et stockage RDS 20 Go | ~86 Go | ≈ 0,09–0,13 $/Go/mois | ≈ 0,012 $ |
| ECR (≤ 5 images par service), S3 (billets), AWS Budgets | — | quelques centimes par mois | ≈ 0 |
| **Total** | | | **≈ 0,32 $/h** |

| Durée | Coût approximatif |
|---|---|
| Répétition de 2 h | ≈ 0,65 $ |
| Démonstration de 4 h (création et destruction comprises) | ≈ 1,30 $ |
| Une journée oubliée | ≈ 7,70 $ |
| **Un mois oublié** | **≈ 235 $** |

La dernière ligne explique tout le reste de ce document.

## Choix faits pour réduire la facture

| Choix | Économie | Contrepartie assumée |
|---|---|---|
| Pas de NAT Gateway (sous-réseaux publics) | ≈ 0,05 $/h + 0,05 $/Go, soit > 35 $/mois | nœuds avec IP publique (aucun port entrant ouvert) |
| RDS mono-zone `db.t4g.micro` | moitié prix d'un Multi-AZ | pas de bascule automatique si la zone tombe |
| Une seule instance RDS pour les 6 bases | 5 instances de moins | isolement logique (bases et rôles séparés), pas physique |
| Pas de journaux du plan de contrôle EKS | ingestion CloudWatch | diagnostic du plan de contrôle limité |
| `upgrade_policy = STANDARD` sur EKS | évite le support étendu (0,60 $/h au lieu de 0,10 $/h) | mise à jour automatique en fin de support |
| Cycle de vie ECR (5 images) et S3 (30 jours) | stockage qui ne grossit pas | historique court |
| NLB plutôt qu'Application Load Balancer + contrôleur | un composant de moins | pas de règles HTTP au niveau AWS (Traefik s'en charge) |
| Option `capacite_noeuds = "SPOT"` | ≈ 0,09 $/h (nœuds ≈ 0,015 $/h au lieu de 0,047 $/h) | AWS peut reprendre un nœud avec 2 min de préavis — bonne démonstration de résilience, mais risque en pleine soutenance |

## Garde-fous

1. **AWS Budgets** (`budget.tf`) : e-mail dès 5 $ dépensés dans le mois, puis à 10 $, et dès que la
   prévision dépasse 10 $. Un budget **alerte** mais n'arrête rien.
2. **`make aws-down`** supprime dans l'ordre l'application et ses volumes EBS, le Load Balancer (créé
   par Kubernetes, donc inconnu de Terraform), puis `terraform destroy`, et liste enfin les ressources
   qui porteraient encore le tag `Project=ticketflow`.
3. **Tags** : toutes les ressources Terraform portent `Project=ticketflow` (`default_tags`), les volumes
   EBS (StorageClass) et le Load Balancer (annotation Traefik) aussi. Après activation du tag dans
   *Billing → Cost allocation tags*, Cost Explorer affiche le coût exact du projet.

## Offre gratuite

Les comptes AWS créés depuis juillet 2025 reçoivent des crédits (jusqu'à 200 $) au lieu de l'ancienne
offre gratuite de 12 mois : une démonstration de quelques heures est alors couverte. Certains services
peuvent exiger de passer du plan gratuit au plan payant ; vérifier les conditions du compte utilisé
avant la démonstration.
