#!/usr/bin/env bash
# Replay the six-message MoldUDP64 fixture, or an uncompressed TotalView-ITCH
# BinaryFILE, between two hosts. See tools/moldudp64/cloud/README.md.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
role=${1:-}
receiver_ip=${2:-}
sender_ip=${3:-}
scenario=${4:-clean}
# A command-line path and limit override the environment variables.
input_file=${5:-${MOLDUDP64_INPUT:-}}
limit=${6:-${MOLDUDP64_LIMIT:-}}
usage() {
    echo "Usage: $0 setup | {receiver|sender} RECEIVER_IP SENDER_IP [clean|faults] [INPUT_FILE [MESSAGE_LIMIT]]" >&2
    exit 2
}
case "$role:$scenario" in
    setup:clean|receiver:clean|receiver:faults|sender:clean|sender:faults) ;;
    *) usage ;;
esac
if [[ $# -gt 6 ]]; then
    usage
fi
if [[ "$role" != setup ]]; then
    if [[ -z "$receiver_ip" || -z "$sender_ip" ]]; then
        usage
    fi
    python3 - "$receiver_ip" "$sender_ip" <<'PY'
import ipaddress
import sys

receiver, sender = map(ipaddress.IPv4Address, sys.argv[1:])
if receiver == sender or not all(ip.is_private and not ip.is_unspecified for ip in (receiver, sender)):
    sys.exit("Use distinct private IPv4 addresses for receiver and sender.")
PY
    if [[ -n "$limit" && ! "$limit" =~ ^[1-9][0-9]*$ ]]; then
        echo "Message limit must be a positive integer." >&2
        exit 2
    fi
    if [[ -z "$input_file" && ( -n "$limit" || -n "${MOLDUDP64_SYMBOL:-}" ) ]]; then
        echo "A message limit or MOLDUDP64_SYMBOL needs an input file. Omit both to use the six-message fixture." >&2
        exit 2
    fi
    if [[ -n "$input_file" && ! -f "$input_file" ]]; then
        echo "Input file not found: $input_file" >&2
        exit 2
    fi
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
input_path=
# Drop/swap still targets sequences 1 and 3. A prefix longer than the default
# 32768-message repair cache raises the cache and the receiver window to the
# prefix length so those two dropped messages stay recoverable. The CLI allows
# at most 1000000 cached messages.
repair_cache=32768
repair_window=32768
fault_cap=1000000
min_fault_messages=5
if [[ -z "$input_file" ]]; then
    PYTHONPATH=tools/moldudp64 python3 - "$original" <<'PY'
from pathlib import Path
import sys

from demo import sample

Path(sys.argv[1]).write_bytes(sample())
PY
else
    input_path=$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$input_file")
    PYTHONPATH=tools/moldudp64 python3 - "$input_path" <<'PY'
import sys

from protocol import ensure_uncompressed

with open(sys.argv[1], "rb") as source:
    ensure_uncompressed(source)
PY
    if [[ "$scenario" == faults && -n "$limit" ]]; then
        if (( limit < min_fault_messages )); then
            echo "Fault injection needs at least ${min_fault_messages} messages so the packet at sequence 3 has a successor." >&2
            exit 2
        fi
        if (( limit > fault_cap )); then
            echo "Fault injection needs a prefix of at most ${fault_cap} messages so the dropped packet stays in the repair cache. Slice the recording or pass a smaller message limit." >&2
            exit 2
        fi
    fi
    if [[ -n "$limit" ]]; then
        PYTHONPATH=tools/moldudp64 python3 - "$input_path" "$original" "$limit" <<'PY'
import sys

from protocol import copy_prefix

source, dest, raw_limit = sys.argv[1:]
try:
    with open(source, "rb") as inp, open(dest, "wb") as out:
        copy_prefix(inp, out, int(raw_limit))
except (OSError, ValueError) as error:
    print(f"input: {error}", file=sys.stderr)
    raise SystemExit(1)
PY
        fault_messages=$limit
    else
        original=$input_path
        fault_messages=
        if [[ "$scenario" == faults ]]; then
            fault_messages=$(PYTHONPATH=tools/moldudp64 python3 - "$input_path" "$((fault_cap + 1))" <<'PY'
import sys

from protocol import count_messages

path, raw_limit = sys.argv[1:]
try:
    with open(path, "rb") as source:
        count = count_messages(source, int(raw_limit))
except (OSError, ValueError) as error:
    print(f"input: {error}", file=sys.stderr)
    raise SystemExit(1)
print(count)
PY
)
        fi
    fi
    if [[ "$scenario" == faults ]]; then
        if (( fault_messages < min_fault_messages )); then
            echo "Fault injection needs at least ${min_fault_messages} messages so the packet at sequence 3 has a successor." >&2
            exit 2
        fi
        if (( fault_messages > fault_cap )); then
            echo "Fault injection needs a prefix of at most ${fault_cap} messages so the dropped packet stays in the repair cache. Slice the recording or pass a message limit." >&2
            exit 2
        fi
        if (( fault_messages > repair_cache )); then
            repair_cache=$fault_messages
            repair_window=$fault_messages
        fi
    fi
fi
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
cache_arg=()
window_arg=()
if [[ -n "$input_file" && "$repair_cache" -gt 32768 ]]; then
    cache_arg=(--cache-messages "$repair_cache")
    window_arg=(--window-messages "$repair_window")
fi
packet_interval=${PACKET_INTERVAL:-0.001}
mode_arg=(--mode "${MOLDUDP64_MODE:-blocking}")
if [[ -n "${MOLDUDP64_DEVICE:-}" ]]; then
    mode_arg+=(--device "$MOLDUDP64_DEVICE")
fi
summary_arg=()
rcvbuf_arg=()
if [[ -n "${MOLDUDP64_SUMMARY_JSON:-}" ]]; then
    summary_arg=(--summary-json "$MOLDUDP64_SUMMARY_JSON")
fi
if [[ -n "${MOLDUDP64_RCVBUF:-}" ]]; then
    rcvbuf_arg=(--rcvbuf "$MOLDUDP64_RCVBUF")
fi
report="$report_dir/$role-$scenario.txt"
[[ -z "$input_file" ]] || report="$report_dir/$role-$scenario-recording.txt"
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
    if [[ -n "$input_file" ]]; then
        printf 'input_path=%s\n' "$input_path"
        [[ -z "$limit" ]] || printf 'input_limit=%s\n' "$limit"
        printf 'repair_cache_messages=%s\n' "$repair_cache"
        printf 'reorder_window_messages=%s\n' "$repair_window"
        if [[ -n "${MOLDUDP64_SYMBOL:-}" ]]; then
            printf 'aster_validate=--symbol %s --validate --snapshot\n' "$MOLDUDP64_SYMBOL"
        else
            echo 'aster_validate=--validate'
        fi
    fi
    status=0
    TIMEFORMAT='replay_wall_seconds=%3R'
    if [[ "$role" == receiver ]]; then
        time python3 tools/moldudp64/replay.py receive "$recovered" "${common[@]}" \
            --interface "$receiver_ip" --request-host "$sender_ip" --timeout 90 \
            "${mode_arg[@]}" "${window_arg[@]}" "${summary_arg[@]}" "${rcvbuf_arg[@]}" || status=$?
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
            if [[ -z "$input_file" ]]; then
                "$binary" "$recovered" --locate 7 --validate --snapshot || verify=$?
            elif [[ -n "${MOLDUDP64_SYMBOL:-}" ]]; then
                "$binary" "$recovered" --symbol "$MOLDUDP64_SYMBOL" --validate --snapshot || verify=$?
            else
                "$binary" "$recovered" --validate || verify=$?
            fi
            printf 'validate_exit=%s\n' "$verify"
            ((verify == 0)) || status=$verify
        fi
    else
        time python3 tools/moldudp64/replay.py send "$original" "${common[@]}" \
            --interface "$sender_ip" --dest "$receiver_ip" --packet-messages 2 \
            --packet-interval "$packet_interval" "${injection[@]}" "${cache_arg[@]}" \
            "${summary_arg[@]}" || status=$?
        printf 'replay_exit=%s\n' "$status"
    fi
    exit "$status"
} 2>&1 | tee "$report"
