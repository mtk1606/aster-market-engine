# Aster MoldUDP64 on two EC2 VMs

## 1. Launch the hosts

Create two Linux instances using the EC2 console in the **same VPC, subnet and Availability Zone**. Use Ubuntu 24.04 LTS for both, or Amazon Linux 2023 for both. Pick the same small instance type on both hosts. Check your account's Free Tier eligibility and remaining credits before launching. [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)

Name the instances `aster-sender` and `aster-receiver`. A shared security group is sufficient. Set inbound SSH TCP `22` from **My IP** and inbound custom UDP `31640–31641` from the **same security group**. The UDP source restricts data and repair requests to the group's private network interfaces. For direct SSH from your computer, choose a public subnet with a route to an internet gateway and enable public IPv4 on both instances. Use their **private IPv4s** for replay. [EC2 security groups](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/security-group-rules-reference.html)

## 2. Set up each instance

Connect to both using the EC2 console's Connect instructions. From each shell, install Git to clone the repository if needed. On Ubuntu use `sudo apt-get update && sudo apt-get install -y git`; on Amazon Linux use `sudo dnf install -y git`.

```bash
git clone https://github.com/mtk1606/aster-market-engine.git
cd aster-market-engine
tools/moldudp64/cloud/two_vm_setup.sh setup
```

In **both** terminals, set the same values using the Private IPv4 address fields from EC2.

```bash
RECEIVER_IP='<receiver-private-ip>'
SENDER_IP='<sender-private-ip>'
```

## 3. Run the clean and fault-injection cases

Start the receiver first and wait for `READY`, which opens a 90-second inactivity window. Run the corresponding sender command in the other terminal.

| Scenario | Receiver terminal | Sender terminal |
|---|---|---|
| Clean | `tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" clean` | `tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" clean` |
| Drop and swap | `tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" faults` | `tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" faults` |

In both cases the receiver should report `complete: true`, six messages, `byte_identical=yes` and `validate_exit=0`. For faults, check one injected drop, one injected swap and two messages recovered by gap repair. The clean run should have zero recovered messages. Match the input and output SHA-256 values. Sender and receiver JSON include packet, gap, and repair counters. For any failed run, keep the report and record the error.

These commands use the six-message synthetic fixture from `demo.py`. Leave `MOLDUDP64_INPUT`, `MOLDUDP64_LIMIT`, and `MOLDUDP64_SYMBOL` unset, and do not pass a file argument. The receiver checks that fixture with `aster-replay --locate 7 --validate --snapshot`. Locate 7 is the fixture's stock locate. UDP data goes to the receiver on port 31640. The receiver requests repair at the sender on port 31641 using an ephemeral local port. Security groups allow the reply to that request.

## 4. Replay a recorded session

The repository does not contain a market-data file. Use an uncompressed, legally obtained Nasdaq TotalView-ITCH 5.0 BinaryFILE, and keep it outside the clone. A full session is too large for this harness: the January 30, 2019 recording used elsewhere in this project has 368,366,634 messages and 11,245,883,092 bytes. The sender's default one-millisecond packet interval moves about 2,000 messages per second, so that whole file would take about 51 hours. Replay a prefix instead. Ten thousand messages is about five seconds of sending plus the sender's one-second repair grace.

On the computer that already has the recording, from this clone:

```bash
python3 tools/moldudp64/slice.py /path/to/day.itch "$HOME/itch-prefix-10000.bin" 10000
sha256sum "$HOME/itch-prefix-10000.bin"
```

Copy that one prefix to the same path on both instances. Use each instance's public IPv4, the SSH key, and the login from the EC2 connect instructions. The example login is `ubuntu`; Amazon Linux often uses `ec2-user`.

```bash
scp -i /path/to/key.pem "$HOME/itch-prefix-10000.bin" ubuntu@<sender-public-ip>:~/itch-prefix-10000.bin
scp -i /path/to/key.pem "$HOME/itch-prefix-10000.bin" ubuntu@<receiver-public-ip>:~/itch-prefix-10000.bin
```

On each instance, `sha256sum ~/itch-prefix-10000.bin` must match the digest printed above and match the other instance. Then, from the clone, with `RECEIVER_IP` and `SENDER_IP` still set, start the receiver and wait for `READY`.

