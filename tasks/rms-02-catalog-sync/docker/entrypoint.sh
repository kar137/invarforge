#!/bin/bash
# Start PostgreSQL and Redis on localhost if they are not already running, then run the command.
# Prints nothing on success.
set -euo pipefail
/opt/rms/services.sh start
exec "$@"
