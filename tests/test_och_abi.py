"""Offline unit tests and real OCH shared-library ABI checks (no GNU Radio required)."""
import ctypes as C
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np


def _install_gnuradio_stubs(force=False):
    """Provide minimal in-memory gnuradio/pmt stubs when GNU Radio is not installed."""
    saved = {name: sys.modules.get(name) for name in ("gnuradio", "gnuradio.gr", "pmt")}
    if not force and "gnuradio.gr" in sys.modules and "pmt" in sys.modules:
        return saved

    class _StubTag:
        def __init__(self, offset, key, value):
            self.offset = offset
            self.key = key
            self.value = value

    pmt_mod = types.ModuleType("pmt")
    pmt_mod.PMT_T = ("bool", True)
    pmt_mod.PMT_F = ("bool", False)
    pmt_mod.PMT_NIL = None
    pmt_mod.intern = lambda s: ("sym", str(s))
    pmt_mod.is_symbol = lambda x: isinstance(x, tuple) and len(x) == 2 and x[0] == "sym"
    pmt_mod.symbol_to_string = lambda x: x[1] if isinstance(x, tuple) and x[0] == "sym" else str(x)
    def _strict_u64(x):
        if isinstance(x, tuple) and x[0] == "u64":
            return int(x[1])
        raise TypeError(f"pmt.to_uint64 expected u64, got {x!r}")

    def _strict_long(x):
        if isinstance(x, tuple) and x[0] == "long":
            return int(x[1])
        raise TypeError(f"pmt.to_long expected long, got {x!r}")

    pmt_mod.from_uint64 = lambda v: ("u64", int(v))
    pmt_mod.to_uint64 = _strict_u64
    pmt_mod.is_uint64 = lambda x: isinstance(x, tuple) and len(x) == 2 and x[0] == "u64"
    pmt_mod.from_long = lambda v: ("long", int(v))
    pmt_mod.to_long = _strict_long
    pmt_mod.from_double = lambda v: ("double", float(v))
    pmt_mod.to_double = lambda x: float(x[1]) if isinstance(x, tuple) else float(x)
    pmt_mod.make_tuple = lambda *args: ("tuple", args)
    pmt_mod.is_tuple = lambda x: isinstance(x, tuple) and len(x) == 2 and x[0] == "tuple"
    pmt_mod.tuple_ref = lambda x, i: x[1][i]
    pmt_mod.cons = lambda a, b: ("pair", a, b)
    pmt_mod.is_pair = lambda x: isinstance(x, tuple) and len(x) == 3 and x[0] == "pair"
    pmt_mod.car = lambda x: x[1]
    pmt_mod.cdr = lambda x: x[2]
    pmt_mod.is_integer = lambda x: isinstance(x, int) or (isinstance(x, tuple) and x[0] == "long")
    pmt_mod.is_dict = lambda x: isinstance(x, dict)
    pmt_mod.to_bool = lambda x: bool(x[1]) if isinstance(x, tuple) and x[0] == "bool" else bool(x)
    pmt_mod.to_python = lambda x: x[1] if isinstance(x, tuple) and len(x) == 2 and x[0] != "tuple" else x

    class _StubSyncBlock:
        def __init__(self, name="", in_sig=None, out_sig=None):
            self._name = name
            self._in_sig = list(in_sig or [])
            self._out_sig = list(out_sig or [])
            self._written = [0] * max(1, len(self._out_sig))
            self._read = [0] * max(1, len(self._in_sig))
            self._tags = {p: [] for p in range(max(1, len(self._out_sig)))}
            self._in_tags = []
            self._msg_handlers = {}
            self._min_out_buf = {}

        def name(self):
            return self._name

        def min_output_buffer(self, port=0):
            return self._min_out_buf.get(port, -1)

        def set_min_output_buffer(self, *args):
            if len(args) == 1:
                self._min_out_buf[0] = int(args[0])
            elif len(args) == 2:
                self._min_out_buf[int(args[0])] = int(args[1])
            else:
                raise TypeError("set_min_output_buffer takes 1 or 2 arguments")

        def message_port_register_in(self, port):
            self._msg_handlers.setdefault(pmt_mod.symbol_to_string(port), None)

        def set_msg_handler(self, port, fn):
            self._msg_handlers[pmt_mod.symbol_to_string(port)] = fn

        def nitems_written(self, port):
            return self._written[port]

        def nitems_read(self, port):
            return self._read[port]

        def add_item_tag(self, port, offset, key, value):
            self._tags[port].append(_StubTag(offset, key, value))

        def get_tags_in_window(self, port, start, end):
            base = self._read[port]
            return [t for t in self._in_tags if base + start <= t.offset < base + end]

    gr_mod = types.ModuleType("gnuradio.gr")
    gr_mod.sync_block = _StubSyncBlock
    gnuradio_mod = types.ModuleType("gnuradio")
    gnuradio_mod.gr = gr_mod

    sys.modules["pmt"] = pmt_mod
    sys.modules["gnuradio"] = gnuradio_mod
    sys.modules["gnuradio.gr"] = gr_mod
    return saved


def _restore_modules(saved, pop_blocks=True):
    if pop_blocks:
        sys.modules.pop("omnicore_gr.blocks", None)
    sys.modules.pop("omnicore_gr._blocks_stubbed", None)
    for name, mod in saved.items():
        if mod is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = mod


try:
    import gnuradio.gr  # noqa: F401
    import pmt  # noqa: F401
    _HAS_GNURADIO = True
except ImportError:
    _HAS_GNURADIO = False

if _HAS_GNURADIO:
    from omnicore_gr import _och
    from omnicore_gr.device import (
        MAX_EXT_LO_FREQUENCY,
        MAX_FREQUENCY,
        MAX_SAMPLE_RATE,
        MAX_STANDARD_SAMPLE_RATE,
        MIN_EXT_LO_FREQUENCY,
        MIN_FREQUENCY,
        MIN_NO_FIR_SAMPLE_RATE,
        MIN_SAMPLE_RATE,
        Device,
        clamp_rx_gain,
        multi_sync,
        quantize_tx_attenuation,
        read_ftr,
        rx_gain_max,
        validate_rf_frequency,
    )
else:
    _saved_initial = _install_gnuradio_stubs()
    try:
        from omnicore_gr import _och
        from omnicore_gr.device import (
            MAX_EXT_LO_FREQUENCY,
            MAX_FREQUENCY,
            MAX_SAMPLE_RATE,
            MAX_STANDARD_SAMPLE_RATE,
            MIN_EXT_LO_FREQUENCY,
            MIN_FREQUENCY,
            MIN_NO_FIR_SAMPLE_RATE,
            MIN_SAMPLE_RATE,
            Device,
            clamp_rx_gain,
            multi_sync,
            quantize_tx_attenuation,
            read_ftr,
            rx_gain_max,
            validate_rf_frequency,
        )
    finally:
        _restore_modules(_saved_initial)


