#!/usr/bin/env bash
# Génère les stubs Python gRPC dans libs/commun/commun/rpc (cours III.2 : stubs générés depuis l'IDL).
# Le fichier est placé dans un arbre commun/rpc/ pour que les imports générés soient
# « from commun.rpc import inventaire_pb2 » (et non un import absolu cassé).
set -euo pipefail
RACINE="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/commun/rpc"
cp "$RACINE/proto/inventaire.proto" "$TMP/commun/rpc/"
PYTHON="${PYTHON:-python3}"
"$PYTHON" -m grpc_tools.protoc -I "$TMP" \
  --python_out="$RACINE/libs/commun" \
  --pyi_out="$RACINE/libs/commun" \
  --grpc_python_out="$RACINE/libs/commun" \
  "$TMP/commun/rpc/inventaire.proto"
echo "Stubs générés dans libs/commun/commun/rpc/"
