#!/usr/bin/env bash
set -eu
if [[ $# != 1 || -z "$1" ]]; then
    echo "Usage: $0 DEVICE" >&2
    exit 2
fi
exec python3 -E -s "$(dirname "$0")/../napi_control.py" restore "$1"
