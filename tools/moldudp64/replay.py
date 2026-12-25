"""Linux IPv4 MoldUDP64 replay CLI. Run with --help for options."""

import argparse
import ipaddress
import json
import math
import os
import select
import socket
import sys
import tempfile
from contextlib import nullcontext
from collections import OrderedDict
from pathlib import Path
from time import monotonic, perf_counter

from fullbusy import FullBusy
from receiver_metrics import Metrics
from protocol import (
    DEFAULT_GROUP, DEFAULT_INTERFACE, DEFAULT_PAYLOAD, DEFAULT_PORT,
    DEFAULT_REQUEST_PORT, DEFAULT_SESSION, END, HEADER, MAX_UDP_PAYLOAD,
    Assembly, Packet, ReorderWindowExceeded, batches, read_binaryfile, recovery_response, session_bytes,
)


def data_sender(args):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if args.unicast:
            sock.bind((args.interface, 0))
            return sock
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                        socket.inet_aton(args.interface))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    except OSError:
        sock.close()
        raise
    return sock


def data_receiver(args):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if args.rcvbuf is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, args.rcvbuf)
        if args.unicast:
            sock.bind((args.interface, args.port))
            return sock
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((args.group, args.port))
        membership = socket.inet_aton(args.group) + socket.inet_aton(args.interface)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
    except OSError:
        sock.close()
        raise
    return sock


def write_summary(path, elapsed, messages, packets, **fields):
    summary = dict(fields, elapsed_seconds=elapsed,
                   messages_per_second=messages / elapsed if elapsed > 0 else None,
                   packets_per_second=packets / elapsed if elapsed > 0 else None)
    line = json.dumps(summary, sort_keys=True)
    if path is not None:
        path.write_text(line + "\n", encoding="utf-8")
    print(line, file=sys.stderr, flush=True)


