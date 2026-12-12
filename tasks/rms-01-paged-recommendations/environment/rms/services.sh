#!/bin/bash
# Local PostgreSQL 15 and Redis for the image.
# usage: services.sh start|stop|status
#   start   start whichever is not running, wait until both answer (at most 60 x 0.5 s); silent on success
#   stop    stop both and wait until they are down
#   status  print the state of each; exit 0 only if both are up
set -euo pipefail

LOG=/tmp/rms-services.log

pg_up()    { pg_isready -h localhost -q; }
redis_up() { redis-cli ping >/dev/null 2>&1; }

wait_for() {  # wait_for <want: up|down>
  local want=$1 i
  for i in $(seq 1 60); do
    if [ "$want" = up ]; then
      pg_up && redis_up && return 0
    else
      ! pg_up && ! redis_up && return 0
    fi
    sleep 0.5
  done
  return 1
}

case "${1:-}" in
  start)
    pg_up || pg_ctlcluster 15 main start >>"$LOG" 2>&1 || true
    redis_up || redis-server --daemonize yes --save '' --appendonly no >>"$LOG" 2>&1 || true
    if ! wait_for up; then
      echo "services: PostgreSQL or Redis did not start within 30 s" >&2
      "$0" status >&2 || true
      tail -n 50 "$LOG" /var/log/postgresql/postgresql-15-main.log >&2 2>/dev/null || true
      exit 1
    fi
    ;;
  stop)
    if pg_up; then pg_ctlcluster 15 main stop >>"$LOG" 2>&1; fi
    if redis_up; then redis-cli shutdown nosave >>"$LOG" 2>&1 || true; fi
    if ! wait_for down; then
      echo "services: PostgreSQL or Redis did not stop within 30 s" >&2
      exit 1
    fi
    ;;
  status)
    rc=0
    if pg_up; then echo "postgres up"; else echo "postgres down"; rc=1; fi
    if redis_up; then echo "redis up"; else echo "redis down"; rc=1; fi
    exit $rc
    ;;
  *)
    echo "usage: services.sh start|stop|status" >&2
    exit 2
    ;;
esac
