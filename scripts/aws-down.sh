#!/usr/bin/env bash
# Suppression COMPLÈTE de TicketFlow sur AWS, dans le bon ordre :
#   1. l'application et ses volumes EBS (créés par Kubernetes, inconnus de Terraform) ;
#   2. Traefik, donc le Load Balancer (créé par Kubernetes : il bloquerait la suppression du VPC) ;
#   3. `terraform destroy` (confirmation demandée) ;
#   4. vérification qu'il ne reste aucune ressource facturable portant le tag Project=ticketflow.
set -euo pipefail
cd "$(dirname "$0")/.."

NAMESPACE=ticketflow
CONTEXTE=ticketflow-aws
TF="terraform -chdir=deploy/terraform"

etape() { printf '\n\033[1;34m▶ %s\033[0m\n' "$*"; }

REGION=$($TF output -raw region 2>/dev/null || echo eu-west-3)
CLUSTER=$($TF output -raw cluster 2>/dev/null || echo ticketflow)

if aws eks describe-cluster --region "$REGION" --name "$CLUSTER" >/dev/null 2>&1; then
  aws eks update-kubeconfig --region "$REGION" --name "$CLUSTER" --alias "$CONTEXTE" >/dev/null
  K="kubectl --context $CONTEXTE"

  etape "Application TicketFlow et volumes EBS"
  helm --kube-context "$CONTEXTE" uninstall ticketflow -n "$NAMESPACE" --wait 2>/dev/null || true
  # Supprimer le namespace supprime les PVC des StatefulSets, donc les volumes EBS (reclaimPolicy: Delete).
  $K delete namespace "$NAMESPACE" --ignore-not-found --wait --timeout=10m
  for _ in $(seq 1 60); do   # attendre que le pilote EBS ait supprimé les volumes
    [ -z "$($K get pv -o name 2>/dev/null)" ] && break
    sleep 5
  done

  etape "Traefik et son Load Balancer"
  helm --kube-context "$CONTEXTE" uninstall traefik -n traefik --wait 2>/dev/null || true
  for _ in $(seq 1 60); do
    restants=$(aws resourcegroupstaggingapi get-resources --region "$REGION" \
      --resource-type-filters elasticloadbalancing:loadbalancer \
      --tag-filters "Key=kubernetes.io/cluster/$CLUSTER" --query 'length(ResourceTagMappingList)' --output text)
    [ "$restants" = 0 ] && break
    echo "  Load Balancer en cours de suppression…"
    sleep 10
  done
  helm --kube-context "$CONTEXTE" uninstall metrics-server -n kube-system 2>/dev/null || true
else
  echo "Cluster $CLUSTER introuvable : on passe directement à Terraform."
fi

etape "Terraform destroy (confirmation demandée)"
$TF destroy

etape "Vérification : ressources restantes"
# L'API de tags peut encore lister quelques minutes des ressources tout juste supprimées.
aws resourcegroupstaggingapi get-resources --region "$REGION" --tag-filters Key=Project,Values=ticketflow \
  --query 'ResourceTagMappingList[].ResourceARN' --output table
volumes=$(aws ec2 describe-volumes --region "$REGION" \
  --filters "Name=tag:kubernetes.io/created-for/pvc/namespace,Values=$NAMESPACE" --query 'Volumes[].VolumeId' --output text)
if [ -n "$volumes" ]; then
  echo "⚠ Volumes EBS orphelins (facturés) : $volumes"
  echo "  Suppression : aws ec2 delete-volume --region $REGION --volume-id <id>"
else
  echo "✔ Aucun volume EBS orphelin."
fi
kubectl config delete-context "$CONTEXTE" >/dev/null 2>&1 || true
echo "Vérifiez aussi la console AWS Billing dans les prochaines heures."