def send(args):
    destination = (args.dest if args.unicast else args.group, args.port)
    data_counter = "unicast_data" if args.unicast else "multicast_data"
    cache = OrderedDict()
    stats = dict(messages=0, injected_drops=0,
                 injected_swaps=0, repair_requests=0, repair_responses=0)
    stats[data_counter] = 0
    held = None
    data_send_seconds = 0.0
    send_calls_seconds = 0.0
    messages_sent = 0
    started = finished = None
    error = None

    with (args.input.open("rb") as source, data_sender(args) as stream,
          socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as repair):
        repair.bind((args.interface, args.request_port))

        def send_datagram(sock, data, peer, data_packet=False):
            nonlocal data_send_seconds, send_calls_seconds
            if args.summary_json is None:
                sock.sendto(data, peer)
                return
            before_send = perf_counter()
            try:
                sock.sendto(data, peer)
            finally:
                duration = perf_counter() - before_send
                send_calls_seconds += duration
                if data_packet:
                    data_send_seconds += duration

        def transmit(data, count):
            nonlocal messages_sent
            send_datagram(stream, data, destination, data_packet=True)
            messages_sent += count
            stats[data_counter] += 1

        def serve_until(deadline):
            # Poll once even when unpaced so a busy sender can still serve repairs.
            while True:
                ready, _, _ = select.select([repair], [], [], max(0, deadline - monotonic()))
                if ready:
                    request, peer = repair.recvfrom(MAX_UDP_PAYLOAD)
                    stats["repair_requests"] += 1
                    response = recovery_response(request, args.session, cache, args.payload_bytes)
                    if response is not None:
                        send_datagram(repair, response, peer)
                        stats["repair_responses"] += 1
                if monotonic() >= deadline:
                    return

        try:
            sequence = 1
            send_datagram(stream, Packet(args.session, sequence, 0).encode(), destination)
            if args.summary_json is not None:
                started = perf_counter()
            for messages in batches(read_binaryfile(source, args.limit),
                                    args.payload_bytes, args.packet_messages):
                data = Packet(args.session, sequence, len(messages), messages).encode()
                for index, message in enumerate(messages, sequence):
                    cache[index] = message
                    if len(cache) > args.cache_messages:
                        cache.popitem(last=False)
                stats["messages"] += len(messages)

                if sequence == args.drop_sequence:
                    stats["injected_drops"] += 1
                elif held is not None:
                    transmit(data, len(messages))
                    transmit(*held)
                    held = None
                    stats["injected_swaps"] += 1
                elif sequence == args.swap_sequence:
                    held = (data, len(messages))
                else:
                    transmit(data, len(messages))
                sequence += len(messages)
                serve_until(monotonic() + args.packet_interval)

            if held is not None:
                transmit(*held)
            if started is not None:
                finished = perf_counter()
            if not stats["messages"]:
                raise ValueError("replay input contains no messages")
            if args.drop_sequence and not stats["injected_drops"]:
                raise ValueError("drop sequence did not match a packet start")
            if args.swap_sequence and not stats["injected_swaps"]:
                raise ValueError("swap sequence did not match a packet with a successor")

            terminal = Packet(args.session, sequence, END).encode()
            deadline = monotonic() + args.grace
            while True:
                send_datagram(stream, terminal, destination)
                serve_until(min(deadline, monotonic() + 0.1))
                if monotonic() >= deadline:
                    break
        except (OSError, ValueError) as exc:
            error = str(exc)
            raise
        finally:
            if args.summary_json is not None:
                elapsed = (finished or perf_counter()) - started if started is not None else 0.0
                write_summary(args.summary_json, elapsed, messages_sent, stats[data_counter],
                              role="sender", status="ok" if error is None else "failed",
                              error=error, messages_offered=stats["messages"], messages_sent=messages_sent,
                              data_packets_sent=stats[data_counter],
                              data_send_seconds=data_send_seconds, send_calls_seconds=send_calls_seconds,
                              packet_interval=args.packet_interval,
                              injected_drops=stats["injected_drops"],
                              injected_swaps=stats["injected_swaps"],
                              repair_requests=stats["repair_requests"],
                              repair_responses=stats["repair_responses"])
    print(json.dumps(stats, sort_keys=True))


