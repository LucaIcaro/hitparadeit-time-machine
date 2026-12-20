#!/usr/bin/env bash
# Sign in to Spotify from inside the cluster (first time, then about every six months).
# Usage: deploy/login.sh <image reference printed by deploy.sh>
set -euo pipefail
image=${1:?usage: deploy/login.sh ghcr.io/...@sha256:...}
kubectl -n hitparade delete pod login --ignore-not-found
kubectl -n hitparade run login --rm -i --tty --restart=Never --image="$image" \
  --labels=app=hitparade --overrides='{
  "spec": {
    "automountServiceAccountToken": false,
    "securityContext": {"runAsNonRoot": true, "runAsUser": 10001, "runAsGroup": 10001,
                         "seccompProfile": {"type": "RuntimeDefault"}},
    "containers": [{
      "name": "login", "image": "'"$image"'", "args": ["login", "--manual"],
      "stdin": true, "tty": true,
      "envFrom": [{"secretRef": {"name": "hitparade-env"}}],
      "securityContext": {"allowPrivilegeEscalation": false, "readOnlyRootFilesystem": true,
                           "capabilities": {"drop": ["ALL"]}},
      "volumeMounts": [{"name": "data", "mountPath": "/data"}]
    }],
    "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "data"}}]
  }
}'
