#!/usr/bin/env bash
# Construit les images des services et les pousse dans ECR.
# Usage : scripts/pousser-images.sh <registre/> <tag>
#   ex.   scripts/pousser-images.sh 123456789012.dkr.ecr.eu-west-3.amazonaws.com/ 3f2a9c1b7d4e
# Utilisé par scripts/aws-up.sh et par le workflow GitHub Actions « deploy ».
# Prérequis : `docker login` sur le registre déjà fait.
set -euo pipefail
cd "$(dirname "$0")/.."

REGISTRE=${1:?registre ECR attendu, avec le / final}
TAG=${2:?tag attendu}
SERVICES="gateway auth catalogue inventaire reservation paiement notification pont-kafka analytics frontend"

for service in $SERVICES; do
  image="${REGISTRE}ticketflow/${service}:${TAG}"
  # Tags immuables dans ECR : une image déjà poussée avec ce tag ne peut pas changer.
  if aws ecr describe-images --repository-name "ticketflow/$service" --image-ids imageTag="$TAG" >/dev/null 2>&1; then
    echo "✔ $image (déjà présente)"
    continue
  fi
  if [ "$service" = frontend ]; then
    contexte=frontend; dockerfile=frontend/Dockerfile
  else
    contexte=.; dockerfile=services/$service/Dockerfile
  fi
  # Les nœuds EKS sont en x86_64 : on construit pour cette plateforme, même depuis un Mac ARM.
  docker build --platform linux/amd64 -f "$dockerfile" -t "$image" "$contexte"
  docker push "$image"
  echo "✔ $image"
done
