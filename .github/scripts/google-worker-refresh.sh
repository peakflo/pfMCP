#!/usr/bin/env bash
# Refresh the pfMCP container inside the private Google worker after a pfMCP
# deploy, but only when the deploy changed code that container runs.
#
#   decide    writes refresh=true|false to $GITHUB_OUTPUT
#   dispatch  starts workflow-builder's "Deploy private Google worker" with
#             component=pfmcp and waits for it to finish
#
# The base for "changed" is the last successful push run of this workflow, so
# a cancelled or failed run is retried by the next deploy.
set -euo pipefail

WORKER_REPO=peakflo/workflow-builder
WORKER_WORKFLOW=deploy-google-worker.yml

decide() {
  local refresh base
  if [[ "$GITHUB_EVENT_NAME" != push ]]; then
    echo "Manual deploy: refreshing the worker."
    refresh=true
  else
    base=$(gh run list -R "$GITHUB_REPOSITORY" --workflow "$DEPLOY_WORKFLOW" \
      --branch "$GITHUB_REF_NAME" --event push --status success -L 1 \
      --json headSha -q '.[0].headSha // ""')
    if [[ -z "$base" ]] || ! git merge-base --is-ancestor "$base" HEAD; then
      echo "No earlier successful deploy on this branch: refreshing the worker."
      refresh=true
    else
      echo "Changes since $base:"
      git diff --name-only "$base" HEAD
      refresh=$(git diff --name-only "$base" HEAD |
        python3 .github/scripts/google_worker_changed.py)
    fi
  fi
  echo "refresh=$refresh"
  echo "refresh=$refresh" >> "$GITHUB_OUTPUT"
}

dispatch() {
  if [[ -z "${GH_TOKEN:-}" ]]; then
    echo "::error::Set the GOOGLE_WORKER_DISPATCH_TOKEN secret (Actions read and write on $WORKER_REPO), or run Deploy private Google worker with component pfmcp by hand."
    exit 1
  fi
  local since id args=(-f component=pfmcp)
  [[ "$WORKER_REF" == production ]] && args+=(-f confirm_production=true)
  since=$(date -u -d '-30 seconds' +%Y-%m-%dT%H:%M:%SZ)
  gh workflow run "$WORKER_WORKFLOW" -R "$WORKER_REPO" --ref "$WORKER_REF" "${args[@]}"
  id=
  for _ in $(seq 36); do
    sleep 5
    id=$(gh run list -R "$WORKER_REPO" --workflow "$WORKER_WORKFLOW" \
      --branch "$WORKER_REF" --event workflow_dispatch -L 20 \
      --json databaseId,createdAt \
      -q "[.[] | select(.createdAt >= \"$since\")] | last | .databaseId // \"\"")
    [[ -n "$id" ]] && break
  done
  if [[ -z "$id" ]]; then
    echo "::error::The worker refresh was requested but its run did not appear in $WORKER_REPO."
    exit 1
  fi
  echo "Watching https://github.com/$WORKER_REPO/actions/runs/$id"
  gh run watch "$id" -R "$WORKER_REPO" --exit-status --interval 15
}

"$@"
