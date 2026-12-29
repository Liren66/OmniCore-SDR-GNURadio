"""Exercise the real GNU Radio scheduler without opening USB or transmitting."""
import ctypes as C
import time
import unittest
from unittest.mock import patch

import numpy as np
import pmt
from gnuradio import blocks, gr

from omnicore_gr import Device, Sink, Source, _och


class LoopbackAPI:
    """Stand-in for the OCH 1.1.3 ABI with deterministic RX, backpressure, and a gap."""
    def __init__(self):
        self.version_str = "1.1.3"
        self.version_tuple = (1, 1, 3)
        self.open_count = self.close_count = 0
        self.destroyed, self.started = [], []
        self.configs, self.tx, self.tx_flags, self.tx_times = [], [], [], []
        self.rx_pos = self.sends = self.flushes = 0
        self.reject_config = False
        self.eob_count = 0
        self.counters = {}
        self.events = []

    def check(self, rc, operation):
        if rc:
            raise RuntimeError(operation)

    def last_error(self):
        return b"mock error"

    def open(self, serial, handle):
        self.open_count += 1
        handle._obj.value = 1
        return 0

    def close(self, handle):
        self.close_count += 1
        return 0

    def get_info(self, handle, info):
        info._obj.abi_version = _och.ABI_VERSION
        info._obj.serial = b"LOOPBACK"
        info._obj.rx_channels = 2
        info._obj.tx_channels = 2
        return 0

    def poll_event(self, handle, ev, timeout):
        if not self.events:
            return _och.TIMEOUT
        ev._obj.type, msg = self.events.pop(0)
        ev._obj.message = msg.encode()
        ev._obj.count = 1
        return 0

    def default_config(self, cfg):
        cfg._obj.struct_size = C.sizeof(_och.Config)

    def configure(self, handle, cfg):
        self.configs.append(_och.Config.from_buffer_copy(cfg._obj))
        return -2 if self.reject_config else 0

    def get_config(self, handle, cfg):
        return 0

    def default_stream_args(self, args, direction):
        args._obj.struct_size = C.sizeof(_och.StreamArgs)
        args._obj.transfer_bytes = 16384
        args._obj.direction = direction

    def create_stream(self, handle, args, stream):
        stream._obj.value = 10 + args._obj.direction
        return 0

    def start(self, stream):
        self.started.append(stream.value)
        return 0

    def destroy_stream(self, stream):
        self.destroyed.append(stream.value)
        return 0

    def get_stats(self, stream, stats):
        stats._obj.samples = self.rx_pos if stream.value == 10 else sum(map(len, self.tx))
        for name, value in self.counters.items():
            setattr(stats._obj, name, value)
        return 0

    def flush(self, stream, timeout):
        self.flushes += 1
        return 0

    def send_burst(self, stream, data, frames, md, accepted, timeout):
        self.sends += 1
        flags = md._obj.flags
        if not (flags & _och.TX_END_OF_BURST) and self.sends in (1, 4):
            return _och.TIMEOUT
        if flags & _och.TX_END_OF_BURST:
            n = frames
            self.eob_count += 1
        else:
            n = min(frames, 1023)
        accepted._obj.value = n
        self.tx_flags.append(flags)
        self.tx_times.append(md._obj.time_ticks)
        channels = 2 if self.configs[-1].tx_mask == 3 else 1
        raw = C.string_at(data, 8 * n * channels)
        self.tx.append(np.frombuffer(raw, np.complex64).reshape(n, channels))
        return 0

    def send(self, stream, data, frames, accepted, timeout):
        md = _och.TxMetadata(struct_size=C.sizeof(_och.TxMetadata))
        return self.send_burst(stream, data, frames, C.byref(md), accepted, timeout)

    def recv(self, stream, data, count, received, md, timeout):
        pos = self.rx_pos
        if pos >= 32:
            return _och.STOPPED
        n = min(count, 16 - pos % 16)
        idx = np.arange(pos, pos + n, dtype=np.float32)
        values = np.column_stack((idx + 1j, -idx - 2j)).astype(np.complex64)
        C.memmove(data, values.ctypes.data, values.nbytes)
        meta = md._obj
        meta.epoch, meta.tick_rate = 1 + pos // 16, 4_000_000
        meta.time_ticks = pos + (9 if pos >= 16 else 0)
        meta.flags = _och.HAS_TIME
        if pos == 0:
            meta.flags |= _och.START
        if pos == 16:
            meta.flags |= _och.DISCONTINUITY
            meta.device_dropped_samples = 9
        received._obj.value = n
        self.rx_pos += n
        return 0


