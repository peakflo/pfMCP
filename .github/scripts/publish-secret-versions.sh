#!/usr/bin/env bash
set +x
set -euo pipefail

nango=pf-mcp-nango-secret-key
broker=pf-mcp-credential-broker-secret
key_pattern="($nango|$broker)"
if [[ $PUBLISH_SECRET_KEYS != all && ! $PUBLISH_SECRET_KEYS =~ ^$key_pattern(,$key_pattern)*$ ]]; then
  printf '%s\n' 'Invalid publish_secret_keys: use all or comma-separated secret IDs from the allowlist.' >&2
  exit 1
fi

for id in "$nango" "$broker"; do
  [[ $PUBLISH_SECRET_KEYS == all || ,$PUBLISH_SECRET_KEYS, == *,"$id",* ]] || continue
  case $id in
    "$nango") value=$NANGO_SECRET_KEY ;;
    "$broker") value=$PF_MCP_CREDENTIAL_BROKER_SECRET ;;
  esac
  [[ -n $value ]] || continue
  printf '%s' "$value" | gcloud secrets versions add "$id" --project="$GCP_PROJECT" --data-file=-
done
