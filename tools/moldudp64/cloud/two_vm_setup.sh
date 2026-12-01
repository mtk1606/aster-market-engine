#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
role=${1:-}
receiver_ip=${2:-}
sender_ip=${3:-}
scenario=${4:-clean}
case "$role:$scenario" in
    setup:clean|receiver:clean|receiver:faults|sender:clean|sender:faults) ;;
    *) echo "Usage: $0 setup | {receiver|sender} RECEIVER_IP SENDER_IP [clean|faults]" >&2; exit 2 ;;
esac
if [[ "$role" != setup ]]; then
    python3 - "$receiver_ip" "$sender_ip" <<'PY'
import ipaddress
import sys

receiver, sender = map(ipaddress.IPv4Address, sys.argv[1:])
if receiver == sender or not all(ip.is_private and not ip.is_unspecified for ip in (receiver, sender)):
    sys.exit("Use distinct private IPv4 addresses for receiver and sender.")
PY
fi

if [[ "$role" == setup ]]; then
    . /etc/os-release
    case "$ID" in
        ubuntu)
            sudo apt-get update
            sudo apt-get install -y build-essential cmake python3 git curl iproute2
            ;;
        amzn)
            sudo dnf install -y gcc-c++ make cmake python3 git curl-minimal iproute
            ;;
        *) echo "Use Ubuntu 24.04 or Amazon Linux 2023 for setup." >&2; exit 2 ;;
    esac
    cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release
    cmake --build build-release --parallel 2
    ctest --test-dir build-release --output-on-failure
    exit
fi

binary=./build-release/aster-replay
if [[ ! -x "$binary" ]]; then
    echo "Run $0 setup on this host first." >&2
    exit 2
fi

report_dir=results/moldudp64
mkdir -p "$report_dir"
work_dir=$(mktemp -d)
trap 'rm -rf -- "$work_dir"' EXIT
original="$work_dir/original.itch"
recovered="$work_dir/recovered.itch"
PYTHONPATH=tools/moldudp64 python3 - "$original" <<'PY'
from pathlib import Path
import sys

from demo import sample

Path(sys.argv[1]).write_bytes(sample())
PY
address=$sender_ip
[[ "$role" != receiver ]] || address=$receiver_ip
instance_type=unavailable
if [[ "$address" != 127.* ]]; then
    metadata=http://169.254.169.254/latest
    token=$(curl -fsS --noproxy '*' --max-time 2 -X PUT \
        -H 'X-aws-ec2-metadata-token-ttl-seconds: 30' "$metadata/api/token" 2>/dev/null || true)
    if [[ -n "$token" ]]; then
        instance_type=$(curl -fsS --noproxy '*' --max-time 2 \
            -H "X-aws-ec2-metadata-token: $token" "$metadata/meta-data/instance-type" 2>/dev/null ||
            printf unavailable)
    fi
    unset token
fi
common=(--unicast --port 31640 --request-port 31641 --session ASTERDEMO1)
injection=()
[[ "$scenario" != faults ]] || injection=(--drop-sequence 1 --swap-sequence 3)
report="$report_dir/$role-$scenario.txt"
{
    printf 'role=%s scenario=%s instance_type=%s receiver_private_ip=%s sender_private_ip=%s\n' \
        "$role" "$scenario" "$instance_type" "$receiver_ip" "$sender_ip"
    printf 'commit=%s\n' "$(git rev-parse HEAD)"
    uname -srmo
    printf 'logical_cpus=%s\n' "$(nproc)"
    awk -F ': *' '/^model name[[:space:]]*:/ {print "cpu_model=" $2; exit}' /proc/cpuinfo
    python3 --version
    c++ --version | sed -n '1p'
    if command -v ip >/dev/null; then
        ip -o link show | awk '{for (i = 1; i < NF; ++i) if ($i == "mtu") print "mtu " $2, $(i+1)}' || echo "mtu=unavailable"
    fi
    sha256sum "$original" | awk '{print "input_sha256=" $1}'
    status=0
    TIMEFORMAT='replay_wall_seconds=%3R'
    if [[ "$role" == receiver ]]; then
        time python3 tools/moldudp64/replay.py receive "$recovered" "${common[@]}" \
            --interface "$receiver_ip" --request-host "$sender_ip" --timeout 90 || status=$?
        printf 'replay_exit=%s\n' "$status"
        if ((status == 0)); then
            sha256sum "$recovered" | awk '{print "output_sha256=" $1}'
            if cmp -s "$original" "$recovered"; then
                echo 'byte_identical=yes'
            else
                echo 'byte_identical=no'
                status=1
            fi
            verify=0
            "$binary" "$recovered" --locate 7 --validate --snapshot || verify=$?
            printf 'validate_exit=%s\n' "$verify"
            ((verify == 0)) || status=$verify
        fi
    else
        time python3 tools/moldudp64/replay.py send "$original" "${common[@]}" \
            --interface "$sender_ip" --dest "$receiver_ip" --packet-messages 2 "${injection[@]}" || status=$?
        printf 'replay_exit=%s\n' "$status"
    fi
    exit "$status"
} 2>&1 | tee "$report"
