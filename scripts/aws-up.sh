#!/usr/bin/env bash
# Déploiement de TicketFlow sur AWS : Terraform → EKS → images ECR → chart Helm.
#
#   cp deploy/terraform/terraform.tfvars.example deploy/terraform/terraform.tfvars   # puis l'éditer
#   make aws-up
#
# Terraform affiche le plan et DEMANDE CONFIRMATION avant de créer quoi que ce soit.
# Coût : environ 0,32 $/h tant que l'infrastructure existe (docs/cout-aws.md).
# Toujours terminer par `make aws-down`.
#
# Prérequis : aws (CLI v2, identifiants configurés), terraform ≥ 1.9, kubectl, helm ≥ 3.16,
# docker, git, curl, python3.
set -euo pipefail
cd "$(dirname "$0")/.."

NAMESPACE=ticketflow
CHART=deploy/helm/ticketflow
TF="terraform -chdir=deploy/terraform"
CONTEXTE=ticketflow-aws
# Charts tiers figés (vérifier les dernières versions : helm search repo traefik/traefik --versions).
TRAEFIK_VERSION=${TRAEFIK_VERSION:-33.2.1}
METRICS_SERVER_VERSION=${METRICS_SERVER_VERSION:-3.12.2}

etape() { printf '\n\033[1;34m▶ %s\033[0m\n' "$*"; }

for outil in aws terraform kubectl helm docker git curl python3; do
  command -v "$outil" >/dev/null || { echo "Outil manquant : $outil (voir docs/aws.md)"; exit 1; }
done
if [ ! -f deploy/terraform/terraform.tfvars ]; then
  echo "Créez deploy/terraform/terraform.tfvars à partir de terraform.tfvars.example (au moins email_alertes)."
  exit 1
fi

etape "Compte AWS utilisé"
aws sts get-caller-identity --query '{Compte: Account, Identite: Arn}' --output table

etape "Terraform : plan puis création (confirmation demandée)"
$TF init -input=false >/dev/null
$TF apply   # affiche le plan et attend « yes »

sortie() { $TF output -raw "$1"; }
REGION=$(sortie region)
CLUSTER=$(sortie cluster)
REGISTRE=$(sortie registre_ecr)
RDS_HOTE=$(sortie rds_hote)
BUCKET=$(sortie bucket_billets)
ROLE_GITHUB=$(sortie role_github)

etape "Accès kubectl au cluster $CLUSTER"
aws eks update-kubeconfig --region "$REGION" --name "$CLUSTER" --alias "$CONTEXTE" >/dev/null
kubectl config use-context "$CONTEXTE" >/dev/null
kubectl get nodes -o wide

etape "Socle du cluster : stockage gp3, metrics-server (HPA), Traefik (Ingress)"
kubectl apply -f deploy/aws/stockage-gp3.yaml
helm upgrade --install metrics-server metrics-server --repo https://kubernetes-sigs.github.io/metrics-server/ \
  --version "$METRICS_SERVER_VERSION" -n kube-system --wait
helm upgrade --install traefik traefik --repo https://traefik.github.io/charts \
  --version "$TRAEFIK_VERSION" -n traefik --create-namespace -f deploy/aws/traefik.yaml --wait

etape "Images : construction et envoi vers ECR"
# Tag = SHA du commit ; si l'arbre de travail a des modifications, on ajoute un horodatage
# (les tags ECR sont immuables : un même tag ne peut pas désigner deux contenus).
TAG=$(git rev-parse --short=12 HEAD)
if [ -n "$(git status --porcelain)" ]; then TAG="$TAG-$(date +%Y%m%d%H%M%S)"; fi
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${REGISTRE%/}"
bash scripts/pousser-images.sh "$REGISTRE" "$TAG"

etape "Chart Helm TicketFlow (tag $TAG)"
# Le mot de passe RDS passe par un fichier temporaire (jamais sur la ligne de commande,
# visible dans la liste des processus). Les autres secrets sont générés par le chart.
secrets=$(mktemp)
trap 'rm -f "$secrets"' EXIT
chmod 600 "$secrets"
printf 'secrets:\n  postgresAdmin: "%s"\n' "$($TF output -raw rds_mot_de_passe)" > "$secrets"
helm upgrade --install ticketflow "$CHART" -n "$NAMESPACE" --create-namespace \
  -f "$CHART/values-aws.yaml" -f "$secrets" \
  --set image.registre="$REGISTRE" --set image.tag="$TAG" \
  --set postgres.hote="$RDS_HOTE" \
  --set applications.notification.env.S3_BUCKET="$BUCKET" \
  --set applications.notification.env.AWS_REGION="$REGION" \
  --wait --timeout 15m
kubectl -n "$NAMESPACE" get pods -o wide

etape "Adresse publique (Network Load Balancer)"
HOTE=""
for _ in $(seq 1 60); do
  HOTE=$(kubectl -n traefik get svc traefik -o jsonpath='{.status.loadBalancer.ingress[0].hostname}' 2>/dev/null || true)
  [ -n "$HOTE" ] && break
  sleep 5
done
[ -n "$HOTE" ] || { echo "Le Load Balancer n'a pas d'adresse : kubectl -n traefik describe svc traefik"; exit 1; }
echo "Attente de la propagation DNS de $HOTE (quelques minutes)…"
for _ in $(seq 1 60); do
  curl -sf -o /dev/null "http://$HOTE/api/evenements" && break
  sleep 10
done

# Configuration de l'infrastructure, relue par le workflow GitHub Actions « deploy ».
kubectl -n "$NAMESPACE" create configmap ticketflow-infra \
  --from-literal=region="$REGION" --from-literal=registre="$REGISTRE" \
  --from-literal=rds_hote="$RDS_HOTE" --from-literal=bucket="$BUCKET" --from-literal=url="http://$HOTE" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

etape "Données de démonstration"
python3 scripts/seed.py --gateway "http://$HOTE"

cat <<FIN

TicketFlow tourne sur AWS :
  Application     http://$HOTE
  Grafana         kubectl -n $NAMESPACE port-forward svc/grafana 3001:3000   → http://localhost:3001
  Autoscaling     kubectl -n $NAMESPACE get hpa -w
  Test de charge  GATEWAY=http://$HOTE … (voir docs/aws.md)
FIN
if [ -n "$ROLE_GITHUB" ]; then
  cat <<FIN
  GitHub Actions  variables du dépôt : AWS_ROLE_ARN=$ROLE_GITHUB  AWS_REGION=$REGION
FIN
fi
printf '\n\033[1;33m⚠ Coût : environ 0,32 $/h tant que l’infrastructure existe. Terminer par : make aws-down\033[0m\n'