def receive(args):
    data_counter = "unicast_packets" if args.unicast else "multicast_packets"
    counters = dict(malformed_packets=0, foreign_session_packets=0,
                    repair_requests=0, repair_packets=0)
    counters[data_counter] = 0
    # A failed run must not publish an incomplete BinaryFILE handoff.
    temp_path = None
    started = None
    data_packets_received = 0
    messages_received = 0
    error = None
    window_exceeded = False
    metrics = Metrics() if args.summary_json is not None or args.mode == "fullbusy" else None
    finished = None
    with (data_receiver(args) as stream,
          socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as repair):
        sockets = [stream]
        if args.rcvbuf is not None:
            repair.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, args.rcvbuf)
        if args.request_host is not None:
            repair.bind((args.interface, 0))
            repair.connect((args.request_host, args.request_port))
            sockets.append(repair)
        try:
            with tempfile.NamedTemporaryFile(dir=args.output.parent, delete=False) as target:
                temp_path = Path(target.name)
                state = Assembly(args.session, target, args.window_messages)
                waiter = FullBusy(args.device, sockets) if args.mode == "fullbusy" else nullcontext()
                with waiter as poller:
                    print("READY", file=sys.stderr, flush=True)
                    last_progress = monotonic()
                    next_request = last_progress
                    while not state.complete:
                        now = monotonic()
                        deadline = last_progress + args.timeout
                        if now >= deadline:
                            raise TimeoutError("waiting for contiguous data or end of session timed out")
                        if len(sockets) == 2 and state.missing:
                            if now >= next_request:
                                try:
                                    repair.send(state.request())
                                except ConnectionRefusedError:
                                    pass
                                else:
                                    counters["repair_requests"] += 1
                                next_request = now + args.retry_interval
                            deadline = min(deadline, next_request)
                        if poller is None:
                            ready, _, _ = select.select(sockets, [], [], max(0, deadline - monotonic()))
                        else:
                            ready = poller.wait()
                        for sock in ready:
                            try:
                                raw = sock.recv(MAX_UDP_PAYLOAD)
                            except (ConnectionRefusedError, BlockingIOError):
                                # A late ICMP response does not invalidate the data stream.
                                continue
                            is_repair = sock is repair
                            counters["repair_packets" if is_repair else data_counter] += 1
                            if poller is not None:
                                poller.observe(sock)
                            try:
                                packet = Packet.decode(raw)
                            except ValueError:
                                counters["malformed_packets"] += 1
                                continue
                            if packet.session != args.session:
                                counters["foreign_session_packets"] += 1
                                continue
                            if metrics:
                                if started is None:
                                    started = perf_counter()
                                    metrics.begin_cpu()
                                messages_received += len(packet.messages)
                                data_packets_received += int(not is_repair and bool(packet.messages))
                            progress = state.next_sequence, state.high_water, state.final_sequence
                            had_gap = bool(state.missing)
                            state.ingest(packet, repair=is_repair)
                            now = monotonic()
                            if progress != (state.next_sequence, state.high_water, state.final_sequence):
                                last_progress = now
                            if state.missing and not had_gap:
                                # Give a newly observed gap one retry interval to reorder naturally.
                                next_request = now + args.retry_interval
                            if state.complete:
                                break
                    finished = perf_counter()
            os.replace(temp_path, args.output)
        except (OSError, ValueError) as exc:
            error = str(exc)
            window_exceeded = isinstance(exc, ReorderWindowExceeded)
            raise
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
                print(json.dumps(
                    dict(counters, complete=state.complete and error is None, messages=state.next_sequence - 1,
                         gap_events=state.gap_events, first_gap=state.first_gap,
                         missing_messages=state.missing, end_sequence=state.final_sequence,
                         out_of_order_packets=state.out_of_order_packets,
                         duplicate_messages=state.duplicate_messages,
                         recovered_messages=state.recovered_messages), sort_keys=True,
                ))
                if metrics:
                    elapsed = (finished or perf_counter()) - started if started is not None else 0.0
                    # Past the observed high-water mark, losses cannot be
                    # inferred without the end-of-session sequence.
                    write_summary(
                        args.summary_json, elapsed, messages_received, data_packets_received,
                        role="receiver", mode=args.mode, **metrics.finish(),
                        napi_id=getattr(waiter, "napi_id", None),
                        fullbusy=waiter.evidence() if args.mode == "fullbusy" else None,
                        status="ok" if error is None else "failed",
                        error=error, window_exceeded=window_exceeded, complete=state.complete and error is None,
                        messages_received=messages_received, data_packets_received=data_packets_received,
                        messages_written=state.next_sequence - 1,
                        gap_events=state.gap_events, first_gap=state.first_gap,
                        gap_messages_observed=state.gap_messages_observed,
                        out_of_order_packets=state.out_of_order_packets,
                        duplicates=state.duplicate_messages, recovered_messages=state.recovered_messages,
                        observed_unrecovered=state.missing,
                        unrecovered_messages=state.missing if state.final_sequence is not None else None,
                        end_sequence=state.final_sequence, window_messages=args.window_messages,
                        rcvbuf_requested=args.rcvbuf,
                        rcvbuf_effective=stream.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF),
                        repair_rcvbuf_effective=(repair.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
                                                 if args.request_host is not None else None),
                        repair_requests=counters["repair_requests"],
                        repair_packets=counters["repair_packets"],
                        malformed_packets=counters["malformed_packets"],
                        foreign_session_packets=counters["foreign_session_packets"],
                    )


def address(value):
    return str(ipaddress.IPv4Address(value))


def group_address(value):
    if not ipaddress.IPv4Address(value).is_multicast:
        raise ValueError("expected an IPv4 multicast group")
    return value


