# TicketFlow – commandes du projet. `make help` pour la liste.
COMPOSE    := docker compose -f deploy/compose/docker-compose.yml
PYTHON     ?= python3
BUILD_ARGS ?=
GATEWAY    ?= http://localhost:8080
# k6 tourne dans un conteneur relié au réseau Docker de sa cible (pile Compose ou cluster k3d), et
# non en « --network host » : avec Docker Desktop (Windows, macOS), ce mode n'atteint pas les ports
# publiés sur la machine. Pour k3d, la cible est le nœud serveur : Traefik (ServiceLB de k3s) écoute sur
# le port 80 de chaque nœud.
K6_IMAGE   := grafana/k6:0.55.0
K6_GATEWAY ?= http://gateway:8000
SERVICES   := gateway auth catalogue inventaire reservation paiement notification pont-kafka analytics
INFRA      := postgres redis rabbitmq etcd1 etcd2 etcd3 kafka mailpit toxiproxy

.PHONY: help up up-infra down clean build logs ps seed proto lint test test-integration e2e rush verifier \
        chaos-paiement chaos-inventaire chaos-latence chaos-etcd chaos-rabbitmq chaos k8s-up k8s-down k8s-e2e k8s-rush k8s-charge \
        aws-plan aws-up aws-down

help: ## Affiche cette aide
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# ------------------------------------------------------------------ Docker Compose
build: ## Construit toutes les images
	$(COMPOSE) build $(BUILD_ARGS)

up: build ## Construit et démarre toute la pile
	$(COMPOSE) up -d --wait
	@echo "\n  Frontend   http://localhost:3000\n  Gateway    $(GATEWAY)/api/evenements\n  RabbitMQ   http://localhost:15672 (ticketflow/ticketflow)\n  Mailpit    http://localhost:8025\n  Grafana    http://localhost:3001\n  Prometheus http://localhost:9090\n"

up-infra: ## Démarre seulement l'infrastructure (pour les tests d'intégration)
	$(COMPOSE) up -d --wait $(INFRA)

down: ## Arrête la pile (garde les données)
	$(COMPOSE) down

clean: ## Arrête la pile et SUPPRIME les données (volumes)
	$(COMPOSE) down -v --remove-orphans

logs: ## Suit les logs (ex. make logs S=reservation)
	$(COMPOSE) logs -f --tail=100 $(S)

ps: ## État des conteneurs
	$(COMPOSE) ps

seed: ## Crée l'admin et l'événement « Match MAS – WAC » (100 places)
	$(PYTHON) scripts/seed.py --gateway $(GATEWAY)

# ------------------------------------------------------------------ Développement
proto: ## Régénère les stubs gRPC depuis proto/inventaire.proto
	PYTHON=$(PYTHON) scripts/gen_proto.sh

lint: ## Analyse statique (ruff)
	$(PYTHON) -m ruff check libs services tests scripts

test: ## Tests unitaires (sans infrastructure)
	$(PYTHON) -m pytest -q libs/commun/tests
	@for s in $(SERVICES); do \
	  if ls services/$$s/tests/test_*.py >/dev/null 2>&1; then \
	    echo "== $$s"; (cd services/$$s && $(PYTHON) -m pytest -q -p no:cacheprovider tests) || exit 1; \
	  fi; done

test-integration: ## Tests d'intégration contre PostgreSQL + etcd réels (nécessite `make up-infra`)
	cd services/inventaire && TF_INTEGRATION=1 $(PYTHON) -m pytest -q -p no:cacheprovider tests/integration

e2e: ## Scénarios bout en bout de la saga (nécessite `make up`)
	cd tests/e2e && $(PYTHON) -m pytest -q -p no:cacheprovider -o addopts="" .

# ------------------------------------------------------------------ Charge et chaos
rush: ## Test de charge k6 : 2 000 utilisateurs sur 60 s, 100 places, puis vérification
	@docker run --rm -i --network ticketflow_ticketflow -e GATEWAY=$(K6_GATEWAY) -e VUS=$${VUS:-2000} \
	  -e PLACES=$${PLACES:-100} -e DUREE=$${DUREE:-60s} -v "$(CURDIR)/tests/load:/scripts" $(K6_IMAGE) \
	  run /scripts/rush.js; \
	  code=$$?; $(MAKE) --no-print-directory verifier && exit $$code

verifier: ## Vérifie en base : zéro survente, aucune incohérence
	$(PYTHON) tests/load/verifier_survente.py

chaos-paiement: ## Chaos : tue tous les réplicas de paiement pendant 20 s (files durables)
	python3 scripts/chaos/tuer_paiement.py

chaos-inventaire: ## Chaos : coupe l'inventaire (repli du catalogue, disjoncteur)
	python3 scripts/chaos/couper_inventaire.py

chaos-latence: ## Chaos : latence réseau vers l'inventaire (deadlines gRPC, compensation)
	python3 scripts/chaos/latence_inventaire.py

chaos-etcd: ## Chaos : arrête 1 puis 2 nœuds etcd sur 3 (quorum Raft, choix CP)
	python3 scripts/chaos/etcd_pannes.py

chaos-rabbitmq: ## Chaos : arrête RabbitMQ pendant des réservations (pattern outbox)
	python3 scripts/chaos/couper_rabbitmq.py

chaos: chaos-paiement chaos-inventaire chaos-latence chaos-etcd chaos-rabbitmq ## Tous les scénarios de chaos

# ------------------------------------------------------------------ Kubernetes local (k3d)
k8s-up: ## Crée le cluster k3d, importe les images et installe le chart Helm
	bash scripts/k8s-up.sh

k8s-down: ## Supprime le cluster k3d
	bash scripts/k8s-down.sh

k8s-charge: ## Charge soutenue (plusieurs minutes) pour voir le HPA agir : kubectl -n ticketflow get hpa -w
	@k3d=k3d-$${CLUSTER:-ticketflow}; docker run --rm -i --network $$k3d -e GATEWAY=http://$$k3d-server-0 \
	  -e DEBIT=$${DEBIT:-100} -e PLATEAU=$${PLATEAU:-3m} -v "$(CURDIR)/tests/load:/scripts" $(K6_IMAGE) \
	  run /scripts/soutenue.js

k8s-e2e: ## Scénarios bout en bout contre le cluster k3d (port-forwards automatiques)
	@PYTHON=$(PYTHON) bash scripts/k8s-e2e.sh

k8s-rush: ## Test de charge k6 contre le cluster k3d (observer : kubectl -n ticketflow get hpa -w)
	@k3d=k3d-$${CLUSTER:-ticketflow}; docker run --rm -i --network $$k3d -e GATEWAY=http://$$k3d-server-0 \
	  -e VUS=$${VUS:-2000} -e PLACES=$${PLACES:-100} -e DUREE=$${DUREE:-60s} -v "$(CURDIR)/tests/load:/scripts" \
	  $(K6_IMAGE) run /scripts/rush.js; code=$$?; $(PYTHON) tests/load/verifier_survente.py --kubernetes \
	  && exit $$code

# ------------------------------------------------------------------ AWS (payant : voir docs/cout-aws.md)
aws-plan: ## Aperçu Terraform de l'infrastructure AWS (ne crée rien)
	terraform -chdir=deploy/terraform init -input=false >/dev/null && terraform -chdir=deploy/terraform plan

aws-up: ## Crée l'infrastructure AWS (confirmation demandée) et déploie TicketFlow sur EKS
	bash scripts/aws-up.sh

aws-down: ## Supprime TOUT sur AWS (application, Load Balancer, volumes, puis terraform destroy)
	bash scripts/aws-down.sh