| Scenario | Receiver terminal | Sender terminal |
|---|---|---|
| Clean | `tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" clean "$HOME/itch-prefix-10000.bin"` | `tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" clean "$HOME/itch-prefix-10000.bin"` |
| Drop and swap | `tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" faults "$HOME/itch-prefix-10000.bin"` | `tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" faults "$HOME/itch-prefix-10000.bin"` |

Pass the same path to both roles. If both instances already have the full recording at the same path, pass that path and the prefix length instead of copying a slice. The script then keeps the first 10,000 messages on each host:

```bash
tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" clean /data/day.itch 10000
tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" clean /data/day.itch 10000
```

Use `faults` in place of `clean` for the same pair. `MOLDUDP64_INPUT` and `MOLDUDP64_LIMIT` supply the path and the prefix length when those arguments are omitted. A command-line argument wins when both are set.

`input_sha256` is the SHA-256 of the bytes actually replayed. With a message limit, that is the prefix. The two reports must show the same `input_sha256`, and the receiver's `output_sha256` must match it, with `byte_identical=yes` and `validate_exit=0`. The receiver JSON `messages` value is the prefix length, 10000 for this example. The clean run should still show zero recovered messages.

Fault injection uses the same pattern as the fixture: two messages per packet, omit the packet that starts at sequence 1, and exchange the packet that starts at sequence 3 with the packet that follows it. Only those first three packets are disturbed. Every later packet is sent in order. Expect one injected drop and one injected swap. The swapped packet is sent immediately after the packet that was ahead of it, so on a quiet subnet it arrives during the receiver's 50 ms reorder wait and only the two dropped messages are repaired. The recording needs at least five messages so the swapped packet has a successor.

The sender can retransmit only messages still in its repair cache, and the receiver can reorder only within its window. Both default to 32,768 messages, which already covers a 10,000-message prefix, so the dropped messages remain repairable for the whole run. For a longer prefix, up to 1,000,000 messages, the script raises the cache and the window to that length. The report lines `repair_cache_messages` and `reorder_window_messages` show the values used. Fault injection on a longer input is rejected; slice it first. A clean run can name a longer file, subject to the pacing above. Start the sender within 90 seconds of `READY`. A stall longer than 90 seconds fails the receiver.

Locate 7 is only the synthetic fixture's stock locate. Real sessions assign locates in stock-directory messages, so the receiver runs `aster-replay --validate` on the recovered prefix. The report line `aster_validate=--validate` records that. To also snapshot one stock whose directory message is inside the prefix, set the same symbol on both hosts, for example `MOLDUDP64_SYMBOL=AAPL`. The receiver then runs `aster-replay --symbol AAPL --validate --snapshot`. The symbol has to be present in the prefix; a missing symbol fails validation.

Recording reports are `receiver-clean-recording.txt`, `sender-clean-recording.txt`, `receiver-faults-recording.txt`, and `sender-faults-recording.txt` in `results/moldudp64/`. They do not replace the four fixture reports. Copy a recording's reports off the host before reusing the same role and scenario for a different file.

## 5. Copy the reports and terminate

From your own machine, copy `~/aster-market-engine/results/moldudp64/*.txt` from each host with `scp`, using its public IPv4 and the same SSH key and login as in step 2. The filenames contain the role and scenario. A recorded-session run adds `-recording` before `.txt`. Once you confirm you have the reports, terminate the two instances from the EC2 console. [EC2 termination](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/terminating-instances.html)

Return the text files for the results table and email draft. Keep any SSH key files private, and do not send the recording or the prefix. If instance type shows `unavailable`, supply the type displayed in the EC2 console.

## Unpaced run