def integer(minimum, maximum):
    def parse(value):
        number = int(value)
        if not minimum <= number <= maximum:
            raise argparse.ArgumentTypeError(f"expected an integer in [{minimum}, {maximum}]")
        return number
    return parse


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("expected finite nonnegative seconds")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sender = commands.add_parser("send")
    receiver = commands.add_parser("receive")
    for command in (sender, receiver):
        command.add_argument("--group", type=group_address)
        command.add_argument("--unicast", action="store_true")
        command.add_argument("--summary-json", type=Path, help="write opt-in benchmark JSON and print it to stderr")
        command.add_argument("--port", type=integer(1, 65535), default=DEFAULT_PORT)
        command.add_argument("--interface", type=address, default=DEFAULT_INTERFACE)
        command.add_argument("--session", type=session_bytes, default=DEFAULT_SESSION)
        command.add_argument("--request-port", type=integer(1, 65535), default=DEFAULT_REQUEST_PORT)
    sender.add_argument("input", type=Path)
    sender.add_argument("--dest", type=address)
    sender.add_argument("--limit", type=integer(1, (1 << 64) - 2))
    sender.add_argument("--payload-bytes", type=integer(HEADER.size + 3, MAX_UDP_PAYLOAD),
                        default=DEFAULT_PAYLOAD)
    sender.add_argument("--packet-messages", type=integer(1, END - 1), default=END - 1)
    sender.add_argument("--cache-messages", type=integer(1, 1_000_000), default=32768)
    sender.add_argument("--packet-interval", type=seconds, default=0.001)
    sender.add_argument("--grace", type=seconds, default=1.0)
    sender.add_argument("--drop-sequence", type=integer(1, (1 << 64) - 2))
    sender.add_argument("--swap-sequence", type=integer(1, (1 << 64) - 2))
    receiver.add_argument("output", type=Path)
    receiver.add_argument("--mode", choices=("blocking", "fullbusy"), default="blocking")
    receiver.add_argument("--device", help="single-NAPI network device for fullbusy")
    receiver.add_argument("--request-host", type=address)
    receiver.add_argument("--rcvbuf", type=integer(1, (1 << 31) - 1),
                          help="request SO_RCVBUF in bytes for the data and repair sockets")
    receiver.add_argument("--timeout", type=seconds, default=5.0)
    receiver.add_argument("--retry-interval", type=seconds, default=0.05)
    receiver.add_argument("--window-messages", type=integer(1, 1_000_000), default=32768)
    args = parser.parse_args()
    transfer_path = args.input if args.command == "send" else args.output
    if args.summary_json is not None and (
        args.summary_json.resolve() == transfer_path.resolve()
        or (args.summary_json.exists() and transfer_path.exists()
            and args.summary_json.samefile(transfer_path))
    ):
        parser.error("--summary-json must name a different file from the replay input or output")
    if args.unicast and args.group is not None:
        parser.error("--group cannot be used with --unicast")
    args.group = args.group or DEFAULT_GROUP
    if args.command == "send":
        if args.unicast and args.dest is None:
            parser.error("send --unicast requires --dest")
        if args.dest is not None:
            if not args.unicast:
                parser.error("--dest requires --unicast")
            destination = ipaddress.IPv4Address(args.dest)
            if destination.is_multicast or destination.is_unspecified or args.dest == "255.255.255.255":
                parser.error("--dest must be a unicast address")
    if args.command == "send" and args.drop_sequence is not None:
        if args.drop_sequence == args.swap_sequence:
            parser.error("drop and swap sequences must differ")
    if args.command == "receive" and (args.mode == "fullbusy") != bool(args.device):
        parser.error("--device is required for fullbusy only")
    if args.command == "receive" and (args.timeout <= 0 or args.retry_interval <= 0):
        parser.error("timeout and retry interval must be positive")
    try:
        (send if args.command == "send" else receive)(args)
    except (OSError, ValueError) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
