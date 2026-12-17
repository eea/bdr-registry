#!/bin/sh
# Start the image the way production runs it (non-root, read-only root
# filesystem, Postgres, migrations, static files volume, gunicorn) and check
# that it serves.
#
# Usage: test/smoke.sh <image>
#
# No bind mounts: on Jenkins the agent runs in a container, so its workspace
# does not exist for the Docker daemon. Requests are made from inside the app
# container, so no port is published on the host.
set -eu

IMAGE="$1"
POSTGRES_IMAGE="${POSTGRES_IMAGE:-postgres:16-alpine}"
NAME="${SMOKE_NAME:-bdr-registry-smoke-$$}"
NET="$NAME-net"
DB="$NAME-db"
APP="$NAME-app"
STATIC="$NAME-static"

cleanup() {
  docker rm -f -v "$APP" "$DB" > /dev/null 2>&1 || true
  docker volume rm "$STATIC" > /dev/null 2>&1 || true
  docker network rm "$NET" > /dev/null 2>&1 || true
}
fail() {
  echo "SMOKE TEST FAILED: $1" >&2
  echo "----- app logs -----" >&2
  docker logs "$APP" >&2 2>&1 || true
  exit 1
}
trap cleanup EXIT

docker network create "$NET" > /dev/null
# Hosts are short network aliases: the container names hold the Jenkins build tag
# and can be longer than a DNS label (63 characters), which does not resolve.
docker run -d --name "$DB" --network "$NET" --network-alias db \
  -e POSTGRES_USER=bdr -e POSTGRES_PASSWORD=bdr -e POSTGRES_DB=bdr_registry \
  "$POSTGRES_IMAGE" > /dev/null

# A new named volume is filled from the image, like the static files volume
# shared with Apache in production.
docker run -d --name "$APP" --network "$NET" \
  --read-only --tmpfs /tmp \
  -v "$STATIC:/bdrreg/static" \
  -e SECRET_KEY="smoke-test-$$" \
  -e DATABASES_ENGINE=django.db.backends.postgresql \
  -e DATABASES_HOST=db -e DATABASES_NAME=bdr_registry \
  -e DATABASES_USER=bdr -e DATABASES_PASSWORD=bdr \
  -e DJANGO_MIGRATE=yes \
  "$IMAGE" > /dev/null

# The image's HEALTHCHECK calls /healthz; wait for it.
echo "Waiting for $APP to become healthy..."
status=""
for _ in $(seq 120); do
  status=$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$APP")
  case "$status" in
    "running healthy") break ;;
    exited* | dead* | *unhealthy) fail "container is '$status'" ;;
  esac
  sleep 2
done
[ "$status" = "running healthy" ] || fail "not healthy after 4 minutes ('$status')"

[ "$(docker exec "$APP" id -u)" != "0" ] || fail "the app runs as root"
docker exec "$APP" sh -c 'touch /bdrreg/bdr-registry/x' 2> /dev/null \
  && fail "the application directory is writable"
docker exec "$APP" test -f /bdrreg/static/admin/css/base.css \
  || fail "the static files were not collected"
docker logs "$APP" 2>&1 | grep -q "WARNING: could not update the static files" \
  && fail "the static files volume could not be updated"

# expected status code, path
docker exec -i "$APP" python - << 'EOF_PY' || fail "HTTP checks"
import sys
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


opener = urllib.request.build_opener(NoRedirect)

CHECKS = [
    (200, "/healthz"),
    (200, "/ping/"),  # reads from Postgres
    (200, "/"),
    (200, "/accounts/login/"),
    (200, "/self_register/"),
    (200, "/password_set/request/"),
    (302, "/organisation/all/"),  # API without a key
    (403, "/management/companies/"),  # helpdesk pages need a login
    (404, "/company/add/"),  # removed legacy form
]

failed = False
for expected, path in CHECKS:
    try:
        status = opener.open("http://127.0.0.1:8080" + path, timeout=30).status
    except urllib.error.HTTPError as e:
        status = e.code
    ok = status == expected
    failed = failed or not ok
    print(f"{'ok  ' if ok else 'FAIL'} {path} -> {status} (expected {expected})")
sys.exit(1 if failed else 0)
EOF_PY

echo "Smoke test passed"