The default replay still waits 1 ms per packet and keeps its original output.
For a load test, set `PACKET_INTERVAL=0` on the sender. Set
`MOLDUDP64_SUMMARY_JSON` on each host to save its benchmark summary. On the
receiver, leave `MOLDUDP64_RCVBUF` unset for the kernel default or set it to a
requested socket buffer in bytes. The summary reports the kernel-returned
value separately. Linux doubles the accepted `SO_RCVBUF` request for
bookkeeping and can clamp the request to `net.core.rmem_max`.
[Linux socket documentation](https://www.man7.org/linux/man-pages/man7/socket.7.html)

Use the same recorded prefix, instance types, placement, and packet size in all
four cells. This walkthrough uses a million messages and two messages per data
packet. Set the addresses
as in step 2. Run these commands on the computer holding the recording and in
both existing VM checkouts before the experiment:

```bash
git pull --ff-only
git rev-parse HEAD
```

Use the same reported commit on all three machines. On the computer with the
recording, make the slice and copy it to both VMs as in step 4:

```bash
python3 tools/moldudp64/slice.py /path/to/day.itch "$HOME/aster-unpaced-1000000.itch" 1000000
sha256sum "$HOME/aster-unpaced-1000000.itch"
```

Build with `tools/moldudp64/cloud/two_vm_setup.sh setup` on both VMs. Install
`sysstat` and `iproute2` using your distro's package manager if `mpstat` or
`nstat` is missing. Verify the slice hash on both machines. Before running the
8 MiB cells, use this on the receiver if its current limit is lower:

```bash
sysctl net.core.rmem_max net.core.rmem_default
sudo sysctl -w net.core.rmem_max=8388608
```

Run one cell at a time, using the same row on both VMs.

| `CELL` | `INTERVAL` on sender | `BUFFER` on receiver |
|---|---:|---:|
| paced-default | 0.001 | empty |
| unpaced-default | 0 | empty |
| paced-8m | 0.001 | 8388608 |
| unpaced-8m | 0 | 8388608 |

On **both** hosts set `ROLE` to `receiver` or `sender`, and set the other
variables for the current cell. For example, for the first receiver run:

```bash
ROLE=receiver
CELL=paced-default
INTERVAL=0.001
BUFFER=
SLICE="$HOME/aster-unpaced-1000000.itch"
OUT="$HOME/aster-benchmark/$CELL/$ROLE"
mkdir -p "$OUT"
nstat -az UdpRcvbufErrors UdpInErrors > "$OUT/udp-before.txt"
LC_ALL=C mpstat -P ALL 1 > "$OUT/cpu.txt" &
MONITOR=$!
```

Run this on the **receiver** first and wait for `READY`:

```bash
MOLDUDP64_RCVBUF="$BUFFER" MOLDUDP64_SUMMARY_JSON="$OUT/receiver.json" \
  tools/moldudp64/cloud/two_vm_setup.sh receiver "$RECEIVER_IP" "$SENDER_IP" clean "$SLICE"
```

Run this on the **sender** after `READY`:

```bash
PACKET_INTERVAL="$INTERVAL" MOLDUDP64_SUMMARY_JSON="$OUT/sender.json" \
  tools/moldudp64/cloud/two_vm_setup.sh sender "$RECEIVER_IP" "$SENDER_IP" clean "$SLICE"
```

When **both** commands have returned, including a receiver window failure,
run this on each host before changing cells:

```bash
nstat -az UdpRcvbufErrors UdpInErrors > "$OUT/udp-after.txt"
kill -INT "$MONITOR"
wait "$MONITOR" || true
cp "results/moldudp64/$ROLE-clean-recording.txt" "$OUT/replay.txt"
```

Copy back the `aster-benchmark` text and JSON files from both hosts. Subtract
each host's before counters from its after counters. `UdpInErrors` can include
`UdpRcvbufErrors`, so report the two deltas separately. Receiver sequence gaps
can include reordering. Kernel buffer drops come from the UDP counters.

The sender's rates use transmitted data messages and packets, with elapsed time
from data-loop entry to its exit, excluding the final repair grace. Send-call
time is reported for data calls and for all sends. Receiver message rates count
decoded matching-session messages including repair payloads and duplicates.
Receiver packet rates count data-stream payload datagrams and exclude repair and
control datagrams. The receiver clock starts at the first matching-session
datagram and stops when the receive loop completes or fails. A reorder-window
failure remains a failed run, and the receiver still writes the summary.
`observed_unrecovered` counts messages missing from the assembled range,
including any received messages rejected by the window. Without an end marker,
the full session's `unrecovered_messages` is null. A failed receiver's rates
cover only the interval before it stopped.

A positive receiver `UdpRcvbufErrors` delta on otherwise quiet hosts shows
receiver-buffer saturation for that test configuration. A full sender core,
a clean receiver, and spare receiver CPU support a sender-bound result.
Use the per-core samples during the data phase. If a burst is shorter than
the sampling interval or the evidence is mixed, report the outcome as
inconclusive.