class MockOCHAPI:
    def __init__(self, *, version="1.1.3", abi_version=1):
        self.version_str = version
        self.version_tuple = _och.parse_version(version)
        self.abi_version = abi_version
        self.open_count = 0
        self.close_count = 0
        self.configs = []
        self.started = []
        self.destroyed = []
        self.flushes = 0
        self.tx_calls = []
        self.rx_queue = []
        self.events = []
        self.counters = {}
        self.calls = []
        self.instant_timeout = False
        self.hop_prepared = None
        self.hop_armed = None
        self.hop_timing = (100.0, 20.0)
        self.hop_stopped = False
        self.multi_sync_calls = []

    def check(self, rc, operation):
        if rc:
            raise RuntimeError(f"OCH {operation} failed ({rc})")

    def version(self):
        return self.version_str.encode()

    def last_error(self):
        return b"mock error"

    def default_config(self, cfg):
        cfg._obj.struct_size = C.sizeof(_och.Config)

    def get_info(self, handle, info):
        assert info._obj.struct_size == C.sizeof(_och.DeviceInfo)
        info._obj.abi_version = self.abi_version
        info._obj.serial = b"MOCK001"
        info._obj.name = b"OmniCoreSDR"
        info._obj.rx_channels = 2
        info._obj.tx_channels = 2
        info._obj.hardware_timestamps = 1
        info._obj.max_sample_rate = 61_440_000
        return 0

    def open(self, serial, handle):
        self.open_count += 1
        handle._obj.value = 100 + self.open_count
        return 0

    def close(self, handle):
        self.close_count += 1
        return 0

    def configure(self, handle, cfg):
        self.configs.append(_och.Config.from_buffer_copy(cfg._obj))
        return 0

    def get_config(self, handle, cfg):
        return 0

    def poll_event(self, handle, ev, timeout):
        assert ev._obj.struct_size == C.sizeof(_och.Event)
        if not self.events:
            return _och.TIMEOUT
        etype, msg, count = self.events.pop(0)
        ev._obj.type = etype
        ev._obj.message = msg.encode()
        ev._obj.count = count
        return 0

    def default_stream_args(self, args, direction):
        args._obj.struct_size = C.sizeof(_och.StreamArgs)
        args._obj.direction = direction
        args._obj.transfer_bytes = 196608
        args._obj.usb_queue_depth = 32
        args._obj.host_buffer_bytes = 64 << 20

    def create_stream(self, handle, args, stream):
        self.calls.append(("create_stream", args._obj.direction, args._obj.start_flags, args._obj.num_samples))
        stream._obj.value = 10 + args._obj.direction
        return 0

    def start(self, stream):
        self.started.append(stream.value)
        return 0

    def destroy_stream(self, stream):
        self.destroyed.append(stream.value)
        return 0

    def flush(self, stream, timeout):
        self.flushes += 1
        return 0

    def get_stats(self, stream, stats):
        assert stats._obj.struct_size == C.sizeof(_och.Stats)
        for name, value in self.counters.items():
            setattr(stats._obj, name, value)
        return 0

    def send_burst(self, stream, data, frames, md, accepted, timeout):
        assert md._obj.struct_size == C.sizeof(_och.TxMetadata)
        if self.instant_timeout:
            accepted._obj.value = 0
            return _och.TIMEOUT
        channels = 2 if self.configs[-1].tx_mask == 3 else 1
        raw = C.string_at(data, 8 * frames * channels)
        arr = np.frombuffer(raw, np.complex64).reshape(frames, channels).copy()
        self.tx_calls.append((md._obj.flags, md._obj.time_ticks, arr))
        accepted._obj.value = frames
        return 0

    def recv(self, stream, data, count, received, md, timeout):
        assert md._obj.struct_size == C.sizeof(_och.Metadata)
        if self.instant_timeout:
            received._obj.value = 0
            return _och.TIMEOUT
        if not self.rx_queue:
            return _och.STOPPED
        arr, flags, epoch, ticks = self.rx_queue.pop(0)
        n = min(count, len(arr))
        C.memmove(data, arr[:n].ctypes.data, arr[:n].nbytes)
        md._obj.flags = flags
        md._obj.epoch = epoch
        md._obj.time_ticks = ticks
        md._obj.tick_rate = self.configs[-1].sample_rate if self.configs else 4_000_000
        received._obj.value = n
        return 0

    def rx_command(self, stream, flags, time_ticks, num_samples):
        self.calls.append(("rx_command", flags, time_ticks, num_samples))
        return 0

    def set_reference_source(self, handle, source):
        self.calls.append(("set_reference_source", source))
        return 0

    def get_reference_status(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.ReferenceStatus)
        st._obj.source = 1
        st._obj.source_known = 1
        return 0

    def set_rx_lo_source(self, handle, source):
        self.calls.append(("set_rx_lo_source", source))
        return 0

    def set_tx_lo_source(self, handle, source):
        self.calls.append(("set_tx_lo_source", source))
        return 0

    def get_lo_source(self, handle, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.LoSourceConfig)
        return 0

    def set_rx_dc_correction(self, handle, enabled):
        self.calls.append(("set_rx_dc_correction", enabled))
        return 0

    def set_rx_iq_correction(self, handle, enabled):
        self.calls.append(("set_rx_iq_correction", enabled))
        return 0

    def get_rx_correction(self, handle, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.RxCorrectionConfig)
        cfg._obj.dc_enabled = 1
        cfg._obj.iq_enabled = 1
        return 0

    def set_pps_enabled(self, handle, enabled):
        self.calls.append(("set_pps_enabled", enabled))
        return 0

    def get_time(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.TimeStatus)
        st._obj.capable = 1
        st._obj.valid = 1
        st._obj.now = 123456
        return 0

    def set_time(self, handle, ticks, at_next_pps):
        self.calls.append(("set_time", ticks, at_next_pps))
        return 0

    def set_time_source(self, handle, source):
        self.calls.append(("set_time_source", source))
        return 0

    def default_sync_config(self, cfg):
        cfg._obj.struct_size = C.sizeof(_och.SyncConfig)
        cfg._obj.trig_width = 80

    def get_sync_status(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.SyncStatus)
        st._obj.capable = 1
        return 0

    def set_sync(self, handle, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.SyncConfig)
        return 0

    def sync_trigger(self, handle, mode):
        self.calls.append(("sync_trigger", mode))
        return 0

    def sync_clear(self, handle):
        self.calls.append(("sync_clear",))
        return 0

    def mcs_step(self, handle, step):
        self.calls.append(("mcs_step", step))
        return 0

    def default_multi_sync_args(self, args):
        args._obj.struct_size = C.sizeof(_och.MultiSyncArgs)
        args._obj.mode = _och.SYNC_CHAIN
        args._obj.mcs = 1
        args._obj.lock_timeout_ms = 15000

    def multi_sync(self, handles, count, args, results):
        for i in range(count):
            assert results[i].struct_size == C.sizeof(_och.MultiSyncResult)
            results[i].locked = 1
            results[i].time_valid = 1
            results[i].time_at_sync = args._obj.start_time
        self.multi_sync_calls.append((count, args._obj.mode, args._obj.start_time))
        return 0

    def default_hop_plan(self, plan):
        plan._obj.struct_size = C.sizeof(_och.HopPlan)
        plan._obj.flags = _och.HOP_LOOP | _och.HOP_RX_EN | _och.HOP_TX_EN
        plan._obj.spi_div = 4

    def hop_plan_set_timing(self, plan, rate, dwell_us, guard_us, timing):
        assert timing._obj.struct_size == C.sizeof(_och.HopTiming)
        timing._obj.sample_rate_hz = rate
        timing._obj.dwell_us = dwell_us
        timing._obj.guard_us = guard_us
        timing._obj.hops_per_second = 1e6 / dwell_us
        return 0

    def hop_prepare(self, handle, plan, rx_out, tx_out):
        assert plan._obj.struct_size == C.sizeof(_och.HopPlan)
        self.hop_prepared = (plan._obj.rx_channel_count, plan._obj.tx_channel_count, plan._obj.step_count)
        if rx_out:
            for i in range(plan._obj.rx_channel_count):
                assert rx_out[i].struct_size == C.sizeof(_och.HopChannel)
                rx_out[i].has_raw = 1
        return 0

    def hop_arm(self, handle, start_ticks, flags, dwell_ticks, guard_ticks, spi_div):
        self.hop_armed = (start_ticks, flags)
        return 0

    def hop_set_timing(self, handle, dwell_us, guard_us, timing):
        assert timing._obj.struct_size == C.sizeof(_och.HopTiming)
        self.hop_timing = (dwell_us, guard_us)
        timing._obj.dwell_us = dwell_us
        timing._obj.guard_us = guard_us
        return 0

    def hop_get_timing(self, handle, timing):
        assert timing._obj.struct_size == C.sizeof(_och.HopTiming)
        timing._obj.dwell_us, timing._obj.guard_us = self.hop_timing
        return 0

    def hop_get_status(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.HopStatus)
        st._obj.capable = 1
        st._obj.running = 1 if self.hop_armed and not self.hop_stopped else 0
        return 0

    def hop_stop(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.HopStatus)
        self.hop_stopped = True
        return 0

    def command(self, handle, cmd, reply, capacity, timeout):
        text = cmd.decode(errors="replace")
        self.calls.append(("command", text))
        resp = f"ok:{text}".encode()
        C.memmove(reply, resp, min(len(resp), capacity - 1))
        return 0

    def get_clock(self, handle, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.ClockConfig)
        cfg._obj.reference_hz = 40_000_000
        cfg._obj.rx_hz[5] = self.configs[-1].sample_rate if self.configs else 4_000_000
        cfg._obj.tx_hz[5] = cfg._obj.rx_hz[5]
        return 0

    def get_fir(self, handle, direction, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.FirConfig)
        st = getattr(self, "_fir_state", {}).get(direction, (1, 16, 0, 0, [32767] + [0] * 15))
        cfg._obj.direction = direction
        cfg._obj.channel_mask = 3
        cfg._obj.factor, cfg._obj.tap_count, cfg._obj.gain_db, cfg._obj.enabled, coefs = st
        cfg._obj.verified = 1
        for i, v in enumerate(coefs):
            cfg._obj.coefficients[i] = v
        return 0

    def set_fir(self, handle, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.FirConfig)
        c = cfg._obj
        coefs = [int(c.coefficients[i]) for i in range(c.tap_count)]
        if not hasattr(self, "_fir_state"):
            self._fir_state = {}
        self._fir_state[c.direction] = (c.factor, c.tap_count, c.gain_db, c.enabled, coefs)
        self.calls.append(("set_fir", c.direction, c.factor, c.tap_count, c.gain_db, c.enabled))
        return 0

    def set_fir_enabled(self, handle, rx_en, tx_en):
        if not hasattr(self, "_fir_state"):
            self._fir_state = {}
        for d, en in ((0, rx_en), (1, tx_en)):
            prev = self._fir_state.get(d, (1, 16, 0, 0, [32767] + [0] * 15))
            self._fir_state[d] = (prev[0], prev[1], prev[2], en, prev[4])
        self.calls.append(("set_fir_enabled", rx_en, tx_en))
        return 0

    def get_rx_rssi(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.RxRssi)
        st._obj.enabled = 1
        st._obj.valid[0] = 1
        st._obj.rssi_db[0] = -42.5
        return 0

    def set_rx_rssi_enabled(self, handle, enabled):
        self.calls.append(("set_rx_rssi_enabled", enabled))
        return 0

    def get_pps_status(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.PpsStatus)
        st._obj.available = 1
        return 0

    def get_vcxo_status(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.VcxoStatus)
        st._obj.bridge_alive = 1
        return 0

    def get_power_status(self, handle, st, timeout):
        assert st._obj.struct_size == C.sizeof(_och.PowerStatus)
        st._obj.snapshot_valid = 1
        st._obj.supports_3a = 1
        return 0

    def get_core_temperature(self, handle, st):
        assert st._obj.struct_size == C.sizeof(_och.CoreTemperature)
        st._obj.valid = 1
        st._obj.milli_celsius = 51250
        return 0

    def default_uhsif_train_args(self, args):
        args._obj.struct_size = C.sizeof(_och.UhsifTrainArgs)
        args._obj.flags = (
            _och.UHSIF_TRAIN_APPLY
            | _och.UHSIF_TRAIN_KEEP_DEFAULT_IF_ALL_PASS
            | _och.UHSIF_TRAIN_CHECK_RX
        )

    def uhsif_get_delay(self, handle, cfg):
        assert cfg._obj.struct_size == C.sizeof(_och.UhsifDelayConfig)
        cfg._obj.capable = 1
        cfg._obj.default_tap = _och.UHSIF_DEFAULT_TAP
        cfg._obj.global_tap = _och.UHSIF_DEFAULT_TAP
        return 0

    def uhsif_reset_delay(self, handle):
        self.calls.append(("uhsif_reset_delay",))
        return 0

    def uhsif_train(self, handle, args, res):
        assert args._obj.struct_size == C.sizeof(_och.UhsifTrainArgs)
        assert res._obj.struct_size == C.sizeof(_och.UhsifTrainResult)
        self.calls.append(("uhsif_train", args._obj.per_bit, args._obj.flags))
        res._obj.verified = 1
        res._obj.kept_default = 1
        res._obj.global_selected_tap = _och.UHSIF_DEFAULT_TAP
        res._obj.rx_passed = 1
        return 0


