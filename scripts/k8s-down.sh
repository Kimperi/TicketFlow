#!/usr/bin/env bash
# Supprime le cluster k3d (et donc toutes ses données).
set -euo pipefail
k3d cluster delete "${CLUSTER:-ticketflow}"
