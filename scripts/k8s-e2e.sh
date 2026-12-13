#!/usr/bin/env bash
# Scénarios bout en bout de la saga contre le cluster Kubernetes (make k8s-up).
#
# La gateway est jointe par l'Ingress ; RabbitMQ et Mailpit, internes au cluster, par des
# port-forwards sur des ports locaux qui n'entrent pas en conflit avec la pile Docker Compose.
# Le mot de passe RabbitMQ est GÉNÉRÉ à l'installation : on le lit dans le Secret.
set -euo pipefail
cd "$(dirname "$0")/.."

NAMESPACE=${NAMESPACE:-ticketflow}
PORT_HTTP=${PORT_HTTP:-8081}
PYTHON=${PYTHON:-python3}

command -v curl >/dev/null || { echo "Outil manquant : curl"; exit 1; }

mdp=$(kubectl -n "$NAMESPACE" get secret ticketflow-secrets -o jsonpath='{.data.rabbitmq}' | base64 -d)

kubectl -n "$NAMESPACE" port-forward svc/rabbitmq 25672:5672 35672:15672 >/dev/null &
pf_rabbitmq=$!
kubectl -n "$NAMESPACE" port-forward svc/mailpit 28025:8025 >/dev/null &
pf_mailpit=$!
trap 'kill $pf_rabbitmq $pf_mailpit 2>/dev/null || true' EXIT

# Attendre les tunnels par des requêtes HTTP propres : une connexion TCP brute ouverte puis
# fermée sur le port AMQP est réinitialisée par RabbitMQ, ce qui arrête « kubectl port-forward ».
for _ in $(seq 1 30); do
  if curl -s -o /dev/null http://localhost:35672/ && curl -s -o /dev/null http://localhost:28025/; then break; fi
  sleep 0.5
done

cd tests/e2e
GATEWAY="http://localhost:$PORT_HTTP" \
RABBITMQ_URL="amqp://ticketflow:$mdp@localhost:25672/" \
RABBITMQ_API="http://localhost:35672" \
MAILPIT="http://localhost:28025" \
  "$PYTHON" -m pytest -q -p no:cacheprovider -o addopts="" .