class OchBindingAndABITests(unittest.TestCase):
    def test_parse_version_and_gating(self):
        self.assertEqual(_och.parse_version("0.7.2"), (0, 7, 2))
        self.assertEqual(_och.parse_version("0.9.1"), (0, 9, 1))
        self.assertEqual(_och.parse_version("1.0.2"), (1, 0, 2))
        self.assertEqual(_och.parse_version("1.2.3-rc1"), (1, 2, 3))
        with self.assertRaises(ValueError):
            _och.parse_version("invalid")

        class FakeCDLL:
            def __init__(self, ver):
                self._ver = ver

            def __getattr__(self, name):
                if name == "och_version":
                    fn = lambda: self._ver.encode()
                    return fn
                fn = lambda *args: 0
                return fn

        for ok_ver in ("0.7.0", "0.7.2", "0.9.1", "1.0.1", "1.0.3", "1.1.0", "1.1.1", "1.1.2", "1.1.3", "1.9.0"):
            with patch("omnicore_gr._och.library_path", return_value="mock.dll"), \
                 patch("omnicore_gr._och.C.CDLL", return_value=FakeCDLL(ok_ver)):
                api = _och.API()
                self.assertEqual(api.version_str, ok_ver)
                self.assertFalse(hasattr(api, "finish_tx"))

        with patch("omnicore_gr._och.library_path", return_value="mock.dll"), \
             patch("omnicore_gr._och.C.CDLL", return_value=FakeCDLL("0.6.9")):
            with self.assertRaisesRegex(RuntimeError, "0.7.0"):
                _och.API()

    def test_cross_platform_library_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Linux: /usr/local/bin/och -> /opt/omnicore/1.0.2/bin/och
            opt_bin = root / "opt" / "omnicore" / "1.0.2" / "bin"
            opt_lib = root / "opt" / "omnicore" / "1.0.2" / "lib"
            opt_bin.mkdir(parents=True)
            opt_lib.mkdir(parents=True)
            och_bin = opt_bin / "och"
            och_bin.write_text("#!/bin/sh\n")
            so_file = opt_lib / "libomnicore.so.1"
            so_file.write_bytes(b"")
            dylib_file = opt_lib / "libomnicore.1.dylib"
            dylib_file.write_bytes(b"")

            self.assertEqual(
                _och.library_path(platform="linux", env={}, which=lambda _: str(och_bin)),
                str(so_file),
            )
            self.assertEqual(
                _och.library_path(platform="darwin", env={}, which=lambda _: str(och_bin)),
                str(dylib_file),
            )

            # Windows: ProgramFiles/OmniCore Host/bin/omnicore.dll
            win_bin = root / "Program Files" / "OmniCore Host" / "bin"
            win_bin.mkdir(parents=True)
            dll_file = win_bin / "omnicore.dll"
            dll_file.write_bytes(b"")
            self.assertEqual(
                _och.library_path(
                    platform="win32",
                    env={"ProgramFiles": str(root / "Program Files")},
                    which=lambda _: None,
                ),
                str(dll_file),
            )

            # Explicit OMNICORE_LIBRARY override
            self.assertEqual(
                _och.library_path(platform="linux", env={"OMNICORE_LIBRARY": str(so_file)}, which=lambda _: None),
                str(so_file.resolve()),
            )

    def test_real_och_shared_library_abi_if_installed(self):
        path = _och.library_path()
        if not Path(path).is_file():
            self.skipTest(f"OmniCore Host library not installed on this machine ({path})")
        _och.api.cache_clear()
        api = _och.api()
        self.assertGreaterEqual(api.version_tuple, (0, 7, 0))
        self.assertFalse(hasattr(api, "finish_tx"))

        # Verify exact ABI struct sizes against och.h on 64-bit
        expected_sizes = {
            _och.DeviceInfo: 444,
            _och.Config: 104,
            _och.StreamArgs: 64,
            _och.Metadata: 64,
            _och.TxMetadata: 16,
            _och.TimeStatus: 80,
            _och.Stats: 128,
            _och.Event: 568,
            _och.RxCorrectionConfig: 32,
            _och.LoSourceConfig: 64,
            _och.ReferenceStatus: 96,
            _och.SyncStatus: 104,
            _och.SyncConfig: 48,
            _och.MultiSyncArgs: 64,
            _och.MultiSyncResult: 64,
            _och.HopTiming: 104,
            _och.HopChannel: 80,
            _och.HopStep: 12,
            _och.HopPlan: 88,
            _och.HopStatus: 112,
            _och.FirConfig: 320,
            _och.ClockConfig: 88,
            _och.PpsStatus: 96,
            _och.VcxoStatus: 112,
            _och.PowerStatus: 64,
            _och.CoreTemperature: 32,
            _och.RxRssi: 56,
            _och.UhsifDelayConfig: 76,
            _och.UhsifTrainArgs: 48,
            _och.UhsifTrainResult: 532,
        }
        for cls, size in expected_sizes.items():
            self.assertEqual(C.sizeof(cls), size, f"Size mismatch for {cls.__name__}")

        cfg = _och.Config()
        api.default_config(C.byref(cfg))
        self.assertEqual(cfg.struct_size, C.sizeof(_och.Config))

        if api.default_uhsif_train_args is not None:
            uargs = _och.UhsifTrainArgs()
            api.default_uhsif_train_args(C.byref(uargs))
            self.assertEqual(uargs.struct_size, C.sizeof(_och.UhsifTrainArgs))

        args = _och.StreamArgs()
        api.default_stream_args(C.byref(args), _och.RX)
        self.assertEqual(args.struct_size, C.sizeof(_och.StreamArgs))
        self.assertEqual(args.format, _och.SC16)

        scfg = _och.SyncConfig()
        api.default_sync_config(C.byref(scfg))
        self.assertEqual(scfg.struct_size, C.sizeof(_och.SyncConfig))

        margs = _och.MultiSyncArgs()
        api.default_multi_sync_args(C.byref(margs))
        self.assertEqual(margs.struct_size, C.sizeof(_och.MultiSyncArgs))

        if api.default_hop_plan is not None:
            hplan = _och.HopPlan()
            api.default_hop_plan(C.byref(hplan))
            self.assertEqual(hplan.struct_size, C.sizeof(_och.HopPlan))
            htiming = _och.HopTiming(struct_size=C.sizeof(_och.HopTiming))
            api.check(api.hop_plan_set_timing(C.byref(hplan), 30_720_000, 100.0, 20.0, C.byref(htiming)), "hop_plan_set_timing")
            self.assertGreater(htiming.hops_per_second, 9000.0)

        count = _och.Size()
        api.check(api.list(None, 0, C.byref(count)), "list")
        if count.value > 0:
            infos = (_och.DeviceInfo * count.value)()
            for i in range(count.value):
                infos[i].struct_size = C.sizeof(_och.DeviceInfo)
            api.check(api.list(infos, count.value, C.byref(count)), "list")
            self.assertEqual(infos[0].abi_version, _och.ABI_VERSION)


