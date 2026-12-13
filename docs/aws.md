# TicketFlow sur AWS (EKS) — Terraform et GitHub Actions

Le même chart Helm qu'en local (`deploy/helm/ticketflow`) est déployé sur Amazon EKS, avec
`values-aws.yaml`. L'infrastructure est décrite en Terraform (`deploy/terraform/`) ; le déploiement
continu passe par GitHub Actions **sans aucune clé AWS stockée** (OIDC).

> **Coût : ≈ 0,32 $/h tant que l'infrastructure existe** (détail et garde-fous :
> [cout-aws.md](cout-aws.md)). Toujours terminer par `make aws-down`.

## Architecture

```
                         Internet
                            │ HTTP
                 ┌──────────▼───────────┐
                 │ Network Load Balancer│  (créé par Kubernetes pour Traefik)
                 └──────────┬───────────┘
 VPC 10.20.0.0/16           │
 ┌──────────────────────────┼───────────────────────────────────────────────┐
 │  sous-réseau public A    │             sous-réseau public B (2 zones)     │
 │  ┌───────────────────────▼──────────────────────────────────────────┐    │
 │  │ EKS 1.36 : 3 nœuds t3.medium (AL2023)                             │    │
 │  │  Traefik ─▶ gateway ─▶ auth, catalogue, reservation, …           │    │
 │  │  inventaire ─ etcd ×3 (1 par nœud) · RabbitMQ · Kafka · Redis    │    │
 │  │  Prometheus · Grafana · Mailpit      volumes : EBS gp3 (CSI)      │    │
 │  └───────┬───────────────────────────────────────────┬─────────────┘    │
 │          │ 5432 (groupe de sécurité du cluster)       │ Pod Identity      │
 │   ┌──────▼──────────┐                                 │                   │
 │   │ RDS PostgreSQL  │ privé, TLS obligatoire           │                   │
 │   │ 6 bases         │                                 │                   │
 │   └─────────────────┘                                 │                   │
 └───────────────────────────────────────────────────────┼───────────────────┘
        ECR (images) ◀── GitHub Actions (OIDC)            ▼
                                                   S3 (billets PDF, privé)
```

| Fichier Terraform | Contenu |
|---|---|
| `reseau.tf` | VPC, 2 sous-réseaux publics (2 zones), Internet Gateway — **pas de NAT** (coût) |
| `eks.tf` | cluster EKS (accès par *access entries*, `upgrade_policy = STANDARD`), groupe de nœuds géré, add-ons (CNI, kube-proxy, CoreDNS, agent Pod Identity, pilote EBS) |
| `rds.tf` | PostgreSQL 16 `db.t4g.micro` privé, chiffré ; groupe de sécurité : port 5432 depuis le cluster uniquement |
| `s3.tf` | bucket des billets privé (accès public bloqué, chiffré, expiration 30 j) + rôle IAM du service notification associé par **EKS Pod Identity** |
| `ecr.tf` | un dépôt par service, tags immuables, analyse à l'envoi, 5 images conservées |
| `github.tf` | fournisseur OIDC GitHub + rôle de déploiement (ECR, EKS) limité au dépôt et à l'environnement `aws` |
| `budget.tf` | alertes AWS Budgets à 5 $ et 10 $ (réel) et 10 $ (prévision) |

Versions figées : Terraform ≥ 1.9 (testé avec 1.17.3), provider AWS **6.75.0**, random **3.9.1**.
Kubernetes **1.36** (en support standard ; 1.34 en est sorti le 2 décembre 2026).

### Différences avec le déploiement local

| | k3d (local) | EKS (AWS) |
|---|---|---|
| PostgreSQL | StatefulSet dans le cluster | **RDS** managé (`postgres.interne: false`, `?sslmode=require`) |
| Billets PDF | volume persistant | **S3** (`STOCKAGE=s3`), URL pré-signées de 5 min |
| Identifiants AWS du pod notification | — | **Pod Identity** : aucune clé, rôle IAM temporaire |
| Volumes | `local-path` | EBS gp3 (StorageClass `gp3`, `deploy/aws/stockage-gp3.yaml`) |
| Ingress | Traefik fourni par k3s | Traefik (chart Helm) derrière un NLB |
| Images | importées dans les nœuds | ECR, tag = SHA du commit |
| HPA | max 6 | max 4 (17 pods au plus par nœud t3.medium) |
| Secrets | générés par le chart | idem, sauf le mot de passe RDS (généré par Terraform) |

Le Job `init-bases` crée les 6 bases et leurs rôles dans RDS exactement comme dans le PostgreSQL
local : c'est pour cela qu'il est idempotent et n'utilise que du SQL standard.

## Déployer

Prérequis : un compte AWS, AWS CLI v2 configurée (`aws configure` ou `aws sso login`) avec des droits
d'administration, Terraform ≥ 1.9, kubectl, Helm ≥ 3.16, Docker, git, curl, Python 3.

```bash
cp deploy/terraform/terraform.tfvars.example deploy/terraform/terraform.tfvars
# éditer : email_alertes (obligatoire), acces_api_cidrs (votre IP /32), github_depot (facultatif)
make aws-plan     # aperçu : ce que Terraform va créer (ne crée rien)
make aws-up       # Terraform demande « yes » avant de créer ; ~20 min au total
```

`scripts/aws-up.sh` enchaîne :

1. `terraform apply` (plan affiché, confirmation demandée) ;
2. `aws eks update-kubeconfig` (contexte `ticketflow-aws`) ;
3. StorageClass gp3, metrics-server (nécessaire au HPA), Traefik (charts figés, versions surchargeables
   par `TRAEFIK_VERSION` et `METRICS_SERVER_VERSION`) ;
