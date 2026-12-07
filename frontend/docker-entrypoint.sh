#!/bin/sh
set -eu

load_generated_env() {
  if [ ! -f /config/ananta-market-stack.env ]; then
    return
  fi

  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      ""|\#*) continue ;;
    esac
    key="${line%%=*}"
    value="${line#*=}"
    current="$(printenv "$key" 2>/dev/null || true)"
    if [ -z "$current" ]; then
      export "$key=$value"
    fi
  done < /config/ananta-market-stack.env
}

load_generated_env
if [ -r /identity/backend-secret ]; then
  ANANTA_BACKEND_IDENTITY_SECRET="$(cat /identity/backend-secret)"
  export ANANTA_BACKEND_IDENTITY_SECRET
fi

mkdir -p "$(dirname "${AUTH_DATABASE_PATH:-/data/app.db}")"

exec "$@"
