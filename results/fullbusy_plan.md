# Aster fullbusy experiment plan

**Planned only. No instance launched or throughput result claimed.** Operator procedure for review. The original merged code was tested with a local mirror from an older checkout. Direct GitHub pull and hardware trials remain **UNVERIFIED**. See the [mechanism and pinned references](../docs/fullbusy_understanding.md).

## Candidate and admission checks

Use two identical [c7i.large instances](https://docs.aws.amazon.com/ec2/latest/instancetypes/co.html) in one Ohio subnet and AZ. Use private IPv4 and restrict UDP 31640–31641 to the peer security group. The AWS table lists ENA, two vCPUs and a single physical core per instance. Record SMT sibling scheduling, CPU affinity, steal and network allowance counters. [T3 micro](https://aws.amazon.com/ec2/instance-types/t3/) earns 12 CPU credits/hour with a 10% baseline per vCPU. Avoid CPU credit state as a variable in sustained spin tests. Do not compare rates across instance types as evidence of a polling effect.

[Ohio Linux on-demand estimate](https://instances.aunomay.com/aws/ec2/c7i.large) about USD 0.0893 per host-hour, USD 0.1786 per pair-hour at the listed rounded rate. Compute only. Recheck before provisioning, excluding storage, public IPs, traffic and tax.

Target an updated x86-64 Linux kernel with the **6.14 interface** and in-tree ENA, CONFIG_NET_RX_BUSY_POLL=y. The [ENA driver registers NAPI](https://github.com/torvalds/linux/blob/v6.14/drivers/net/ethernet/amazon/ena/ena_netdev.c#L1800-L1814) and [gates interrupt unmasking on napi_complete_done](https://github.com/torvalds/linux/blob/v6.14/drivers/net/ethernet/amazon/ena/ena_netdev.c#L1499-L1516). This is source evidence for driver support. Actual VM image, effective polling and IRQ behavior are **UNVERIFIED**. Do not label a run successful on ioctl acceptance alone.

Use a dedicated test interface with **one** NAPI instance on the receiver for all four cells. Record channel counts with `ethtool -l "$DEV"`. If needed, on an isolated data interface only, save the original combined count and use `sudo ethtool -L "$DEV" combined 1` before all trials. [ENA channel control](https://github.com/torvalds/linux/blob/v6.14/drivers/net/ethernet/amazon/ena/ena_ethtool.c#L1021-L1055). Channel changes can disrupt connectivity. Keep management separate. Abort if unsupported or if the NAPI check still fails. Restore the original channel count **after** restoring NAPI. Never change queues between setup and restore.

## Four cells

| Cell | Receiver mode | Per-NAPI settings | SO_RCVBUF request | Sender interval |
|---|---|---|---|---|
| A | blocking | original | default | 0 |
| B | fullbusy | 100, 5000000, 0 | default | 0 |
| C | blocking | original | 8388608 bytes | 0 |
| D | fullbusy | 100, 5000000, 0 | 8388608 bytes | 0 |

Compare B with A and D with C. Run three paired rounds in orders ABCD, DCBA, CDAB. Keep both machines, queues, affinity, MTU, input, software and ports fixed. Use clean unicast, two messages per data packet, repair enabled and 32768-message cache and window. Keep failed trials. Run a separate small faults fixture to exercise the repair socket before benchmarking.

## Operator procedure for a clean checkout

On **both** hosts from the existing clean main checkout, with the [previous million-message slice](unpaced_two_vm.md) already present, start with the following. Set RECEIVER_IP and SENDER_IP in both shells to the respective private addresses and DEV to the local test interface. Install ethtool, iproute2, sysstat and perf for the running kernel first if missing.

```bash
git pull --ff-only origin main
git rev-parse HEAD
tools/moldudp64/cloud/two_vm_setup.sh setup
uname -r
ethtool -i "$DEV"
ethtool -l "$DEV"
SLICE="$HOME/aster-unpaced-1000000.itch"
echo "d67509e00b1fb169eaa8227a4509d90e829fcbc03dcc85b4e06e10727529a807  $SLICE" | sha256sum -c -
```

Stop on any failed check. On the **receiver**, record the original NAPI values and require zero suspension, no deferral and no global busy polling for the ordinary baseline. Keep the receive ceiling fixed across cells. Save its original value outside the shell before changing it.

```bash
python3 tools/moldudp64/napi_control.py show "$DEV"
sysctl net.core.busy_poll net.core.busy_read net.core.rmem_default
old_max=$(sysctl -n net.core.rmem_max)
printf '%s\n' "$old_max" > "$HOME/aster-original-rmem-max"
if (( old_max < 8388608 )); then sudo sysctl -w net.core.rmem_max=8388608; fi
```

On **both** hosts for each trial set the same ROUND and CELL. Supply a fresh directory for every trial, including retries. Start monitoring on each host and collect snapshots promptly at exit. The interface statistics and interrupts are host-wide or interface-wide.

```bash
ROUND=1
CELL=A
OUT="$HOME/aster-fullbusy/$ROUND-$CELL"
mkdir -p "$HOME/aster-fullbusy"
mkdir "$OUT" || exit 1
case "$CELL" in
  A|C) mode=blocking ;;
  B|D) mode=fullbusy ;;
  *) exit 2 ;;
esac
buf=
case "$CELL" in C|D) buf=8388608 ;; esac
measure() (
    command -v mpstat >/dev/null || exit 1
    nstat -az UdpRcvbufErrors UdpInErrors > "$OUT/udp-before" || exit 1
    cat /proc/interrupts > "$OUT/irq-before"
    ethtool -S "$DEV" > "$OUT/nic-before"
    LC_ALL=C mpstat -P ALL 1 > "$OUT/cpu" &
    monitor=$!
    trap 'kill -TERM "$monitor" 2>/dev/null || true; wait "$monitor" 2>/dev/null || true' EXIT
    status=0
    "$@" > "$OUT/replay" 2>&1 || status=$?
    printf '%s\n' "$status" > "$OUT/status"
    nstat -az UdpRcvbufErrors UdpInErrors > "$OUT/udp-after"
    cat /proc/interrupts > "$OUT/irq-after"
    ethtool -S "$DEV" > "$OUT/nic-after"
    cat "$OUT/replay"
    exit "$status"
)
```

On the **receiver** first. The wrapper prints READY to its log. Watch the log in another terminal with `tail -F "$HOME/aster-fullbusy/1-A/replay"` adjusted for the trial. Require READY before starting the sender.

```bash
(
    if [[ $mode == fullbusy ]]; then
        sudo tools/moldudp64/cloud/fullbusy_setup.sh "$DEV" || exit 1
        trap 'sudo tools/moldudp64/cloud/fullbusy_restore.sh "$DEV" || exit 1' EXIT
        export MOLDUDP64_DEVICE="$DEV"
    else
        unset MOLDUDP64_DEVICE
    fi
    python3 tools/moldudp64/napi_control.py show "$DEV" > "$OUT/napi" || exit 1
    export MOLDUDP64_MODE="$mode" MOLDUDP64_RCVBUF="$buf"
    export MOLDUDP64_SUMMARY_JSON="$OUT/receiver.json"
    measure tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" clean "$SLICE"
)
```

On the **sender** after READY in every cell.

```bash
PACKET_INTERVAL=0 MOLDUDP64_SUMMARY_JSON="$OUT/sender.json" \
    measure tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" clean "$SLICE"
```

On the receiver confirm original values after each trial. After a disconnect check for a saved /run/aster-napi-*.json snapshot and run `sudo tools/moldudp64/cloud/fullbusy_restore.sh "$DEV"` for a pending setup before continuing. At the end restore the original ceiling with `sudo sysctl -w net.core.rmem_max="$(cat "$HOME/aster-original-rmem-max")"` and undo any channel change.

## Evidence and interpretation

* Check the receiver JSON even on failure. In [fullbusy mode](../tools/moldudp64/fullbusy.py), require epoll_verified and exit_verified, napi_settings equal to [100, 5000000, 0] and socket_napi_ids.data equal to napi_id. Check socket_napi_ids.repair in the faults trial. Null means no ID observed for that socket. Any mismatch invalidates the trial. These checks establish configuration and sampled identity only.
* Review [metric_warnings](../tools/moldudp64/receiver_metrics.py). A null delta, a missing CPU observation or a monitoring failure leaves that measurement **UNVERIFIED**. Preserve any measured drops even when other metrics are missing. A completed replay alone does not certify a complete measurement.
* The [restore script](../tools/moldudp64/cloud/fullbusy_restore.sh) can restore saved NAPI values independently of the epoll ioctl. If rollback fails, preserve the saved snapshot and inspect device identity and settings before retrying.

* In a separate diagnostic trial use `sudo perf record -a -g -e napi:napi_poll -- sleep 15` during traffic, then inspect `sudo perf script` for the ENA poll reached via epoll and NAPI busy polling in the receiver thread. Compare device IRQ deltas and ordinary softirq service. If tracing is unavailable or the path cannot be confirmed, mark hardware activation **UNVERIFIED**. Separate tracing overhead from measured trials.
* Require matching revisions, buffer readbacks, mode and summaries. Report sender and receiver rates, CPU per core, repair requests, gaps, duplicates, unknown tails, output SHA and validator outcome. UDP deltas are host-wide. Never add UdpInErrors to UdpRcvbufErrors. Missing or reset counters are unknown. The receiver samples nstat from startup through completion and /proc/stat from first matching packet through cleanup. Compare with the active mpstat samples and keep all raw logs. A failed receiver rate covers only its observation window.
* The [wire format](../tools/moldudp64/protocol.py) has no synchronized send timestamps. Historical ITCH times do not date this replay. Omit one-way percentiles. This matrix measures the combined polling profile. If a sender ceiling or Python overhead is suspected, profile both processes before attributing causality.