4. construction des images en `linux/amd64` et envoi dans ECR (tag = SHA du commit, plus un horodatage
   si l'arbre de travail est modifié, car les tags ECR sont immuables) ;
5. `helm upgrade --install` avec les sorties Terraform (hôte RDS, bucket, registre) ; le mot de passe
   RDS passe par un fichier temporaire en mode 600, jamais sur la ligne de commande ;
6. ConfigMap `ticketflow-infra` (relue par la CI), données de démonstration, adresse publique.

Ensuite, les mêmes commandes qu'en local fonctionnent avec `GATEWAY=http://<adresse du NLB>`, par
exemple le rush :

```bash
docker run --rm -i -e GATEWAY=http://<adresse> -e VUS=2000 -e PLACES=100 -e DUREE=60s \
  -v "$PWD/tests/load:/scripts" grafana/k6:0.55.0 run /scripts/rush.js
```

## Supprimer

```bash
make aws-down
```

L'ordre compte : le Load Balancer et les volumes EBS sont créés **par Kubernetes**, Terraform ne les
connaît pas. Les laisser bloquerait la suppression du VPC (le Load Balancer occupe les sous-réseaux) et
continuerait d'être facturé. Le script supprime donc le namespace (PVC → volumes EBS), désinstalle
Traefik (→ NLB), attend leur disparition, lance `terraform destroy` (confirmation demandée), puis liste
les ressources restantes portant `Project=ticketflow` et les volumes EBS orphelins.

## Déploiement continu (GitHub Actions)

| Workflow | Déclencheur | Rôle |
|---|---|---|
| `.github/workflows/ci.yml` | push, pull request | ruff + tests unitaires ; `helm lint` et rendu local/AWS ; `terraform fmt` + `validate` ; pile Compose complète : saga bout en bout + rush réduit avec vérification « zéro survente » |
| `.github/workflows/deploy.yml` | manuel, ou chaque push sur `main` si `DEPLOIEMENT_CONTINU=true` | images → ECR (tag = SHA), `helm upgrade --atomic` (retour automatique à la version précédente si les pods ne deviennent pas prêts), test de fumée |

**Aucune clé AWS dans GitHub.** Le workflow demande à GitHub un jeton OIDC signé
(`permissions: id-token: write`) et l'échange auprès d'AWS STS contre des identifiants valables 1 h
du rôle `ticketflow-github-deploiement`. La politique de confiance de ce rôle exige :

- l'audience `sts.amazonaws.com` ;
- le sujet `repo:<propriétaire>/<dépôt>:environment:aws` : un fork, une autre branche ou un workflow
  sans l'environnement `aws` ne peut pas l'assumer. Des règles de protection de l'environnement
  (approbation manuelle) s'appliquent donc aussi au déploiement.

Permissions du rôle (moindre privilège) : pousser dans les 10 dépôts ECR du projet, `DescribeCluster`,
et dans Kubernetes la politique `AmazonEKSAdminPolicy` **limitée au namespace `ticketflow`**.

Mise en place, une fois :

1. `github_depot = "propriétaire/dépôt"` dans `terraform.tfvars`, puis `make aws-up` ;
2. dans GitHub, *Settings → Secrets and variables → Actions → Variables* :
   `AWS_ROLE_ARN` (sortie `role_github`), `AWS_REGION=eu-west-3`, et facultativement
   `DEPLOIEMENT_CONTINU=true` ;
3. lancer *Actions → Déploiement AWS → Run workflow*.

Les actions tierces sont épinglées par SHA de commit (un tag peut être déplacé vers du code
malveillant) ; Helm, Terraform et Python ont des versions figées.

## Sécurité

| Mesure | Où |
|---|---|
| Aucun secret dans le dépôt, les images ou Terraform en clair : secrets générés par Helm, mot de passe RDS généré par Terraform (état local, ignoré par git) | `secrets.yaml`, `rds.tf`, `.gitignore` |
| CI sans clé AWS (OIDC, identifiants de 1 h, dépôt + environnement imposés) | `github.tf`, `deploy.yml` |
| Accès S3 sans clé (Pod Identity), limité à `PutObject`/`GetObject` sous `billets/` | `s3.tf` |
| RDS sans IP publique, joignable seulement depuis le groupe de sécurité du cluster, TLS imposé | `rds.tf` |
| Bucket privé (Block Public Access, ACL désactivées), chiffré | `s3.tf` |
| API Kubernetes restreignable à une IP (`acces_api_cidrs`) | `eks.tf` |
| Images analysées à l'envoi, tags immuables | `ecr.tf` |
| Pods sans root, système de fichiers en lecture seule, capabilities retirées | chart Helm |

## Ce qui a été vérifié, et ce qui ne l'a pas été

Vérifié dans ce dépôt, sans compte AWS :

- `terraform fmt` et `terraform validate` (provider AWS 6.75.0) ;
- `helm lint` et rendu du chart avec `values-aws.yaml` ; garde-fous : le rendu échoue explicitement
  si le tag d'image, l'hôte RDS ou le bucket S3 manque ;
- la syntaxe des scripts et des workflows.

**Pas encore exécuté** : `terraform apply` et le déploiement réel sur EKS, qui demandent un compte AWS
et engagent des frais. Points à surveiller au premier `make aws-up` :

- versions des add-ons EKS : Terraform prend la version par défaut pour Kubernetes 1.36 ;
- versions des charts Traefik et metrics-server : celles figées ici datent de fin 2024, à mettre à jour
  (`helm search repo … --versions`) ;
- délai de propagation DNS du NLB (le script attend jusqu'à 10 min).
