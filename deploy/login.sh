#!/usr/bin/env bash
# Sign in from inside the cluster (Spotify: again about every six months; YouTube: once).
# Usage: deploy/login.sh <image reference printed by deploy.sh> [spotify|youtube]
# The pod is built from the deployed CronJob, so it has exactly the same restrictions.
set -euo pipefail
image=${1:?usage: deploy/login.sh ghcr.io/...@sha256:... [spotify|youtube]}
service=${2:-spotify}
tty=false; [[ -t 0 ]] && tty=true  # a terminal if there is one, a pipe otherwise
overrides=$(kubectl -n hitparade get cronjob weekly-update -o json | jq -c --arg image "$image" --argjson tty "$tty" --arg service "$service" '
  {spec: (.spec.jobTemplate.spec.template.spec
          | .containers[0] |= (.image = $image | .args = ["login", "--manual", "--service", $service]
                               | .stdin = true | .tty = $tty))}')
kubectl -n hitparade delete pod login --ignore-not-found
kubectl -n hitparade run login --rm -i "--tty=$tty" --restart=Never --image="$image" \
  --labels=app=hitparade --overrides="$overrides"
