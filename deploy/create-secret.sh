#!/usr/bin/env bash
# Creates the Kubernetes secret from the values in .env (SPOTIFY_*, NTFY_URL).
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -f .env ]] || { echo ".env not found" >&2; exit 1; }
kubectl get namespace hitparade >/dev/null 2>&1 || kubectl apply -f deploy/namespace.yaml
kubectl -n hitparade create secret generic hitparade-env --from-env-file=.env \
  --dry-run=client -o yaml | kubectl apply -f -
echo "secret hitparade-env updated"
