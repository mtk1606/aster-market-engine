# Aster MoldUDP64 on two EC2 VMs

## 1. Launch the hosts

Create two Linux instances using the EC2 console in the **same VPC, subnet and Availability Zone**. Use Ubuntu 24.04 LTS for both, or Amazon Linux 2023 for both. Pick the same small instance type on both hosts. Check your account's Free Tier eligibility and remaining credits before launching. [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)

Name the instances `aster-sender` and `aster-receiver`. A shared security group is sufficient. Set inbound SSH TCP `22` from **My IP** and inbound custom UDP `31640–31641` from the **same security group**. The UDP source restricts data and repair requests to the group's private network interfaces. For direct SSH from your computer, choose a public subnet with a route to an internet gateway and enable public IPv4 on both instances. Use their **private IPv4s** for replay. [EC2 security groups](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/security-group-rules-reference.html)

## 2. Set up each instance

Connect to both using the EC2 console's Connect instructions. From each shell, install Git to clone the repository if needed. On Ubuntu use `sudo apt-get update && sudo apt-get install -y git`; on Amazon Linux use `sudo dnf install -y git`.

```bash
git clone --branch codex/moldudp64-replay https://github.com/mtk1606/aster-market-engine.git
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

The script uses the six-message synthetic fixture from `demo.py`. UDP data goes to the receiver on port 31640. The receiver requests repair at the sender on port 31641 using an ephemeral local port. Security groups allow the reply to that request.

## 4. Copy the reports and terminate

From your own machine, copy `~/aster-market-engine/results/moldudp64/*.txt` from each host with `scp`, using its public IPv4 and the same SSH key and login as in step 2. The filenames contain the role and scenario. Once you confirm you have all four reports, terminate the two instances from the EC2 console. [EC2 termination](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/terminating-instances.html)

Return the four text files for the results table and email draft. Keep any SSH key files private. If instance type shows `unavailable`, supply the type displayed in the EC2 console.