class DeviceControlAndBlockTests(unittest.TestCase):
    def setUp(self):
        self.api = MockOCHAPI()
        self.api_patch = patch("omnicore_gr._och.api", return_value=self.api)
        self.api_patch.start()
        self.addCleanup(self.api_patch.stop)

    def test_rf_clamping_and_rate_bounds(self):
        self.assertEqual(MIN_FREQUENCY, 47_000_000)
        self.assertEqual(MAX_FREQUENCY, 6_200_000_000)
        self.assertEqual(MIN_EXT_LO_FREQUENCY, 70_000_000)
        self.assertEqual(MAX_EXT_LO_FREQUENCY, 4_000_000_000)

        self.assertEqual(rx_gain_max(47_000_000), 73)
        self.assertEqual(rx_gain_max(1_000_000_000), 73)
        self.assertEqual(rx_gain_max(2_450_000_000), 71)
        self.assertEqual(rx_gain_max(5_200_000_000), 62)
        self.assertEqual(rx_gain_max(6_200_000_000), 62)

        self.assertEqual(validate_rf_frequency(47_000_000, "internal"), 47_000_000)
        self.assertEqual(validate_rf_frequency(6_200_000_000, "internal"), 6_200_000_000)
        with self.assertRaises(ValueError):
            validate_rf_frequency(46_999_999, "internal")
        with self.assertRaises(ValueError):
            validate_rf_frequency(6_200_000_001, "internal")
        self.assertEqual(validate_rf_frequency(70_000_000, "external"), 70_000_000)
        self.assertEqual(validate_rf_frequency(4_000_000_000, "external"), 4_000_000_000)
        with self.assertRaises(ValueError):
            validate_rf_frequency(47_000_000, "external")
        with self.assertRaises(ValueError):
            validate_rf_frequency(4_000_000_001, "external")

        self.assertEqual(clamp_rx_gain(75, 2_450_000_000), (71, True))
        self.assertEqual(clamp_rx_gain(70, 5_200_000_000), (62, True))
        self.assertEqual(clamp_rx_gain(-10, 100_000_000), (-3, True))
        self.assertEqual(clamp_rx_gain(30, 100_000_000), (30, False))

        self.assertEqual(quantize_tx_attenuation(10.12), (10.0, True))
        self.assertEqual(quantize_tx_attenuation(10.25), (10.25, False))
        self.assertEqual(quantize_tx_attenuation(95.0), (89.75, True))
        self.assertEqual(quantize_tx_attenuation(-1.0), (0.0, True))

        with self.assertRaises(ValueError):
            Device(sample_rate=MIN_SAMPLE_RATE - 1)
        self.assertEqual(MIN_SAMPLE_RATE, 520_834)
        self.assertEqual(MIN_NO_FIR_SAMPLE_RATE, 2_083_334)
        dev = Device(sample_rate=MIN_SAMPLE_RATE)
        self.assertEqual(dev.sample_rate, MIN_SAMPLE_RATE)
        with self.assertRaisesRegex(ValueError, "fir_mode='auto'"):
            Device(sample_rate=1_000_000, fir_mode="off")
        self.assertEqual(MAX_STANDARD_SAMPLE_RATE, 61_440_000)
        self.assertEqual(MAX_SAMPLE_RATE, 122_880_000)
        dev.set_sample_rate(MAX_SAMPLE_RATE)
        self.assertEqual(dev.sample_rate, MAX_SAMPLE_RATE)
        with self.assertRaises(ValueError):
            dev.set_sample_rate(MAX_SAMPLE_RATE + 1)

    def test_och_110_overclock_all_mode_iq8_and_uhsif(self):
        saved = _install_gnuradio_stubs(force=True)
        try:
            import importlib.util
            blocks_path = Path(__file__).resolve().parent.parent / "omnicore_gr" / "blocks.py"
            spec = importlib.util.spec_from_file_location("omnicore_gr._blocks_stubbed_111", blocks_path)
            blocks_mod = importlib.util.module_from_spec(spec)
            sys.modules["omnicore_gr._blocks_stubbed_111"] = blocks_mod
            spec.loader.exec_module(blocks_mod)

            class _Graph:
                def connect(self, *points):
                    pass

            # 1) 122.88 MS/s 1R1T 8-bit full duplex succeeds on OCH 1.1.1 and gets 1M buffer tier
            g1 = _Graph()
            rx_oc = blocks_mod.Source(mask=1, sample_rate=122_880_000, iq_bits=8, graph=g1)
            tx_oc = blocks_mod.Sink(mask=2, sample_rate=122_880_000, iq_bits=8, graph=g1)
            self.assertEqual(rx_oc.min_output_buffer(0), 1_048_576)
            rx_oc.start()
            tx_oc.start()
            self.assertIsNone(rx_oc.last_error)
            self.assertIsNone(tx_oc.last_error)
            self.assertEqual(self.api.configs[-1].sample_rate, 122_880_000)
            self.assertEqual(self.api.configs[-1].usb_iq_bits, 8)
            self.assertEqual((self.api.configs[-1].rx_mask, self.api.configs[-1].tx_mask), (1, 2))
            tx_oc.stop()
            rx_oc.stop()

            # 2) > 61.44 MS/s rejects dual-channel mask=3 immediately (both on init and runtime set_sample_rate)
            with self.assertRaisesRegex(ValueError, "1R1T"):
                blocks_mod.Source(mask=3, sample_rate=80_000_000, graph=_Graph())
            g2 = _Graph()
            rx_2r = blocks_mod.Source(mask=3, sample_rate=61_440_000, iq_bits=8, graph=g2)
            with self.assertRaisesRegex(ValueError, "1R1T"):
                rx_2r.set_sample_rate(80_000_000)
            self.assertEqual(rx_2r.device.sample_rate, 61_440_000)

            # 3) Legacy OCH (< 1.1.0) rejects > 61.44 MS/s and non-2T2R 8-bit with clear version message
            self.api.version_str = "1.0.3"
            self.api.version_tuple = (1, 0, 3)
            rx_legacy_oc = blocks_mod.Source(mask=1, sample_rate=100_000_000, graph=_Graph())
            rx_legacy_oc.start()
            self.assertIn("1.1.0", rx_legacy_oc.last_error)
            rx_legacy_iq8 = blocks_mod.Source(mask=1, sample_rate=20_000_000, iq_bits=8, graph=_Graph())
            rx_legacy_iq8.start()
            self.assertIn("1.1.0", rx_legacy_iq8.last_error)

            # 3b) OCH 1.1.2 extended internal LO (47 MHz..6.2 GHz) + EXT_LO (70 MHz..4 GHz) + legacy <1.1.2 check
            self.api.version_str = "1.1.1"
            self.api.version_tuple = (1, 1, 1)
            rx_legacy_lo = blocks_mod.Source(mask=1, frequency=47_000_000, graph=_Graph())
            rx_legacy_lo.start()
            self.assertIn("1.1.2", rx_legacy_lo.last_error)

            self.api.version_str = "1.1.3"
            self.api.version_tuple = (1, 1, 3)
            g_lo = _Graph()
            rx_47m = blocks_mod.Source(mask=1, frequency=47_000_000, agc=0, gain1=73, graph=g_lo)
            tx_62g = blocks_mod.Sink(mask=1, frequency=6_200_000_000, attenuation1=40.0, graph=g_lo)
            rx_47m.start()
            tx_62g.start()
            self.assertIsNone(rx_47m.last_error)
            self.assertIsNone(tx_62g.last_error)
            self.assertEqual(self.api.configs[-1].rx_frequency, 47_000_000)
            self.assertEqual(self.api.configs[-1].tx_frequency, 6_200_000_000)
            with self.assertRaisesRegex(ValueError, "70 MHz..4 GHz"):
                rx_47m.device.set_rx_lo_source("external")
            with self.assertRaisesRegex(ValueError, "47 MHz..6.2 GHz"):
                rx_47m.set_rf(46_900_000, 3_000_000, 0, 30, 30)
            with self.assertRaisesRegex(ValueError, "47 MHz..6.2 GHz"):
                tx_62g.set_rf(6_200_100_000, 3_000_000, 40.0, 40.0)
            with self.assertRaisesRegex(ValueError, "70 MHz..4 GHz"):
                blocks_mod.Source(mask=1, frequency=47_000_000, lo_source="external", graph=_Graph())
            tx_62g.stop()
            rx_47m.stop()

            # Hop channels also accept 47 MHz and 6.2 GHz and reject out-of-range frequencies
            dev_hop = Device(sample_rate=30_720_000)
            blocks_mod.Source(dev_hop, mask=1)
            dev_hop.hop_prepare(
                rx_channels=[(47_000_000, 30), (6_200_000_000, 30)],
                tx_channels=[(47_000_000, 40), (6_200_000_000, 40)],
                steps=[(0, 0), (1, 1)],
            )
            with self.assertRaisesRegex(ValueError, "47 MHz..6.2 GHz"):
                dev_hop.hop_prepare(rx_channels=[(46_000_000, 30)], steps=[(0, _och.HOP_SKIP_ID)])
            dev_hop.close()

            # 3c) OCH 1.1.3 auto-FIR, 520.834 kS/s low rates, fir_mode='off', set_fir, and .ftr loader
            self.api.version_str = "1.1.2"
            self.api.version_tuple = (1, 1, 2)
            rx_low_legacy = blocks_mod.Source(mask=1, sample_rate=1_000_000, graph=_Graph())
            rx_low_legacy.start()
            self.assertIn("1.1.3", rx_low_legacy.last_error)

            self.api.version_str = "1.1.3"
            self.api.version_tuple = (1, 1, 3)
            rx_1m = blocks_mod.Source(mask=1, sample_rate=1_000_000, graph=_Graph())
            self.assertEqual(rx_1m.min_output_buffer(0), 32_768)
            rx_1m.start()
            self.assertIsNone(rx_1m.last_error)
            self.assertEqual(self.api.configs[-1].sample_rate, 1_000_000)
            rx_1m.stop()

            # fir_mode='off' on OCH 1.1.3 automatically disables auto-FIR (set_fir_enabled(0, 0))
            self.api.calls.clear()
            rx_nofir = blocks_mod.Source(mask=1, sample_rate=4_000_000, fir_mode="off", graph=_Graph())
            rx_nofir.start()
            self.assertIsNone(rx_nofir.last_error)
            self.assertIn(("set_fir_enabled", 0, 0), self.api.calls)
            with self.assertRaisesRegex(ValueError, "fir_mode='auto'"):
                rx_nofir.set_sample_rate(1_000_000)
            rx_nofir.stop()

            # Custom FTR parsing & Device.load_ftr / set_fir
            ftr_2col = (
                "# Test 16-tap 2x FIR\n"
                "TX 3 GAIN 0 INT 2\n"
                "RX 3 GAIN -6 DEC 2\n"
                + "\n".join(["1000, -500"] * 16)
            )
            parsed = read_ftr(ftr_2col)
            self.assertEqual(parsed["tx"]["factor"], 2)
            self.assertEqual(parsed["rx"]["gain_db"], -6)
            self.assertEqual(parsed["rx"]["tap_count"], 16)

            ftr_profile = "RTX 983040000 245760000 122880000 61440000 30720000 15360000\n" + (
                "TX 3 GAIN 0 INT 2\n" + "\n".join(["1024"] * 16)
            )
            with self.assertRaisesRegex(ValueError, "coefficients_only=True"):
                read_ftr(ftr_profile)
            parsed_co = read_ftr(ftr_profile, coefficients_only=True)
            self.assertEqual(parsed_co["ignored_profile_fields"], ["RTX"])

            dev_fir = Device(sample_rate=10_000_000)
            rx_fir_blk = blocks_mod.Source(dev_fir, mask=1)
            self.assertIs(rx_fir_blk.device, dev_fir)
            self.api.calls.clear()
            dev_fir.load_ftr(ftr_2col, enable=True)
            self.assertIn(("set_fir", 0, 2, 16, -6, 0), self.api.calls)
            self.assertIn(("set_fir", 1, 2, 16, 0, 0), self.api.calls)
            self.assertIn(("set_fir_enabled", 1, 1), self.api.calls)
            self.assertEqual(len(dev_fir.get_fir("rx")["coefficients"]), 16)
            rx_fir_blk._handle_command({"fir_enabled": False})
            self.assertEqual(self.api.calls[-1], ("set_fir_enabled", 0, 0))
            dev_fir.close()

            # 4) Device.command, diagnostics, and UHSIF training wrappers
            dev = Device(sample_rate=30_720_000)
            rx_dummy = blocks_mod.Source(dev, mask=1)
            self.assertIs(rx_dummy.device, dev)
            self.assertEqual(dev.command("system_info?"), "ok:system_info?")
            self.assertEqual(dev.get_clock()["reference_hz"], 40_000_000)
            self.assertEqual(dev.get_fir("rx")["enabled"], 0)
            dev.set_fir_enabled(False, False)
            dev.set_rx_rssi_enabled(True)
            self.assertEqual(dev.get_rx_rssi()["rssi_db"][0], -42.5)
            self.assertEqual(dev.get_pps_status()["available"], 1)
            self.assertEqual(dev.get_vcxo_status()["bridge_alive"], 1)
            self.assertEqual(dev.get_power_status()["supports_3a"], 1)
            self.assertEqual(dev.get_core_temperature()["milli_celsius"], 51250)
            self.assertEqual(dev.uhsif_get_delay()["default_tap"], 24)
            ures = dev.uhsif_train(per_bit=True, check_rx=True)
            self.assertEqual(ures["verified"], 1)
            self.assertEqual(ures["rx_passed"], 1)
            dev.uhsif_reset_delay()
            dev.close()
        finally:
            sys.modules.pop("omnicore_gr._blocks_stubbed_111", None)
            _restore_modules(saved, pop_blocks=False)

    def test_abi_mismatch_rejected_on_open(self):
        self.api.abi_version = 2
        dev = Device()
        with self.assertRaisesRegex(RuntimeError, "ABI 1"):
            dev.open()
        self.assertEqual(self.api.close_count, 1)

    def test_device_events_sync_and_hopping(self):
        dev1 = Device(serial="A", sample_rate=30_720_000, reference_source="external", time_source="external")
        dev2 = Device(serial="B", sample_rate=30_720_000)

        class _DummyBlock:
            direction = _och.RX

            def apply_config(self, cfg):
                cfg.rx_mask = 1

        dev1.register(_DummyBlock())
        dev2.register(_DummyBlock())

        self.api.events.append((_och.EVENT_TX_ERROR, "tx failed", 1))
        self.api.events.append((_och.EVENT_TX_BURST_ACK, "ack", 1))
        with self.assertLogs("omnicore_gr", level="ERROR") as log:
            dev1.open()
            self.assertTrue(dev1.wait_tx_burst_ack(1.0))
        self.assertTrue(any("tx_error" in m for m in log.output))

        res = multi_sync([dev1, dev2], mode="common", start_time=42)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["time_at_sync"], 42)
        self.assertEqual(self.api.multi_sync_calls[0], (2, _och.SYNC_COMMON, 42))

        prep = dev1.hop_prepare(
            rx_channels=[(1_000_000_000, 30), (2_400_000_000, 30)],
            tx_channels=[(1_000_000_000, 20)],
            steps=[(0, 0), (1, 0)],
            dwell_us=100.0,
            guard_us=20.0,
            readback=True,
        )
        self.assertEqual(self.api.hop_prepared, (2, 1, 2))
        self.assertTrue(prep["rx_dict"][0]["has_raw"])
        dev1.hop_arm(now=True)
        self.assertEqual(self.api.hop_armed, (0, _och.HOP_ARM_NOW))
        t = dev1.hop_set_timing(50.0, 10.0)
        self.assertEqual(t["dwell_us"], 50.0)
        self.assertEqual(dev1.hop_status()["running"], 1)
        dev1.hop_stop()
        self.assertTrue(self.api.hop_stopped)

        dev1.close()
        dev2.close()

    def test_blocks_tx_no_zero_prefill_tags_and_commands(self):
        saved = _install_gnuradio_stubs(force=True)
        try:
            import importlib.util
            import pmt
            blocks_path = Path(__file__).resolve().parent.parent / "omnicore_gr" / "blocks.py"
            spec = importlib.util.spec_from_file_location("omnicore_gr._blocks_stubbed", blocks_path)
            blocks_mod = importlib.util.module_from_spec(spec)
            sys.modules["omnicore_gr._blocks_stubbed"] = blocks_mod
            spec.loader.exec_module(blocks_mod)
            Source, Sink = blocks_mod.Source, blocks_mod.Sink

            class _Graph:
                pass

            # 1) Untaggged 1-sample TX without zero prefill -> exact 1 sample sent with SOB|EOB
            tx = Sink(mask=2, attenuation1=10.12, graph=_Graph())
            tx.start()
            consumed = tx.work([np.array([0.25j], dtype=np.complex64)], [])
            self.assertEqual(consumed, 1)
            tx.stop()
            self.assertIsNone(tx.last_error)
            self.assertEqual(len(self.api.tx_calls), 1)
            flags, _, arr = self.api.tx_calls[0]
            self.assertEqual(flags, _och.TX_START_OF_BURST | _och.TX_END_OF_BURST)
            np.testing.assert_array_equal(arr.ravel(), [0.25j])
            self.assertEqual(self.api.flushes, 1)
            self.assertEqual(self.api.configs[-1].tx_attenuation[0], 10.0)

            # 2) Opt-in zero_prefill=True
            self.api.tx_calls.clear()
            tx2 = Sink(mask=1, zero_prefill=True, graph=_Graph())
            tx2.start()
            tx2.work([np.array([0.5 + 0j, 0.25 + 0j], dtype=np.complex64)], [])
            tx2.stop()
            all_tx = np.concatenate([c[2] for c in self.api.tx_calls]).ravel()
            prefill_len = (196608 // 16384) * (16368 // 3)
            self.assertEqual(len(all_tx), prefill_len + 2)
            np.testing.assert_array_equal(all_tx[:prefill_len], np.zeros(prefill_len, dtype=np.complex64))
            np.testing.assert_array_equal(all_tx[prefill_len:], [0.5 + 0j, 0.25 + 0j])

            # 3) Tagged TX burst (tx_time + tx_eob)
            self.api.tx_calls.clear()
            tx3 = Sink(mask=1, sample_rate=4_000_000, graph=_Graph())
            tx3.start()
            Tag = type("T", (), {})
            t_time = Tag()
            t_time.offset, t_time.key, t_time.value = 0, pmt.intern("tx_time"), pmt.make_tuple(pmt.from_uint64(2), pmt.from_double(0.5))
            t_eob = Tag()
            t_eob.offset, t_eob.key, t_eob.value = 3, pmt.intern("tx_eob"), pmt.PMT_T
            tx3._in_tags = [t_time, t_eob]
            samples = np.array([1 + 0j, 2 + 0j, 3 + 0j, 4 + 0j, 5 + 0j], dtype=np.complex64)
            self.assertEqual(tx3.work([samples], []), 5)
            tx3.stop()
            first_flags, first_ticks, first_arr = self.api.tx_calls[0]
            self.assertEqual(first_flags, _och.TX_HAS_TIME | _och.TX_START_OF_BURST | _och.TX_END_OF_BURST)
            self.assertEqual(first_ticks, 10_000_000)
            np.testing.assert_array_equal(first_arr.ravel(), [1 + 0j, 2 + 0j, 3 + 0j, 4 + 0j])
            last_flags, _, last_arr = self.api.tx_calls[1]
            self.assertEqual(last_flags, _och.TX_START_OF_BURST | _och.TX_END_OF_BURST)
            np.testing.assert_array_equal(last_arr.ravel(), [5 + 0j])

            # 4) Source RX clamping, tags (rx_freq, omnicore_eob, omnicore_late), and CaptureSource 1-arg override
            class CaptureSub(Source):
                def _tag_boundary(self, md):
                    super()._tag_boundary(md)

            rx = CaptureSub(mask=1, frequency=2_450_000_000, agc=0, gain1=75, num_samples=4, graph=_Graph())
            rx.start()
            self.assertEqual(self.api.configs[-1].rx_gain[0], 71)
            rx_buf = np.zeros(8, dtype=np.complex64)
            self.api.rx_queue.append((
                np.array([1j, 2j, 3j, 4j], dtype=np.complex64),
                _och.START | _och.HAS_TIME | _och.END_OF_BURST | _och.LATE,
                1,
                100,
            ))
            self.assertEqual(rx.work([], [rx_buf]), 4)
            self.assertEqual(rx.work([], [rx_buf]), -1)  # stops after finite EOB
            tag_map = {(t.offset, pmt.symbol_to_string(t.key)): pmt.to_python(t.value) for t in rx._tags[0]}
            self.assertEqual(tag_map[(0, "rx_freq")], 2_450_000_000.0)
            self.assertTrue(tag_map[(0, "omnicore_late")])
            self.assertTrue(tag_map[(3, "omnicore_eob")])

            # Command port test (dict and (key . value) PMT pair from qtgui.edit_box_msg)
            rx._handle_command({"freq": 5_200_000_000, "gain1": 70})
            self.assertEqual(self.api.configs[-1].rx_frequency, 5_200_000_000)
            self.assertEqual(self.api.configs[-1].rx_gain[0], 62)
            rx._handle_command(pmt.cons(pmt.intern("freq"), pmt.from_double(2_440_000_000)))
            self.assertEqual(self.api.configs[-1].rx_frequency, 2_440_000_000)

            # 5) Instant TIMEOUT backoff + pre-start reconfigure reset
            self.api.instant_timeout = True
            with patch.object(blocks_mod.time, "sleep") as mock_sleep:
                rx2 = Source(mask=1, graph=_Graph())
                rx2.start()
                self.assertEqual(rx2.work([], [rx_buf]), 0)
                mock_sleep.assert_called()
            self.api.instant_timeout = False

            tx4 = Sink(mask=1, graph=_Graph())
            tx4.start()
            tx4._queued_payload = 100
            tx4._burst_open = True
            tx4.set_sample_rate(8_000_000)
            self.assertEqual(tx4._queued_payload, 0)
            self.assertFalse(tx4._burst_open)
            tx4.stop()
            rx.stop()
            rx2.stop()

            # 6) Strict PMT integer variants for tx_time / omnicore_tx_ticks (GR 3.8/3.9/3.10 compat)
            self.api.tx_calls.clear()
            tx5 = Sink(mask=1, sample_rate=4_000_000, graph=_Graph())
            tx5.start()
            for tick_val, expected_ticks in (
                (pmt.from_long(5_000_000), 5_000_000),
                (pmt.from_uint64(6_000_000), 6_000_000),
                (pmt.make_tuple(pmt.from_long(1), pmt.from_double(0.25)), 5_000_000),
            ):
                self.api.tx_calls.clear()
                t_a = Tag()
                t_a.offset, t_a.key, t_a.value = tx5.nitems_read(0), pmt.intern("tx_time"), tick_val
                t_b = Tag()
                t_b.offset, t_b.key, t_b.value = tx5.nitems_read(0), pmt.intern("tx_eob"), pmt.PMT_T
                tx5._in_tags = [t_a, t_b]
                tx5.work([np.array([0.1 + 0j], dtype=np.complex64)], [])
                tx5._read[0] += 1
                self.assertEqual(self.api.tx_calls[-1][1], expected_ticks)
            tx5.stop()
        finally:
            _restore_modules(saved, pop_blocks=False)

    def test_reconfigure_logging_distinguishes_bandwidth_change_from_overflow(self):
        import logging
        saved = _install_gnuradio_stubs(force=True)
        logger = logging.getLogger("omnicore_gr")
        records = []

        class _RecordHandler(logging.Handler):
            def emit(self, record):
                records.append((record.levelno, record.getMessage()))

        handler = _RecordHandler()
        old_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            import importlib.util
            blocks_path = Path(__file__).resolve().parent.parent / "omnicore_gr" / "blocks.py"
            spec = importlib.util.spec_from_file_location("omnicore_gr._blocks_stubbed_reconf", blocks_path)
            blocks_mod = importlib.util.module_from_spec(spec)
            sys.modules["omnicore_gr._blocks_stubbed_reconf"] = blocks_mod
            spec.loader.exec_module(blocks_mod)
            Source = blocks_mod.Source

            class _Graph:
                pass

            orig_configure = self.api.configure

            def _configure_with_flush(handle, cfg):
                rc = orig_configure(handle, cfg)
                if len(self.api.configs) > 1 and cfg._obj.rx_bandwidth != self.api.configs[-2].rx_bandwidth:
                    self.api.counters["host_dropped_samples"] = self.api.counters.get("host_dropped_samples", 0) + 16384
                return rc

            self.api.configure = _configure_with_flush
            rx = Source(mask=1, bandwidth=3_000_000, graph=_Graph())
            rx.start()
            try:
                self.assertTrue(any(lvl == logging.INFO and "[DEVICE OPEN]" in msg for lvl, msg in records), records)
                self.assertTrue(any(lvl == logging.INFO and "[RX START]" in msg and "USB xfer=192 KiB, queue=32, ring=64 MiB" in msg for lvl, msg in records), records)

                records.clear()
                rx.set_rf(100_000_000, 5_000_000, 2, 30, 30)
                rx._report_changes(rx.device.stats(rx._stream))
                self.assertTrue(
                    any(lvl == logging.INFO and "[RX RECONFIGURE]" in msg and "rx_bandwidth=5000000 Hz" in msg and "16384" in msg
                        for lvl, msg in records),
                    records,
                )
                self.assertFalse(any(lvl >= logging.WARNING and "RX OVERFLOW" in msg for lvl, msg in records), records)

                # Seamless RX LO retune must not emit a reconfigure notice.
                records.clear()
                rx.set_rf(200_000_000, 5_000_000, 2, 30, 30)
                rx._report_changes(rx.device.stats(rx._stream))
                self.assertFalse(any("RECONFIGURE" in msg for _, msg in records), records)

                # A real overflow outside reconfigure still logs WARNING.
                records.clear()
                self.api.counters["host_dropped_samples"] = self.api.counters.get("host_dropped_samples", 0) + 512
                rx._report_changes(rx.device.stats(rx._stream))
                self.assertTrue(
                    any(lvl == logging.WARNING and "[RX OVERFLOW]" in msg and "host_dropped_samples/channel=+512" in msg
                        for lvl, msg in records),
                    records,
                )
            finally:
                records.clear()
                rx.stop()
                self.assertTrue(any(lvl == logging.INFO and "[RX STOP]" in msg for lvl, msg in records), records)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
            sys.modules.pop("omnicore_gr._blocks_stubbed_reconf", None)
            _restore_modules(saved, pop_blocks=False)

    def test_launcher_fallback_when_grc_main_missing(self):
        launcher = importlib.import_module("omnicore_gr.launcher")
        with patch("omnicore_gr.launcher.shutil.which", return_value="/usr/bin/gnuradio-companion"), \
             patch("omnicore_gr.launcher.subprocess.call", return_value=0) as mock_call, \
             patch.dict(sys.modules, {"gnuradio": types.ModuleType("gnuradio"), "gnuradio.grc": None}):
            rc = launcher.main()
            self.assertEqual(rc, 0)
            mock_call.assert_called_once()
            self.assertEqual(mock_call.call_args[0][0][0], "/usr/bin/gnuradio-companion")

    def test_tiered_buffer_recommendations_and_tx_chunk_tip(self):
        import logging
        saved = _install_gnuradio_stubs(force=True)
        logger = logging.getLogger("omnicore_gr")
        records = []

        class _RecordHandler(logging.Handler):
            def emit(self, record):
                records.append((record.levelno, record.getMessage()))

        handler = _RecordHandler()
        old_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            import importlib.util
            blocks_path = Path(__file__).resolve().parent.parent / "omnicore_gr" / "blocks.py"
            spec = importlib.util.spec_from_file_location("omnicore_gr._blocks_stubbed_tiers", blocks_path)
            blocks_mod = importlib.util.module_from_spec(spec)
            sys.modules["omnicore_gr._blocks_stubbed_tiers"] = blocks_mod
            spec.loader.exec_module(blocks_mod)

            rec = blocks_mod.recommended_buffer_items
            for rate, expected in (
                (520_834, 32_768),
                (1_000_000, 32_768),
                (2_000_000, 32_768),
                (2_083_334, 65_536),
                (10_000_000, 65_536),
                (10_000_001, 131_072),
                (32_000_000, 131_072),
                (32_000_001, 262_144),
                (50_000_000, 262_144),
                (50_000_001, 524_288),
                (61_440_000, 524_288),
                (61_440_001, 1_048_576),
                (122_880_000, 1_048_576),
            ):
                self.assertEqual(rec(rate), expected, rate)

            class _Upstream:
                def __init__(self, block_name, preset=-1):
                    self._block_name = block_name
                    self._bufs = {} if preset <= 0 else {0: preset}

                def name(self):
                    return self._block_name

                def min_output_buffer(self, port=0):
                    return self._bufs.get(port, -1)

                def set_min_output_buffer(self, port, size):
                    self._bufs[port] = int(size)

            class _Graph:
                def __init__(self):
                    self.edges = []

                def connect(self, *points):
                    self.edges.append(points)

            # 1) Source sets tiered min_output_buffer from sample_rate (and shared Device)
            g = _Graph()
            rx = blocks_mod.Source(mask=3, sample_rate=47_000_000, iq_bits=8, graph=g)
            self.assertEqual(rx.min_output_buffer(0), 262_144)

            # 2) Sink connect hook sizes direct upstream only when unset
            tx = blocks_mod.Sink(mask=3, sample_rate=47_000_000, iq_bits=8, graph=g)
            indirect = _Upstream("indirect")
            direct_auto = _Upstream("direct_auto")
            direct_manual = _Upstream("direct_manual", preset=16_384)
            g.connect(indirect, (direct_auto, 0), (tx, 0))
            g.connect((direct_manual, 0), (tx, 1))
            self.assertEqual(indirect.min_output_buffer(0), -1)
            self.assertEqual(direct_auto.min_output_buffer(0), 262_144)
            self.assertEqual(direct_manual.min_output_buffer(0), 16_384)
            self.assertEqual(len(g.edges), 2)
            self.assertTrue(any(lvl == logging.INFO and "[TX BUFFER]" in msg and "262144" in msg for lvl, msg in records), records)

            # 3) TX UNDERFLOW small-chunk vs normal-chunk diagnostic tip
            records.clear()
            tx.start()
            try:
                tx._tx_work_calls = 10
                tx._tx_work_samples = 10 * 4096
                self.api.counters["tx_starvation_events"] = 1
                tx._report_changes(tx.device.stats(tx._stream))
                self.assertTrue(
                    any("tiny chunks (avg 4096 samples/call)" in msg and ">= 262144" in msg for _, msg in records),
                    records,
                )

                records.clear()
                tx._tx_work_calls = 10
                tx._tx_work_samples = 10 * 131_072
                self.api.counters["tx_starvation_events"] = 2
                tx._report_changes(tx.device.stats(tx._stream))
                self.assertTrue(
                    any("ensure upstream produces samples" in msg for _, msg in records),
                    records,
                )
            finally:
                tx.stop()
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
            sys.modules.pop("omnicore_gr._blocks_stubbed_tiers", None)
            _restore_modules(saved, pop_blocks=False)


if __name__ == "__main__":
    unittest.main()
