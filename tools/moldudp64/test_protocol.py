import io
import json
import select
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from protocol import (
    DEFAULT_SESSION, END, MAX_SEQUENCE, Assembly, Packet, batches, block,
    copy_prefix, count_messages, encode_request, read_binaryfile, recovery_response,
)

SESSION = DEFAULT_SESSION.encode("ascii")


class FramingTest(unittest.TestCase):
    def test_known_downstream_bytes(self):
        wire = SESSION + bytes.fromhex("0000000000000102 0002 0001 41 0002 4243")
        packet = Packet(SESSION, 258, 2, (b"A", b"BC"))
        self.assertEqual(packet.encode(), wire)
        self.assertEqual(Packet.decode(wire), packet)

    def test_heartbeat_end_and_empty_message(self):
        for count in (0, END):
            packet = Packet(SESSION, 11, count)
            self.assertEqual(len(packet.encode()), 20)
            self.assertEqual(Packet.decode(packet.encode()), packet)
        packet = Packet(SESSION, 1, 1, (b"",))
        self.assertEqual(Packet.decode(packet.encode()), packet)

    def test_malformed_frames(self):
        wire = Packet(SESSION, 1, 2, (b"A", b"BC")).encode()
        for malformed in (wire[:19], wire[:20], wire[:-1], wire + b"x",
                          SESSION + b"\0" * 10,
                          SESSION + bytes.fromhex("ffffffffffffffff 0001 0001 41")):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                Packet.decode(malformed)
        with self.assertRaises(ValueError):
            Packet(SESSION, MAX_SEQUENCE, 1, (b"A",)).encode()

    def test_binaryfile_and_batch_limits(self):
        framed = block(b"A") + block(b"BC") + block(b"DEF")
        self.assertEqual(list(read_binaryfile(io.BytesIO(framed), 2)), [b"A", b"BC"])
        self.assertEqual(list(batches(read_binaryfile(io.BytesIO(framed)), 27, 10)),
                         [(b"A", b"BC"), (b"DEF",)])
        self.assertEqual(list(batches((b"A", b"BC"), 27, 1)), [(b"A",), (b"BC",)])
        for malformed in (b"\x00", b"\x00\x00", b"\x00\x02A"):
            with self.assertRaises(ValueError):
                list(read_binaryfile(io.BytesIO(malformed)))
        with self.assertRaises(ValueError):
            list(batches((b"ABC",), 24, 1))

    def test_copy_prefix_limit_and_gzip(self):
        framed = block(b"A") + block(b"BC") + block(b"DEF")
        dest = io.BytesIO()
        self.assertEqual(copy_prefix(io.BytesIO(framed), dest, 2), 2)
        self.assertEqual(dest.getvalue(), block(b"A") + block(b"BC"))
        self.assertEqual(list(read_binaryfile(io.BytesIO(dest.getvalue()))), [b"A", b"BC"])
        whole = io.BytesIO()
        self.assertEqual(copy_prefix(io.BytesIO(framed), whole), 3)
        self.assertEqual(whole.getvalue(), framed)
        with self.assertRaisesRegex(ValueError, "fewer than"):
            copy_prefix(io.BytesIO(framed), io.BytesIO(), 4)
        with self.assertRaisesRegex(ValueError, "no messages"):
            copy_prefix(io.BytesIO(b""), io.BytesIO())
        with self.assertRaisesRegex(ValueError, "gzip"):
            copy_prefix(io.BytesIO(b"\x1f\x8brest"), io.BytesIO(), 1)
        self.assertEqual(count_messages(io.BytesIO(framed), 2), 2)
        self.assertEqual(count_messages(io.BytesIO(framed)), 3)

    def test_slice_cli_writes_a_prefix(self):
        framed = block(b"AA") + block(b"BBB") + block(b"C")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "day.bin"
            dest = directory / "prefix.bin"
            source.write_bytes(framed)
            script = Path(__file__).with_name("slice.py")
            result = subprocess.run(
                [sys.executable, str(script), str(source), str(dest), "2"],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(dest.read_bytes(), block(b"AA") + block(b"BBB"))
            same = subprocess.run(
                [sys.executable, str(script), str(source), str(source), "1"],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(same.returncode, 0)
            self.assertTrue(source.read_bytes() == framed)


class RecoveryTest(unittest.TestCase):
    def test_request_layout_and_partial_reply(self):
        cache = {7: b"AB", 8: b"CD", 9: b"EF"}
        request = encode_request(SESSION, 7, 3)
        self.assertEqual(request, SESSION + bytes.fromhex("0000000000000007 0003"))
        self.assertEqual(Packet.decode(recovery_response(request, SESSION, cache, 24)),
                         Packet(SESSION, 7, 1, (b"AB",)))
        request = encode_request(SESSION, 8, 2)
        self.assertEqual(Packet.decode(recovery_response(request, SESSION, cache, 28)),
                         Packet(SESSION, 8, 2, (b"CD", b"EF")))

    def test_request_rejections(self):
        for request in (b"short", encode_request(SESSION, 2, 1),
                        encode_request(b"DIFFERENT1", 1, 1),
                        SESSION + bytes.fromhex("0000000000000001 0000"),
                        SESSION + bytes.fromhex("ffffffffffffffff ffff")):
            self.assertIsNone(recovery_response(request, SESSION, {1: b"A"}, 1400))

    def test_gap_repair_then_multicast_reordering(self):
        output = io.BytesIO()
        state = Assembly(SESSION, output, window=16)
        state.ingest(Packet(SESSION, 1, 0))
        state.ingest(Packet(SESSION, 4, 1, (b"D",)))
        self.assertEqual(state.missing, 3)
        self.assertEqual(state.first_gap, [1, 4])
        self.assertEqual(state.request(), encode_request(SESSION, 1, 3))
        state.ingest(Packet(SESSION, 1, 1, (b"A",)), repair=True)
        self.assertEqual(state.request(), encode_request(SESSION, 2, 2))
        state.ingest(Packet(SESSION, 2, 2, (b"B", b"C")))
        state.ingest(Packet(SESSION, 4, 1, (b"D",)))
        state.ingest(Packet(SESSION, 5, END))
        self.assertTrue(state.complete)
        self.assertEqual((state.missing, state.gap_events, state.out_of_order_packets,
                          state.duplicate_messages, state.recovered_messages), (0, 1, 2, 1, 1))
        self.assertEqual(output.getvalue(), b"".join(block(bytes([value])) for value in b"ABCD"))

    def test_heartbeat_and_end_announce_a_missing_tail(self):
        state = Assembly(SESSION, io.BytesIO(), window=2)
        state.ingest(Packet(SESSION, 2, 0))
        state.ingest(Packet(SESSION, 2, END))
        self.assertFalse(state.complete)
        self.assertEqual(state.request(), encode_request(SESSION, 1, 1))
        with self.assertRaises(ValueError):
            state.ingest(Packet(SESSION, 3, END))
        state.ingest(Packet(SESSION, 1, 1, (b"A",)), repair=True)
        self.assertTrue(state.complete)

    def test_reorder_window_and_session_guard(self):
        state = Assembly(SESSION, io.BytesIO(), window=2)
        with self.assertRaisesRegex(ValueError, "session mismatch"):
            state.ingest(Packet(b"DIFFERENT1", 1, 0))
        with self.assertRaisesRegex(ValueError, "window exceeded"):
            state.ingest(Packet(SESSION, 3, 1, (b"A",)))


class ReplaySummaryTest(unittest.TestCase):
    cli = [sys.executable, str(Path(__file__).with_name("replay.py"))]

    def receiver(self, directory, port):
        summary = directory / "receive.json"
        output = directory / "received.bin"
        proc = subprocess.Popen(
            [*self.cli, "receive", str(output), "--unicast", "--port", str(port),
             "--window-messages", "2", "--timeout", "2", "--rcvbuf", "4096",
             "--summary-json", str(summary)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        def stop():
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=5)

        self.addCleanup(stop)
        self.assertTrue(select.select([proc.stderr], [], [], 5)[0])
        self.assertEqual(proc.stderr.readline().strip(), "READY")
        return proc, summary, output

    def test_sender_and_receiver_write_opt_in_summary(self):
        from demo import port

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "source.bin"
            source.write_bytes(block(b"A") + block(b"B"))
            data_port, repair_port = port(), port()
            while data_port == repair_port:
                repair_port = port()
            receiver, receive_summary, output = self.receiver(directory, data_port)
            send_summary = directory / "send.json"
            sent = subprocess.run(
                [*self.cli, "send", str(source), "--unicast", "--dest", "127.0.0.1",
                 "--port", str(data_port), "--request-port", str(repair_port),
                 "--grace", "0", "--packet-interval", "0", "--summary-json", str(send_summary)],
                capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(sent.returncode, 0, sent.stderr)
            stdout, stderr = receiver.communicate(timeout=5)
            self.assertEqual(receiver.returncode, 0, stderr)
            self.assertEqual(output.read_bytes(), source.read_bytes())
            tx, rx = (json.loads(path.read_text()) for path in (send_summary, receive_summary))
            self.assertEqual(json.loads(sent.stderr), tx)
            self.assertEqual(json.loads(stderr), rx)
            self.assertNotIn("elapsed_seconds", json.loads(sent.stdout))
            self.assertNotIn("elapsed_seconds", json.loads(stdout))
            self.assertEqual((tx["messages_offered"], tx["messages_sent"], tx["data_packets_sent"]), (2, 2, 1))
            self.assertGreater(tx["data_send_seconds"], 0)
            self.assertLessEqual(tx["data_send_seconds"], tx["elapsed_seconds"])
            self.assertGreaterEqual(tx["send_calls_seconds"], tx["data_send_seconds"])
            self.assertEqual((rx["messages_received"], rx["messages_written"], rx["data_packets_received"]), (2, 2, 1))
            self.assertEqual(rx["rcvbuf_requested"], 4096)
            self.assertGreaterEqual(rx["rcvbuf_effective"], rx["rcvbuf_requested"])
            self.assertEqual((rx["unrecovered_messages"], rx["gap_events"], rx["duplicates"]), (0, 0, 0))
            for summary in (tx, rx):
                self.assertAlmostEqual(summary["messages_per_second"] * summary["elapsed_seconds"], 2)
                self.assertAlmostEqual(summary["packets_per_second"] * summary["elapsed_seconds"], 1)

    def test_window_overflow_preserves_output_and_emits_numbers(self):
        from demo import port

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            data_port = port()
            receiver, summary_file, output = self.receiver(directory, data_port)
            output.write_bytes(b"previous file")
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.sendto(Packet(SESSION, 4, 1, (b"D",)).encode(), ("127.0.0.1", data_port))
            _, stderr = receiver.communicate(timeout=5)
            self.assertEqual(receiver.returncode, 1, stderr)
            self.assertIn("receiver reorder window exceeded", stderr)
            summary = json.loads(summary_file.read_text())
            self.assertTrue(summary["window_exceeded"])
            self.assertFalse(summary["complete"])
            self.assertEqual(summary["status"], "failed")
            self.assertEqual(summary["messages_received"], 1)
            self.assertEqual(summary["gap_messages_observed"], 3)
            self.assertEqual(summary["observed_unrecovered"], 4)
            self.assertIsNone(summary["unrecovered_messages"])
            self.assertEqual(output.read_bytes(), b"previous file")


if __name__ == "__main__":
    unittest.main()
