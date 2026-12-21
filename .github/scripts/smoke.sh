#!/usr/bin/env bash
set -euo pipefail

image=${1:?image required}
# shellcheck disable=SC2329 # Invoked by the EXIT trap.
cleanup_smoke() {
  if [[ -n "${container:-}" ]]; then
    docker logs "$container" 2>&1 |
      sed -E 's/^(Initial administrator: ).*/\1[redacted]/' || true
    docker rm -fv "$container" >/dev/null || true
  fi
}
trap 'cleanup_smoke' EXIT
container=$(docker run --detach --publish 127.0.0.1::8080 \
  --volume /opt/stardrive/app_data \
  --env STARDRIVE_APP_DEFAULT_LANGUAGE=en-US \
  --env STARDRIVE_APP_SECRET="$(openssl rand -hex 32)" "$image")
url="http://$(docker port "$container" 8080/tcp)"
for _ in {1..30}; do
  if health=$(curl --fail --silent --max-time 4 "$url/api/healthz") &&
     python3 -c "import json,sys; assert json.load(sys.stdin)['data']['status'] == 'ok'" <<<"$health" &&
     docker exec "$container" test -f /opt/stardrive/app_data/db/local.db &&
     curl --fail --silent --max-time 4 --output /dev/null "$url/login/"; then
    exit 0
  fi
  sleep 2
done
exit 1
