# MoldUDP64 unpaced replay results

## Two AWS VMs, December 11, 2026

**One unpaced sender saturated the default UDP receive buffer on one EC2 receiver.** The receiver recorded 129 kernel receive-buffer errors and stopped at its 32,768-message reorder limit. With an 8 MiB buffer request, the receiver completed without observed drops at 176,167 messages/s. Both hosts had a vCPU reach 100% in the same one-second samples in the larger-buffer run. These measurements establish default-buffer saturation and clean replay with the larger buffer on this setup. They leave the maximum loss-free rate and the limiting side in the larger-buffer run undetermined.

Both hosts were AWS EC2 `t3.micro` instances in one subnet in `us-east-2c` (Ohio), running Ubuntu 26.04.1 LTS, Linux `7.0.0-1018-aws`, two x86-64 vCPUs on Intel Xeon Platinum 8259CL, Python 3.14.4 and GCC 15.2.0. The `ens5` MTU was 9001. Tested revision: [`ad7f21a`](https://github.com/mtk1606/aster-market-engine/commit/ad7f21a6f52c0eb7671dbbbfb2eca97dd71020c2). Each cell ran once on the same pair. The first 1,000,000 messages of the January 30, 2019 Nasdaq recording occupied 28,964,439 bytes. The slice SHA-256 was `d67509e00b1fb169eaa8227a4509d90e829fcbc03dcc85b4e06e10727529a807`. The sender used two messages per data datagram, with no deliberate loss or reordering.

| Run | Pacing per packet | Requested / effective receive buffer | Sender data time (s) | Sender msg/s / packets/s | Receiver elapsed (s) | Receiver msg/s / packets/s |
|---|---:|---|---:|---:|---:|---:|
| Paced, default | 1 ms | Default / 212,992 B | 565.819 | 1,767.4 / 883.7 | 565.818 | 1,767.4 / 883.7 |
| Unpaced, default | 0 | Default / 212,992 B | 5.867 | 170,434.0 / 85,217.0 | 0.191 | 179,149.2 / 89,359.9 |
| Paced, 8 MiB | 1 ms | 8 MiB / 16 MiB | 565.236 | 1,769.2 / 884.6 | 565.236 | 1,769.2 / 884.6 |
| Unpaced, 8 MiB | 0 | 8 MiB / 16 MiB | 5.676 | 176,177.2 / 88,088.6 | 5.676 | 176,166.7 / 88,083.4 |

The sender submitted 1,000,000 messages in 500,000 data datagrams in every run. Sender elapsed excludes the final repair grace. Receiver elapsed starts at the first matching-session packet and includes repair activity until completion or failure. Receiver message rates include repair payloads, and packet rates count data-stream payload datagrams. The default-buffer unpaced receiver rate covers only the 0.191 s before its exit.

| Run | Sender send-call time, data / all (s) | Receiver data packets | Messages received / assembled | Gap events / messages in gaps | Repair requests / recovered messages | Duplicates / session unrecovered | Sender / receiver exit | Output |
|---|---:|---:|---:|---:|---:|---|---:|---|
| Paced, default | 6.683 / 6.683 | 500,000 | 1,000,000 / 1,000,000 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | Byte-identical, validated |
| Unpaced, default | 1.687 / 1.687 | 17,063 | 34,208 / 1,614 | 11 / 258 | 3 / 82 | 0 / unknown | 0 / 1 | Reorder window exceeded |
| Paced, 8 MiB | 6.547 / 6.547 | 500,000 | 1,000,000 / 1,000,000 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | Byte-identical, validated |
| Unpaced, 8 MiB | 1.672 / 1.673 | 500,000 | 1,000,000 / 1,000,000 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | Byte-identical, validated |

The failed receiver had 178 unrecovered messages within the range it observed before exiting. It never saw the end marker, so the full-session unrecovered count is unknown. The gap count and the kernel errors count different things. The three completed outputs had the input SHA-256 and Aster snapshot digest `5af5c91802acbdae`.

### Kernel counters and CPU

| Run | Sender UdpInErrors / UdpRcvbufErrors | Receiver UdpInErrors / UdpRcvbufErrors | Capture |
|---|---|---|---|
| Paced, default | 0→0 / 0→0 | 0→0 / 0→0 | After replay |
| Unpaced, default | 0→0 / 0→0 | 0→129 / 0→129 | After replay |
| Paced, 8 MiB | 0→0 / 0→0 | 129→129 / 129→129 | Delayed after SSH reconnect, before Run 4 |
| Unpaced, 8 MiB | 0→0 / 0→0 | 129→129 / 129→129 | After replay |

These are host-wide `nstat -az` counters. `UdpInErrors` includes the receive-buffer errors here. Count that rise once. The delayed snapshots in the paced 8 MiB cell show no counter increase even over the longer capture window.

| Run | Selected one-second sample timestamps (UTC) | Sender vCPU 0 / 1 peak active % | Receiver vCPU 0 / 1 peak active % |
|---|---|---:|---:|
| Paced, default | 14:56:13–15:05:36 | 6.93 / 7.07 | 7.92 / 6.93 |
| Unpaced, default | 15:21:36–15:21:39 | 78.22 / 100.00 | 17.35 / 1.15 |
| Paced, 8 MiB | 15:24:35–15:33:58 | 8.18 / 7.00 | 7.77 / 7.84 |
| Unpaced, 8 MiB | 18:25:03–18:25:06 | 0.00 / 100.00 | 100.00 / 0.99 |

Peak active is the maximum of `%usr + %nice + %sys + %irq + %soft` on each vCPU in the selected samples. The windows approximate the sender data phase from the `mpstat` timestamps and send duration. They exclude long idle tails. The default-buffer receiver exited inside one sample, so its low one-second peak is diluted by time after exit. In the unpaced 8 MiB run, both sides reached 100% active in the same samples at 18:25:04 and 18:25:06 UTC. At 18:25:04 the sender vCPU 1 was 71.72% user, 24.24% system and 4.04% softirq. Receiver vCPU 0 was 75.76% user, 15.15% system and 9.09% softirq. Spare CPU on the receiver’s other vCPU does not establish spare capacity for this single receiver process.

### Reproduce on EC2

From an existing checkout on each host, start with `git pull --ff-only origin main` and confirm both hosts use the same revision. Prepare the slice on the machine with the uncompressed recording and copy the same file to both hosts.

```bash
git pull --ff-only origin main
git rev-parse HEAD
python3 tools/moldudp64/slice.py /path/to/day.itch "$HOME/aster-unpaced-1000000.itch" 1000000
sha256sum "$HOME/aster-unpaced-1000000.itch"
```

On each host, run `tools/moldudp64/cloud/two_vm_setup.sh setup` and check the slice SHA-256. Set `RECEIVER_IP` and `SENDER_IP` to the hosts’ private IPv4 addresses, `ROLE` to the local role, and `SLICE="$HOME/aster-unpaced-1000000.itch"`. Set the following values for each cell in order.

| CELL | INTERVAL | BUFFER (receiver) |
|---|---:|---:|
| paced-default | 0.001 | empty |
| unpaced-default | 0 | empty |
| paced-8m | 0.001 | 8388608 |
| unpaced-8m | 0 | 8388608 |

Before the two 8 MiB runs, raise receiver `net.core.rmem_max` to at least `8388608` if needed. For each cell do this on both hosts before starting the replay:

```bash
OUT="$HOME/aster-benchmark/$CELL/$ROLE"
mkdir -p "$OUT"
nstat -az UdpRcvbufErrors UdpInErrors > "$OUT/udp-before.txt"
LC_ALL=C mpstat -P ALL 1 > "$OUT/cpu.txt" &
MONITOR=$!
```

Start the receiver and wait for `READY`. Then start the sender in its own terminal.

```bash
# Receiver
MOLDUDP64_RCVBUF="$BUFFER" MOLDUDP64_SUMMARY_JSON="$OUT/receiver.json" \
  tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" clean "$SLICE"

# Sender
PACKET_INTERVAL="$INTERVAL" MOLDUDP64_SUMMARY_JSON="$OUT/sender.json" \
  tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" clean "$SLICE"
```

In each shell save its replay exit code immediately with `echo "$?" > "$OUT/exit-code.txt"`. After both roles return, capture the final counters on each host and archive the wrapper log before running the next cell:

```bash
nstat -az UdpRcvbufErrors UdpInErrors > "$OUT/udp-after.txt"
kill -INT "$MONITOR"
wait "$MONITOR" || true
cp "results/moldudp64/$ROLE-clean-recording.txt" "$OUT/replay.txt"
```

The [Unpaced run walkthrough](../tools/moldudp64/cloud/README.md#unpaced-run) covers the two-VM setup and log collection.

## Same-machine measurement, December 10, 2026

Both processes ran on Linux 6.18.64 x86-64 using separate loopback addresses,
Python 3.12.16, GCC 14.2, and a sandbox reporting nine logical CPUs on an AMD
EPYC 9V74. The input was the first 100,000 messages of the January 30, 2019
Nasdaq TotalView-ITCH sample, with two messages per data datagram. The slice
SHA-256 was `00eba6a1a5bf4cc82a573472530ecc39858c18f8b8dae9b1e47f7dce2a500f97`.
The data and repair sockets each reported a default effective buffer of
212,992 bytes. The code tested was
[`893eb9e`](https://github.com/mtk1606/aster-market-engine/commit/893eb9ed71e6a492890383d5834825a0eb05d63b).

| Measurement | Paced, default buffer | Unpaced, default buffer |
|---|---:|---:|
| Sender data-phase time (s) | 55.826727 | 0.390320 |
| Sender message rate (msg/s) | 1,791.3 | 256,199.9 |
| Sender data packet rate (pkt/s) | 895.6 | 128,099.9 |
| Sender data send-call time (s) | 0.632815 | 0.104888 |
| Sender all send-call time (s) | 0.633392 | 0.106647 |
| Receiver elapsed time (s) | 55.829329 | 0.983198 |
| Receiver message rate (msg/s) | 1,791.2 | 101,708.9 |
| Receiver data packet rate (pkt/s) | 895.6 | 50,668.3 |
| Sender / receiver data packets | 50,000 / 50,000 | 50,000 / 49,817 |
| Messages received / written | 100,000 / 100,000 | 100,000 / 100,000 |
| Observed gaps / messages in gaps | 0 / 0 | 9 / 366 |
| Repair requests / packets | 0 / 0 | 13 / 13 |
| Recovered / duplicates / unrecovered | 0 / 0 / 0 | 366 / 0 / 0 |
| Shared kernel `UdpRcvbufErrors` delta | 0 | 183 |
| Shared kernel `UdpInErrors` delta | 0 | 183 |
| Byte-identical / Aster validation exit | yes / 0 | yes / 0 |

The unpaced sender's 50,000 data packets and the receiver's 49,817 account for
the 183 dropped datagrams. Retransmit recovered all 366 messages from those
datagrams. The two kernel counters overlap, so they are shown individually.
Receiver timing includes the repair tail. Per-core CPU was not collected for the
same-machine run.

### Reproduce on loopback

For the loopback runs, the slice path was `/tmp/aster-unpaced-data/slice.itch`
and the wrapper used a Release build of Aster. Both instances of the wrapper
ran on the same machine. Before and after each cell, read the counters with
`awk '/^Udp:/' /proc/net/snmp`. For each cell, start the receiver first and wait
for `READY`:

```bash
MOLDUDP64_SUMMARY_JSON=/tmp/receiver.json \
  tools/moldudp64/cloud/two_vm_setup.sh receiver 127.0.0.2 127.0.0.1 clean /tmp/aster-unpaced-data/slice.itch
```

In the second shell, run this command with `INTERVAL=0.001` for the paced cell
or `INTERVAL=0` for the unpaced cell:

```bash
PACKET_INTERVAL="$INTERVAL" MOLDUDP64_SUMMARY_JSON=/tmp/sender.json \
  tools/moldudp64/cloud/two_vm_setup.sh sender 127.0.0.2 127.0.0.1 clean /tmp/aster-unpaced-data/slice.itch
```

For a prefix from a local recording, generate it with
`python3 tools/moldudp64/slice.py /path/to/day.itch /tmp/aster-unpaced-data/slice.itch 100000`.
The original recording and slice stay outside Git.
