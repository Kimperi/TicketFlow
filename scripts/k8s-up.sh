#!/usr/bin/env bash
# Kubernetes local : cluster k3d (1 serveur + 2 agents) + chart Helm TicketFlow.
#
# Prérequis : docker, k3d ≥ 5.7, kubectl, helm ≥ 3.16, python3.
# Variables utiles :
#   PORT_HTTP=8081            port local de l'Ingress (http://localhost:8081)
#   K3D_OPTIONS="…"           options k3d supplémentaires (ex. proxy d'entreprise : -e HTTPS_PROXY=…@all)
#   BUILD_ARGS="…"            arguments de « docker compose build »
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=${CLUSTER:-ticketflow}
NAMESPACE=${NAMESPACE:-ticketflow}
K3S_IMAGE=${K3S_IMAGE:-rancher/k3s:v1.31.4-k3s1}
PORT_HTTP=${PORT_HTTP:-8081}
K3D_PORT=${K3D_PORT:-"${PORT_HTTP}:80@loadbalancer"}
CHART=deploy/helm/ticketflow
COMPOSE="docker compose -f deploy/compose/docker-compose.yml"

etape() { printf '\n\033[1;34m▶ %s\033[0m\n' "$*"; }

for outil in docker k3d kubectl helm python3; do
  command -v "$outil" >/dev/null || { echo "Outil manquant : $outil (voir README, section Kubernetes)"; exit 1; }
done

etape "Cluster k3d « $CLUSTER » ($K3S_IMAGE, 1 serveur + 2 agents)"
if k3d cluster get "$CLUSTER" >/dev/null 2>&1; then
  echo "Le cluster existe déjà : on le réutilise."
  kubectl --context "k3d-$CLUSTER" get nodes >/dev/null 2>&1 || k3d cluster start "$CLUSTER"
else
  # shellcheck disable=SC2086  # K3D_OPTIONS contient plusieurs options
  k3d cluster create "$CLUSTER" --image "$K3S_IMAGE" --agents 2 -p "$K3D_PORT" --wait --timeout 300s ${K3D_OPTIONS:-}
fi
kubectl config use-context "k3d-$CLUSTER" >/dev/null

etape "Construction des images applicatives"
# shellcheck disable=SC2086
$COMPOSE build ${BUILD_ARGS:-}

etape "Import des images dans les nœuds (aucun registre nécessaire)"
# Tag dérivé du CONTENU des images : code inchangé → même tag → Helm ne redémarre rien ;
# code modifié → nouveau tag → mise à jour progressive (avec un tag fixe « dev », Kubernetes
# ne verrait aucun changement et garderait l'ancienne image).
images_dev=$($COMPOSE config --images | grep '^ticketflow/' | sort -u)
# shellcheck disable=SC2086
# sha256sum (Linux) ou shasum (macOS)
empreinte() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi; }
TAG="local-$(docker image inspect -f '{{.Id}}' $images_dev | empreinte | cut -c1-10)"
images=""
for image in $images_dev; do
  docker tag "$image" "${image%:*}:$TAG"
  images="$images ${image%:*}:$TAG"
done
echo "Tag des images : $TAG"
# Images d'infrastructure du chart : importées si elles sont déjà présentes localement
# (démarrage plus rapide, fonctionne hors ligne) ; sinon k3s les téléchargera.
for image in $(helm template t "$CHART" -f "$CHART/values-local.yaml" \
                 | sed -n 's/^ *image: *"\{0,1\}\([^"]*\)"\{0,1\} *$/\1/p' | grep -v '^ticketflow/' | sort -u); do
  if docker image inspect "$image" >/dev/null 2>&1; then images="$images $image"; fi
done
# Équivalent de « k3d image import », limité à la plateforme des nœuds : avec le magasin
# d'images containerd de Docker, une image multi-plateforme ne contient localement que
# la plateforme téléchargée.
plateforme=$(docker version -f '{{.Server.Os}}/{{.Server.Arch}}')
for noeud in $(docker ps --filter "label=k3d.cluster=$CLUSTER" --filter "label=k3d.role=server" --format '{{.Names}}') \
             $(docker ps --filter "label=k3d.cluster=$CLUSTER" --filter "label=k3d.role=agent" --format '{{.Names}}'); do
  echo "→ $noeud"
  # shellcheck disable=SC2086
  docker save --platform "$plateforme" $images \
    | docker exec -i "$noeud" ctr -n k8s.io images import --platform "$plateforme" - | grep -c unpacking \
    | xargs printf '  %s image(s) importée(s)\n'
done

etape "Installation du chart Helm (namespace $NAMESPACE)"
helm upgrade --install ticketflow "$CHART" -n "$NAMESPACE" --create-namespace \
  -f "$CHART/values-local.yaml" --set image.tag="$TAG" --wait --timeout 10m
kubectl -n "$NAMESPACE" get pods -o wide

etape "Données de démonstration"
python3 scripts/seed.py --gateway "http://localhost:$PORT_HTTP"

cat <<FIN

TicketFlow tourne sur Kubernetes :
  Application     http://localhost:$PORT_HTTP
  Grafana         kubectl -n $NAMESPACE port-forward svc/grafana 3001:3000   → http://localhost:3001
  Autoscaling     kubectl -n $NAMESPACE get hpa -w
  Test de charge  make k8s-rush
  Suppression     make k8s-down
FIN
