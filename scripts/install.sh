#!/usr/bin/env bash
# Install this component; installation does not start collection or model jobs.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
exec python3 -B "$script_dir/bootstrap.py" "$@"
