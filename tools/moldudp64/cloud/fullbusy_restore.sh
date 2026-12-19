#!/usr/bin/env bash
set -eu
exec python3 "$(dirname "$0")/../napi_control.py" restore "${1:?Specify the dedicated network device}"
