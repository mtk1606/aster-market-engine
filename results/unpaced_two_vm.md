# MoldUDP64 unpaced replay results

## Two AWS VMs

The EC2 matrix has not run. The December 1 six-message EC2 check covered
correctness on two `t3.micro` instances. No instance type has been measured
for the load matrix.

| Cell | Packet interval | Requested receive buffer | Instance types | Result |
|---|---:|---:|---|---|
| paced-default | 0.001 s | Kernel default | Pending | Not run |
| unpaced-default | 0 s | Kernel default | Pending | Not run |
| paced-8m | 0.001 s | 8,388,608 bytes | Pending | Not run |
| unpaced-8m | 0 s | 8,388,608 bytes | Pending | Not run |

**Can one sender load one receiver?** One unpaced sender filled the receive
buffer on the same machine. The two-VM result is unknown. For each EC2 cell,
record instance type and effective socket buffer, both summaries, both hosts'
per-core CPU samples, and both hosts' UDP counter deltas. A positive receiver
`UdpRcvbufErrors` delta on otherwise quiet hosts shows receiver-buffer saturation.
A pinned sender core with clean receiver counters and spare receiver CPU
supports a sender-bound conclusion. Compare rates alongside the drop and repair
counts, even when the output is byte-identical.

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

## Commands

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

For Karsten's EC2 run, the [Unpaced run walkthrough](../tools/moldudp64/cloud/README.md#unpaced-run)
starts with `git pull --ff-only` and includes the four parameter combinations,
private-IP commands, `nstat` and `mpstat` collection, and the exact
`slice.py` invocation. Run from a checkout of the branch that contains the
benchmark changes.
