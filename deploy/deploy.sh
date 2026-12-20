#!/usr/bin/env bash
# Install a released version:  deploy/deploy.sh v0.1.0   (rollback: the same, older version)
# It refuses an image whose signed build provenance does not verify.
set -euo pipefail
VERSION=${1:?usage: deploy/deploy.sh vX.Y.Z}
REPO=${HITPARADE_REPO:-LucaIcaro/hitparadeit-time-machine}
cd "$(dirname "$0")/.."

image=$(gh release download "$VERSION" --repo "$REPO" --pattern image-digest.txt --output -)
[[ $image =~ ^ghcr\.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$ ]] || { echo "unexpected image reference: $image" >&2; exit 1; }
echo "verifying $image"
gh attestation verify "oci://$image" --repo "$REPO"

kubectl apply -f deploy/namespace.yaml
kubectl apply -f deploy/storage.yaml -f deploy/networkpolicy.yaml
kubectl -n hitparade get secret hitparade-env >/dev/null 2>&1 || { echo "run deploy/create-secret.sh first" >&2; exit 1; }
sed "s|IMAGE_PLACEHOLDER|$image|" deploy/cronjob.yaml | kubectl apply -f -
echo "deployed $VERSION"
