#!/bin/bash
set -e

if [ -z "$POSTGRES_ADDR" ]; then
  export POSTGRES_ADDR="${DATABASES_HOST:-postgres}"
fi

# Python instead of netcat: the hardened base image has no nc
postgres_ready() {
  python -c "import socket, sys; socket.create_connection((sys.argv[1], 5432), timeout=2).close()" "$POSTGRES_ADDR" 2> /dev/null
}

while ! postgres_ready; do
  echo "Waiting for Postgres server at '$POSTGRES_ADDR' to accept connections on port 5432..."
  sleep 1s
done

# The static files are collected in the image. When STATIC_ROOT is a volume
# shared with the web server, refresh it with this version's files (the volume
# must be writable by the app user, uid 1000).
if ! python manage.py collectstatic --noinput -v 0; then
  echo "WARNING: could not update the static files in '$STATIC_ROOT'," \
       "make it writable by uid $(id -u)." >&2
fi

if [ "x$DJANGO_MIGRATE" = 'xyes' ]; then
  python manage.py migrate --noinput
fi

case $1 in
  manage)
    shift
    exec python manage.py "$@"
    ;;
  run)
    exec gunicorn bdr_registry.wsgi:application \
      --name bdr_registry \
      --bind 0.0.0.0:$BDR_REG_PORT \
      --workers 3 \
      --worker-tmp-dir /dev/shm \
      --access-logfile - \
      --access-logformat '%(h)s %(l)s %(u)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s "%(a)s"' \
      --error-logfile -
    ;;
  *)
    exec "$@"
    ;;
esac