class StreamingTest(unittest.TestCase):
    def setUp(self):
        self.api = LoopbackAPI()
        mock_api = patch("omnicore_gr._och.api", return_value=self.api)
        mock_api.start()
        self.addCleanup(mock_api.stop)

    def test_duplex_partial_writes_and_rx_tags(self):
        graph = gr.top_block()
        rx, tx = Source(mask=3, graph=graph), Sink(mask=3, graph=graph)
        sinks = [blocks.vector_sink_c(), blocks.vector_sink_c()]
        vals = np.arange(2051, dtype=np.float32)
        columns = (vals + 1j, -vals - 2j)
        for port, column in enumerate(columns):
            graph.connect((rx, port), sinks[port])
            graph.connect(blocks.vector_source_c(column.tolist()), (tx, port))
        graph.run()
        self.assertIsNone(rx.last_error)
        self.assertIsNone(tx.last_error)
        self.assertEqual((self.api.open_count, self.api.close_count), (1, 1))
        self.assertCountEqual(self.api.destroyed, [10, 11])
        self.assertCountEqual(self.api.started, [10, 11])
        self.assertEqual(self.api.flushes, 1)
        self.assertEqual(self.api.eob_count, 1)
        self.assertEqual((self.api.configs[0].rx_mask, self.api.configs[0].tx_mask), (3, 3))
        self.assertEqual(rx.last_stats["samples"], 32)
        sent = np.concatenate(self.api.tx)
        np.testing.assert_array_equal(sent, np.column_stack(columns))
        for port, sink in enumerate(sinks):
            np.testing.assert_array_equal(sink.data(), columns[port][:32])
            tags = {(tag.offset, pmt.symbol_to_string(tag.key)): tag.value for tag in sink.tags()}
            self.assertEqual(pmt.to_uint64(tags[16, "omnicore_ticks"]), 25)
            self.assertEqual(pmt.to_uint64(tags[16, "omnicore_device_dropped"]), 9)
            self.assertEqual(pmt.to_double(tags[0, "rx_freq"]), 100_000_000.0)

    def test_zero_prefill_opt_in(self):
        graph = gr.top_block()
        tx = Sink(mask=3, zero_prefill=True, graph=graph)
        vals = np.arange(32, dtype=np.float32)
        columns = (vals + 1j, -vals - 2j)
        for port, column in enumerate(columns):
            graph.connect(blocks.vector_source_c(column.tolist()), (tx, port))
        graph.run()
        self.assertIsNone(tx.last_error)
        sent = np.concatenate(self.api.tx)
        prefill = 16368 // 6
        np.testing.assert_array_equal(sent[:prefill], np.zeros((prefill, 2), np.complex64))
        np.testing.assert_array_equal(sent[prefill:], np.column_stack(columns))

    def test_one_sample_tx2_and_restart(self):
        tx = Sink(mask=2)
        for _ in range(2):
            graph = gr.top_block()
            graph.connect(blocks.vector_source_c([0.25j]), tx)
            graph.run()
            self.assertIsNone(tx.last_error)
        self.assertEqual((self.api.open_count, self.api.close_count), (2, 2))
        self.assertEqual(self.api.flushes, 2)
        self.assertEqual(self.api.eob_count, 2)
        self.assertEqual(self.api.configs[-1].rx_mask, 0)
        self.assertEqual(self.api.configs[-1].tx_mask, 2)
        sent = np.concatenate(self.api.tx).ravel()
        np.testing.assert_array_equal(sent, [0.25j, 0.25j])

    def test_rx_band_gain_clamping(self):
        graph = gr.top_block()
        rx = Source(mask=1, frequency=2_450_000_000, agc=0, gain1=75, graph=graph)
        graph.connect(rx, blocks.null_sink(gr.sizeof_gr_complex))
        graph.run()
        self.assertEqual(self.api.configs[0].rx_gain[0], 71)

    def test_config_error_releases_handle_and_ends_graph(self):
        self.api.reject_config = True
        graph = gr.top_block()
        rx = Source(mask=3, graph=graph)
        for port in range(2):
            graph.connect((rx, port), blocks.null_sink(gr.sizeof_gr_complex))
        with self.assertLogs("omnicore_gr", level="ERROR"):
            graph.run()
        self.assertEqual(rx.last_error, "configure")
        self.assertEqual(self.api.close_count, 1)
        self.assertEqual(self.api.started, [])

    def test_sessions_and_conflicting_settings(self):
        first, second = gr.top_block(), gr.top_block()
        rx = Source(graph=first, serial="A")
        with self.assertRaisesRegex(ValueError, "sample rate"):
            Sink(graph=first, serial="A", sample_rate=8_000_000)
        with self.assertRaisesRegex(ValueError, "precision"):
            Sink(graph=first, serial="A", iq_bits=8)
        tx = Sink(graph=first, serial="A")
        self.assertIs(rx.device, tx.device)
        self.assertIsNot(rx.device, Source(graph=second, serial="A").device)
        self.assertIsNot(rx.device, Source(graph=first, serial="B").device)
        tx.set_sample_rate(8_000_000)
        self.assertEqual(rx.device.sample_rate, 8_000_000)
        self.assertEqual(self.api.open_count, 0)

    def test_legacy_generated_python(self):
        radio = Device()
        self.assertIs(Source(radio).device, radio)
        self.assertIs(Sink(radio).device, radio)

    def test_live_warnings_while_scheduler_is_idle_and_final_delta(self):
        graph = gr.top_block()
        rx, tx = Source(graph=graph), Sink(graph=graph)
        self.api.counters = dict(device_overflows=20, device_underflows=15)
        with self.assertLogs("omnicore_gr", level="WARNING") as log:
            rx.start()
            tx.start()
            try:
                self.api.counters = dict(device_overflows=22, host_dropped_samples=17,
                                         device_underflows=18, tx_starvation_events=5)
                until = time.monotonic() + 3
                while len(log.output) < 2 and time.monotonic() < until:
                    time.sleep(0.01)
                self.assertEqual(len(log.output), 2)
                self.assertTrue(any("device_overflows=+2, host_dropped_samples/channel=+17" in m for m in log.output))
                self.assertTrue(any("device_underflows=+3, host_starvation_events=+5" in m for m in log.output))
                self.api.counters["device_underflows"] = 19
            finally:
                tx.stop()
                rx.stop()
        self.assertEqual(len(log.output), 3)
        self.assertIn("device_underflows=+1, host_starvation_events=+0", log.output[-1])

    def test_source_tiered_min_output_buffer(self):
        for rate, expected in (
            (1_000_000, 32_768),
            (4_000_000, 65_536),
            (20_000_000, 131_072),
            (47_000_000, 262_144),
            (61_440_000, 524_288),
            (122_880_000, 1_048_576),
        ):
            graph = gr.top_block()
            rx = Source(mask=1, sample_rate=rate, graph=graph)
            self.assertEqual(rx.min_output_buffer(0), expected)
            rx.set_min_output_buffer(16_384)
            self.assertEqual(rx.min_output_buffer(0), 16_384)

    def test_sink_auto_sizes_direct_upstream_and_preserves_manual_and_short_streams(self):
        graph = gr.top_block()
        rx = Source(mask=3, sample_rate=47_000_000, iq_bits=8, graph=graph)
        tx = Sink(mask=3, sample_rate=47_000_000, iq_bits=8, graph=graph)
        s0 = blocks.vector_source_c([0.1 + 0j, 0.2 + 0j])
        s1_indirect = blocks.vector_source_c([0.3 + 0j, 0.4 + 0j])
        s1_direct = blocks.copy(gr.sizeof_gr_complex)

        self.assertEqual(s0.min_output_buffer(0), -1)
        self.assertEqual(s1_direct.min_output_buffer(0), -1)
        with self.assertLogs("omnicore_gr", level="INFO") as log:
            graph.connect((rx, 0), blocks.null_sink(gr.sizeof_gr_complex))
            graph.connect((rx, 1), blocks.null_sink(gr.sizeof_gr_complex))
            graph.connect(s0, (tx, 0))
            graph.connect(s1_indirect, s1_direct, (tx, 1))
        self.assertEqual(s0.min_output_buffer(0), 262_144)
        self.assertEqual(s1_direct.min_output_buffer(0), 262_144)
        self.assertEqual(s1_indirect.min_output_buffer(0), -1)
        self.assertTrue(any("[TX BUFFER]" in m and "262144" in m for m in log.output), log.output)

        # Verify finite short stream runs cleanly with auto-sized upstream buffer.
        graph.run()
        self.assertIsNone(tx.last_error)
        sent = np.concatenate(self.api.tx)
        np.testing.assert_array_equal(sent, np.array([[0.1 + 0j, 0.3 + 0j], [0.2 + 0j, 0.4 + 0j]], dtype=np.complex64))

        # Manual user Min Output Buffer on upstream must not be overwritten, and 1-sample finite stream still works.
        self.api.tx.clear()
        graph2 = gr.top_block()
        tx2 = Sink(mask=1, sample_rate=61_440_000, graph=graph2)
        manual = blocks.vector_source_c([0.5j])
        manual.set_min_output_buffer(0, 16_384)
        graph2.connect(manual, tx2)
        self.assertEqual(manual.min_output_buffer(0), 16_384)
        graph2.run()
        self.assertIsNone(tx2.last_error)
        np.testing.assert_array_equal(np.concatenate(self.api.tx).ravel(), [0.5j])


if __name__ == "__main__":
    unittest.main()
