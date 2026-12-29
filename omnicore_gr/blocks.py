# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import time
import weakref
from threading import Event, RLock, Thread

import numpy as np
import pmt
from gnuradio import gr

from . import _och
from .device import (
    _LOGGER,
    attach,
    clamp_rx_gain,
    quantize_tx_attenuation,
    validate_bandwidth,
    validate_rf_frequency,
)

DEFAULT_BUFFER_ITEMS = 262_144

BUFFER_TIERS = (
    (2_000_000, 32_768),
    (10_000_000, 65_536),
    (32_000_000, 131_072),
    (50_000_000, 262_144),
    (61_440_000, 524_288),
    (None, 1_048_576),
)


def recommended_buffer_items(sample_rate):
    """Return the tiered GNU Radio Min Output Buffer (complex64 samples/ch) for sample_rate."""
    rate = float(sample_rate)
    for max_rate, items in BUFFER_TIERS:
        if max_rate is None or rate <= max_rate:
            return items
    return 1_048_576


def _install_tx_buffer_hook(graph, sink):
    """Auto-size direct upstream TX blocks on graph.connect() unless user set Min Output Buffer."""
    if graph is None or not hasattr(graph, "connect"):
        return
    existing = getattr(graph, "connect")
    sinks = getattr(existing, "_omnicore_sinks", None)
    if sinks is not None:
        sinks.add(sink)
        return

    sinks = weakref.WeakSet([sink])
    orig_self = getattr(existing, "__self__", None)
    if orig_self is graph:
        orig_func = existing.__func__
        graph_ref = weakref.ref(graph)

        def _call_orig(*points):
            g = graph_ref()
            if g is None:
                raise RuntimeError("Target graph has been destroyed")
            return orig_func(g, *points)
    else:
        def _call_orig(*points):
            return existing(*points)

    def _find_sink(dst):
        for candidate in list(sinks):
            if dst is candidate:
                return candidate
            if hasattr(dst, "unique_id") and hasattr(candidate, "unique_id"):
                try:
                    if dst.unique_id() == candidate.unique_id():
                        return candidate
                except Exception:
                    pass
        return None

    def connect_with_tx_buffer(*points):
        if len(points) >= 2:
            endp = []
            try:
                for p in points:
                    if hasattr(p, "to_basic_block") or not isinstance(p, (tuple, list)):
                        endp.append((p, 0))
                    elif len(p) == 2:
                        endp.append((p[0], int(p[1])))
                    else:
                        endp = []
                        break
            except (TypeError, ValueError):
                endp = []

            for (src, src_port), (dst, _dst_port) in zip(endp, endp[1:]):
                matched_sink = _find_sink(dst)
                if matched_sink is None:
                    continue
                if not (hasattr(src, "min_output_buffer") and hasattr(src, "set_min_output_buffer")):
                    continue
                try:
                    current = int(src.min_output_buffer(src_port))
                except Exception:
                    continue
                if current > 0:
                    continue
                rate = matched_sink.actual_sample_rate or matched_sink.device.sample_rate
                target = recommended_buffer_items(rate)
                try:
                    src.set_min_output_buffer(src_port, target)
                except Exception:
                    continue
                src_name = src.name() if callable(getattr(src, "name", None)) else type(src).__name__
                _LOGGER.info(
                    "[TX BUFFER] auto-sized upstream %s:%d Min Output Buffer -> %d samples (%s, ~%.2f ms @ %.3f MS/s)",
                    src_name, src_port, target, _fmt_bytes(target * 8), target / float(rate) * 1e3, float(rate) / 1e6,
                )
        return _call_orig(*points)

    connect_with_tx_buffer._omnicore_sinks = sinks
    graph.connect = connect_with_tx_buffer

_AGC_NAMES = {0: "Manual", 1: "Fast", 2: "Slow", 3: "Hybrid"}
_CHANNEL_LABELS = {1: "1", 2: "2", 3: "1,2"}


def _fmt_bytes(n):
    n = int(n)
    if n <= 0:
        return "default"
    if n >= (1 << 20) and n % (1 << 20) == 0:
        return f"{n >> 20} MiB"
    if n >= 1024 and n % 1024 == 0:
        return f"{n >> 10} KiB"
    return f"{n} B"


def _parse_tristate(value, name):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    key = str(value).strip().lower()
    if key in ("", "default", "none"):
        return None
    if key in ("on", "true", "1", "yes"):
        return True
    if key in ("off", "false", "0", "no"):
        return False
    raise ValueError(f"{name} must be 'default', 'on', or 'off', got {value!r}")


def _pmt_to_int(val):
    if hasattr(pmt, "is_uint64") and pmt.is_uint64(val):
        return int(pmt.to_uint64(val))
    if hasattr(pmt, "is_integer") and pmt.is_integer(val):
        return int(pmt.to_long(val))
    if hasattr(pmt, "to_python"):
        return int(pmt.to_python(val))
    return int(val)


def _pmt_to_dict(msg):
    if hasattr(pmt, "is_pair") and pmt.is_pair(msg) and pmt.is_symbol(pmt.car(msg)):
        val = pmt.cdr(msg)
        return {pmt.symbol_to_string(pmt.car(msg)): pmt.to_python(val) if hasattr(pmt, "to_python") else val}
    if not pmt.is_dict(msg):
        raise ValueError("command message must be a PMT dict or (key . value) pair")
    if hasattr(pmt, "to_python"):
        try:
            py = pmt.to_python(msg)
            if isinstance(py, dict):
                return py
        except Exception:
            pass
    out = {}
    keys = pmt.dict_keys(msg)
    for idx in range(pmt.length(keys)):
        k = pmt.nth(idx, keys)
        v = pmt.dict_ref(msg, k, pmt.PMT_NIL)
        k_str = pmt.symbol_to_string(k) if pmt.is_symbol(k) else str(pmt.to_python(k))
        out[k_str] = pmt.to_python(v) if hasattr(pmt, "to_python") else v
    return out


class _Endpoint(gr.sync_block):
    def __init__(self, device, mask, settings, direction, serial, sample_rate, iq_bits, graph, *,
                 transfer_bytes=0, usb_queue_depth=0, host_buffer_bytes=0,
                 reference_source="internal", time_source="none",
                 rx_lo_source="internal", tx_lo_source="internal",
                 rx_dc_correction=None, rx_iq_correction=None, pps_enabled=None,
                 fir_mode="auto"):
        if mask not in (1, 2, 3):
            raise ValueError("Channel mask must select channel 1, channel 2, or both")
        channels = 2 if mask == 3 else 1
        ports = [np.complex64] * channels
        receive = direction == _och.RX
        super().__init__(
            name="OmniCore Source" if receive else "OmniCore Sink",
            in_sig=[] if receive else ports,
            out_sig=ports if receive else [],
        )
        self.mask, self.settings = mask, settings
        self.direction, self.channels = direction, channels
        self._transfer_bytes_arg = int(transfer_bytes)
        self._usb_queue_depth_arg = int(usb_queue_depth)
        self._host_buffer_bytes_arg = int(host_buffer_bytes)
        self._io = RLock()
        self._stats_lock = RLock()
        self._reconfiguring = 0
        self._stream = None
        self._monitor = None
        self._monitor_stop = Event()
        self.last_error = None
        self.last_stats = {}
        self._scratch = np.empty((0, channels), dtype=np.complex64)
        if device is None:
            self.device = attach(
                self, serial, sample_rate, iq_bits, graph,
                reference_source=reference_source, time_source=time_source,
                rx_lo_source=rx_lo_source, tx_lo_source=tx_lo_source,
                rx_dc_correction=rx_dc_correction, rx_iq_correction=rx_iq_correction,
                pps_enabled=pps_enabled, fir_mode=fir_mode,
            )
        else:
            # Preserve Python flowgraphs generated by the original release.
            device.register(self)
            self.device = device
        self.message_port_register_in(pmt.intern("command"))
        self.set_msg_handler(pmt.intern("command"), self._handle_command)

    @property
    def actual_sample_rate(self):
        return self.device.actual_sample_rate

    def set_sample_rate(self, sample_rate):
        self.device.set_sample_rate(sample_rate)

    def _stream_open_kwargs(self):
        return dict(
            transfer_bytes=self._transfer_bytes_arg,
            usb_queue_depth=self._usb_queue_depth_arg,
            host_buffer_bytes=self._host_buffer_bytes_arg,
        )

    def _handle_command(self, msg):
        try:
            cmd = _pmt_to_dict(msg)
            if "rate" in cmd or "sample_rate" in cmd:
                self.set_sample_rate(cmd.get("sample_rate", cmd.get("rate")))
            if "hop_timing" in cmd:
                ht = cmd["hop_timing"]
                dwell = float(ht["dwell_us"])
                guard = float(ht.get("guard_us", _och.HOP_DEFAULT_GUARD_US))
                self.device.hop_set_timing(dwell, guard)
            if cmd.get("hop_stop"):
                self.device.hop_stop()
            if "fir_enabled" in cmd:
                fe = cmd["fir_enabled"]
                if isinstance(fe, (list, tuple)) and len(fe) == 2:
                    self.device.set_fir_enabled(bool(fe[0]), bool(fe[1]))
                else:
                    flag = bool(fe)
                    self.device.set_fir_enabled(flag, flag)
            self._apply_command_rf(cmd)
        except Exception as exc:
            _LOGGER.error("%s command error: %s", self.name(), exc)

    def _apply_command_rf(self, cmd):
        raise NotImplementedError

    def _buffer(self, ports, frames):
        if self.channels == 1:
            return ports[0]
        if len(self._scratch) < frames:
            self._scratch = np.empty((frames, self.channels), dtype=np.complex64)
        return self._scratch[:frames]

    def start(self):
        with self._io:
            self.last_error = None
            self.last_stats = {}
            self._epoch = None
            self._rx_done = False
            self._tx_started = False
            self._burst_open = False
            self._prefill = None
            if self.direction == _och.TX:
                self._start_thread = None
                self._start_ready = Event()
                self._queued_payload = 0
                self._tail = None
                self._mtu_frames = 0
                self._warm_frames = 0
                self._tx_work_calls = 0
                self._tx_work_samples = 0
            try:
                with self._stats_lock:
                    self._reconfiguring = 0
                self._stream, self._transfer_bytes, self._previous_stats = self.device.open_stream(
                    self.direction, **self._stream_open_kwargs()
                )
                self._log_stream_start()
                self._monitor_stop.clear()
                self._monitor = Thread(target=self._monitor_counters, name=self.name() + " stats", daemon=True)
                self._monitor.start()
            except Exception as exc:
                # Throwing from the worker before the scheduler's start barrier
                # can strand the other blocks. Report failure and finish in work().
                self._record_error(exc)
        return True

    def _dir_tag(self):
        return "RX" if self.direction == _och.RX else "TX"

    def _rate_hz(self):
        return self.actual_sample_rate or self.device.sample_rate

    def _usb_summary(self):
        sa = self.device.stream_args(self.direction)
        if not sa:
            return f"USB xfer={_fmt_bytes(self._transfer_bytes)}"
        xfer, qdepth, ring = sa
        q_str = str(qdepth) if qdepth else "default"
        return f"USB xfer={_fmt_bytes(xfer)}, queue={q_str}, ring={_fmt_bytes(ring)}"

    def _rx_gr_buf_str(self):
        buf = 0
        if hasattr(self, "min_output_buffer"):
            try:
                buf = int(self.min_output_buffer(0))
            except Exception:
                buf = 0
        if buf <= 0:
            buf = getattr(self, "_auto_buffer_items", 0)
        return f" | gr_buf={buf} ({_fmt_bytes(buf * 8)})" if buf > 0 else ""

    def _log_stream_start(self):
        rate_msps = self._rate_hz() / 1e6
        ch = _CHANNEL_LABELS[self.mask]
        ser = self.device.display_serial()
        usb = self._usb_summary()
        if self.direction == _och.RX:
            freq, bw, agc, g1, g2 = self.settings
            agc_name = _AGC_NAMES.get(int(agc), str(agc))
            _LOGGER.info(
                "[RX START] serial=%s | ch=%s | rate=%.6f MS/s | freq=%.3f MHz | bw=%.3f MHz | "
                "agc=%s(%d) gain=(%s,%s) dB | %s%s",
                ser, ch, rate_msps, float(freq) / 1e6, float(bw) / 1e6,
                agc_name, int(agc), g1, g2, usb, self._rx_gr_buf_str(),
            )
        else:
            freq, bw, att1, att2 = self.settings
            _LOGGER.info(
                "[TX START] serial=%s | ch=%s | rate=%.6f MS/s | freq=%.3f MHz | bw=%.3f MHz | "
                "atten=(%.2f,%.2f) dB | %s",
                ser, ch, rate_msps, float(freq) / 1e6, float(bw) / 1e6,
                float(att1), float(att2), usb,
            )

    def _log_stream_stop(self):
        st = self.last_stats
        if not st:
            return
        ser = self.device.display_serial()
        ch = _CHANNEL_LABELS[self.mask]
        samples = st.get("samples", 0)
        elapsed_s = st.get("elapsed_ns", 0) / 1e9
        timing = f" ({elapsed_s:.2f} s, avg {samples / elapsed_s / 1e6:.2f} MS/s)" if elapsed_s > 0 else ""
        if self.direction == _och.RX:
            _LOGGER.info(
                "[RX STOP] serial=%s | ch=%s | samples=%d%s | total device_overflows=%d, "
                "host_dropped=%d samples/ch",
                ser, ch, samples, timing,
                st.get("device_overflows", 0), st.get("host_dropped_samples", 0),
            )
        else:
            _LOGGER.info(
                "[TX STOP] serial=%s | ch=%s | samples=%d%s | total device_underflows=%d, "
                "host_starvations=%d",
                ser, ch, samples, timing,
                st.get("device_underflows", 0), st.get("tx_starvation_events", 0),
            )

    def _record_error(self, exc):
        self.last_error = str(exc)
        _LOGGER.error("[%s ERROR] %s: %s", self._dir_tag(), self.name(), exc)

    def _monitor_counters(self):
        # Backpressure can keep the scheduler out of work() during an overrun.
        while not self._monitor_stop.wait(0.5):
            try:
                with self._stats_lock:
                    if self._reconfiguring:
                        continue
                    stream = self._stream
                    if not stream:
                        continue
                    stats = self.device.stats(stream)
                    self._report_changes(stats)
            except Exception as exc:
                _LOGGER.warning("[%s MONITOR] %s: statistics monitor stopped: %s", self._dir_tag(), self.name(), exc)
                return

    def _begin_reconfigure(self):
        with self._stats_lock:
            stream = self._stream
            if self._reconfiguring == 0 and stream:
                try:
                    self._report_changes(self.device.stats(stream))
                except Exception:
                    pass
            self._reconfiguring += 1

    def _end_reconfigure(self, reason="", ok=True):
        with self._stats_lock:
            self._reconfiguring = max(0, self._reconfiguring - 1)
            if self._reconfiguring > 0:
                return
            stream = self._stream
            if not stream:
                return
            try:
                after = self.device.stats(stream)
            except Exception:
                return
            previous, self._previous_stats = self._previous_stats, after
            if not previous:
                return
            channels = _CHANNEL_LABELS[self.mask]
            rate_msps = self._rate_hz() / 1e6
            trigger = reason or "RF parameter change"
            if self.direction == _och.RX:
                dev_ovf = after["device_overflows"] - previous["device_overflows"]
                discarded = max(0, after["host_dropped_samples"] - previous["host_dropped_samples"])
                if dev_ovf > 0:
                    _LOGGER.warning(
                        "[RX OVERFLOW] during reconfigure (%s) | ch=%s @ %.3f MS/s | "
                        "device_overflows=+%d, host_discarded_samples/channel=%d.",
                        trigger, channels, rate_msps, dev_ovf, discarded,
                    )
                elif ok:
                    _LOGGER.info(
                        "[RX RECONFIGURE] ch=%s @ %.3f MS/s | trigger: %s | stream briefly paused & resumed, "
                        "cleared %d stale buffered sample(s)/ch (normal, NOT an overflow).",
                        channels, rate_msps, trigger, discarded,
                    )
            elif ok:
                _LOGGER.info(
                    "[TX RECONFIGURE] ch=%s @ %.3f MS/s | trigger: %s | stream briefly paused & restarted TX.",
                    channels, rate_msps, trigger,
                )

    def _report_changes(self, stats):
        with self._stats_lock:
            previous, self._previous_stats = self._previous_stats, stats
            channels = _CHANNEL_LABELS[self.mask]
            rate_hz = self._rate_hz()
            rate_msps = rate_hz / 1e6
            if self.direction == _och.RX:
                events = stats["device_overflows"] - previous["device_overflows"]
                dropped = stats["host_dropped_samples"] - previous["host_dropped_samples"]
                if events <= 0 and dropped <= 0:
                    return
                loss_ms = f" (~{dropped / rate_hz * 1e3:.2f} ms lost)" if dropped > 0 and rate_hz else ""
                _LOGGER.warning(
                    "[RX OVERFLOW] ch=%s @ %.3f MS/s | device_overflows=+%d, host_dropped_samples/channel=+%d%s | "
                    "Tip: lower sample_rate, reduce flowgraph CPU load, or increase host_buffer_bytes.",
                    channels, rate_msps, events, dropped, loss_ms,
                )
            else:
                events = stats["device_underflows"] - previous["device_underflows"]
                starved = stats["tx_starvation_events"] - previous["tx_starvation_events"]
                if events <= 0 and starved <= 0:
                    return
                calls = getattr(self, "_tx_work_calls", 0)
                avg_chunk = getattr(self, "_tx_work_samples", 0) // calls if calls > 0 else 0
                if 0 < avg_chunk <= 8192:
                    rec = recommended_buffer_items(rate_hz)
                    tip = (
                        f"Tip: upstream TX blocks are delivering tiny chunks (avg {avg_chunk} samples/call); "
                        f"set Min Output Buffer >= {rec} on upstream TX blocks (or pass graph=tb in Python)."
                    )
                else:
                    tip = "Tip: ensure upstream produces samples at >= sample_rate or increase host_buffer_bytes."
                _LOGGER.warning(
                    "[TX UNDERFLOW] ch=%s @ %.3f MS/s | device_underflows=+%d, host_starvation_events=+%d | %s",
                    channels, rate_msps, events, starved, tip,
                )

    def work(self, input_items, output_items):
        with self._io:
            if not self._stream or self.last_error:
                return -1
            try:
                return self._transfer(input_items, output_items)
            except Exception as exc:
                self._record_error(exc)
                return -1

    def stop(self):
        with self._io:
            if self._stream:
                self._monitor_stop.set()
                if self._monitor is not None and self._monitor.is_alive():
                    self._monitor.join()
                self._monitor = None
                try:
                    if self.direction == _och.TX:
                        self._finish_tx()
                except Exception as exc:
                    self._record_error(exc)
                finally:
                    self._stream = None
                    try:
                        self.device.close_stream(self.direction, self.last_stats)
                        self._report_changes(self.last_stats)
                        self._log_stream_stop()
                    except Exception as exc:
                        self._record_error(exc)
        return True


class Source(_Endpoint):
    def __init__(self, device=None, mask=1, frequency=100_000_000, bandwidth=3_000_000,
                 agc=2, gain1=30, gain2=30, *, serial="", sample_rate=4_000_000, iq_bits=12, graph=None,
                 start_time_ticks=None, num_samples=0, dc_correction=None, iq_correction=None,
                 lo_source="internal", reference_source="internal", time_source="none", pps_enabled=None,
                 fir_mode="auto", transfer_bytes=0, usb_queue_depth=0, host_buffer_bytes=0):
        self._start_time_ticks = None if start_time_ticks is None else int(start_time_ticks)
        self._num_samples = int(num_samples)
        if self._num_samples < 0:
            raise ValueError("num_samples must be non-negative")
        validate_rf_frequency(frequency, lo_source, "RX LO frequency")
        validate_bandwidth(bandwidth, "RX bandwidth")
        dc_val = _parse_tristate(dc_correction, "dc_correction")
        iq_val = _parse_tristate(iq_correction, "iq_correction")
        super().__init__(
            device, mask, (frequency, bandwidth, agc, gain1, gain2), _och.RX,
            serial, sample_rate, iq_bits, graph,
            transfer_bytes=transfer_bytes, usb_queue_depth=usb_queue_depth,
            host_buffer_bytes=host_buffer_bytes,
            reference_source=reference_source, time_source=time_source,
            rx_lo_source=lo_source, rx_dc_correction=dc_val, rx_iq_correction=iq_val,
            pps_enabled=pps_enabled, fir_mode=fir_mode,
        )
        self._auto_buffer_items = recommended_buffer_items(self.device.sample_rate)
        self.set_min_output_buffer(self._auto_buffer_items)

    def _stream_open_kwargs(self):
        kwargs = super()._stream_open_kwargs()
        if self._start_time_ticks is not None:
            kwargs.update(start_flags=_och.RX_TIMED, start_time=self._start_time_ticks, num_samples=self._num_samples)
        elif self._num_samples > 0:
            kwargs.update(start_flags=_och.RX_TIMED | _och.RX_NOW, num_samples=self._num_samples)
        return kwargs

    def set_rf(self, frequency, bandwidth, agc, gain1, gain2):
        validate_rf_frequency(frequency, self.device._rx_lo_source, "RX LO frequency")
        validate_bandwidth(bandwidth, "RX bandwidth")
        self.device.set_rf(self, (frequency, bandwidth, agc, gain1, gain2))

    def _apply_command_rf(self, cmd):
        freq, bw, agc, gain1, gain2 = self.settings
        changed = False
        if "freq" in cmd or "frequency" in cmd:
            freq = float(cmd.get("frequency", cmd.get("freq")))
            changed = True
        if "bandwidth" in cmd or "bw" in cmd:
            bw = float(cmd.get("bandwidth", cmd.get("bw")))
            changed = True
        if "agc" in cmd:
            agc = int(cmd["agc"])
            changed = True
        if "gain" in cmd:
            gain1 = gain2 = float(cmd["gain"])
            changed = True
        if "gain1" in cmd:
            gain1 = float(cmd["gain1"])
            changed = True
        if "gain2" in cmd:
            gain2 = float(cmd["gain2"])
            changed = True
        if changed:
            self.set_rf(freq, bw, agc, gain1, gain2)

    def apply_config(self, cfg):
        freq, bw, agc, gain1, gain2 = self.settings
        freq_hz = validate_rf_frequency(freq, self.device._rx_lo_source, "RX LO frequency")
        bw_hz = validate_bandwidth(bw, "RX bandwidth")
        g1, c1 = clamp_rx_gain(gain1, freq_hz)
        g2, c2 = clamp_rx_gain(gain2, freq_hz)
        if c1 or c2:
            _LOGGER.warning(
                "[RX GAIN CLAMP] %s: manual gain clamped for LO %.3f MHz: (%s, %s) -> (%d, %d) dB",
                self.name(), freq_hz / 1e6, gain1, gain2, g1, g2,
            )
        cfg.rx_mask, cfg.rx_frequency, cfg.rx_bandwidth = self.mask, freq_hz, bw_hz
        cfg.rx_agc, cfg.rx_gain[:] = int(agc), (g1, g2)

    def rx_command(self, flags=_och.RX_NOW, time_ticks=0, num_samples=0):
        with self._io:
            if not self._stream:
                raise RuntimeError("RX stream is not open")
            api = self.device.api
            api.check(api.rx_command(self._stream, int(flags), int(time_ticks), int(num_samples)), "rx_command")

    def _tag_boundary(self, md):
        count = getattr(self, "_current_rx_count", 0)
        tags = {
            "omnicore_epoch": pmt.from_uint64(md.epoch),
            "omnicore_flags": pmt.from_long(md.flags),
            "rx_freq": pmt.from_double(float(self.settings[0])),
        }
        if md.flags & _och.HAS_TIME and md.tick_rate:
            sec, remainder = divmod(md.time_ticks, md.tick_rate)
            tags.update(
                rx_time=pmt.make_tuple(pmt.from_uint64(sec), pmt.from_double(remainder / md.tick_rate)),
                rx_rate=pmt.from_double(float(md.tick_rate)),
                omnicore_ticks=pmt.from_uint64(md.time_ticks),
            )
        if md.flags & _och.DISCONTINUITY:
            tags["omnicore_host_dropped"] = pmt.from_uint64(md.host_dropped_samples)
            dropped = md.device_dropped_samples
            tags["omnicore_device_dropped"] = pmt.from_long(-1) if dropped < 0 else pmt.from_uint64(dropped)
        if md.flags & _och.LATE:
            tags["omnicore_late"] = pmt.PMT_T
        eob = bool(md.flags & _och.END_OF_BURST)
        for port in range(self.channels):
            offset = self.nitems_written(port)
            for key, value in tags.items():
                self.add_item_tag(port, offset, pmt.intern(key), value)
            if eob:
                eob_offset = offset + count - 1 if count > 0 else offset
                self.add_item_tag(port, eob_offset, pmt.intern("omnicore_eob"), pmt.PMT_T)

    def _transfer(self, input_items, output_items):
        if self._rx_done:
            return -1
        count = len(output_items[0])
        buf = self._buffer(output_items, count)
        got, md = _och.Size(), _och.Metadata(struct_size=C.sizeof(_och.Metadata))
        api = self.device.api
        t0 = time.monotonic()
        rc = api.recv(self._stream, buf.ctypes.data, count, C.byref(got), C.byref(md), 50)
        elapsed = time.monotonic() - t0
        if rc == _och.STOPPED:
            return -1
        if rc == _och.TIMEOUT:
            # OCH returns OCH_TIMEOUT immediately during reconfiguration; sleep briefly to avoid spinning the GIL.
            if got.value == 0 and elapsed < 0.002:
                time.sleep(0.002)
        else:
            api.check(rc, "recv")
        n = got.value
        eob = bool(md.flags & _och.END_OF_BURST)
        if n:
            if self.channels == 2:
                for ch, out in enumerate(output_items):
                    out[:n] = buf[:n, ch]
            if (self._epoch != md.epoch or
                    md.flags & (_och.START | _och.DISCONTINUITY | _och.RECONFIGURED | _och.END_OF_BURST | _och.LATE)):
                self._current_rx_count = n
                self._tag_boundary(md)
                self._epoch = md.epoch
            if eob and self._num_samples > 0:
                self._rx_done = True
            return n
        if eob:
            return -1
        return 0


class Sink(_Endpoint):
    def __init__(self, device=None, mask=1, frequency=100_000_000, bandwidth=3_000_000,
                 attenuation1=60.0, attenuation2=60.0, *, serial="", sample_rate=4_000_000, iq_bits=12, graph=None,
                 zero_prefill=False, lo_source="internal", reference_source="internal", time_source="none",
                 pps_enabled=None, fir_mode="auto", transfer_bytes=0, usb_queue_depth=0, host_buffer_bytes=0):
        self._zero_prefill = bool(zero_prefill)
        validate_rf_frequency(frequency, lo_source, "TX LO frequency")
        validate_bandwidth(bandwidth, "TX bandwidth")
        super().__init__(
            device, mask, (frequency, bandwidth, attenuation1, attenuation2), _och.TX,
            serial, sample_rate, iq_bits, graph,
            transfer_bytes=transfer_bytes, usb_queue_depth=usb_queue_depth,
            host_buffer_bytes=host_buffer_bytes,
            reference_source=reference_source, time_source=time_source,
            tx_lo_source=lo_source, pps_enabled=pps_enabled, fir_mode=fir_mode,
        )
        _install_tx_buffer_hook(graph, self)

    def set_rf(self, frequency, bandwidth, attenuation1, attenuation2):
        validate_rf_frequency(frequency, self.device._tx_lo_source, "TX LO frequency")
        validate_bandwidth(bandwidth, "TX bandwidth")
        self.device.set_rf(self, (frequency, bandwidth, attenuation1, attenuation2))

    def _apply_command_rf(self, cmd):
        freq, bw, att1, att2 = self.settings
        changed = False
        if "freq" in cmd or "frequency" in cmd:
            freq = float(cmd.get("frequency", cmd.get("freq")))
            changed = True
        if "bandwidth" in cmd or "bw" in cmd:
            bw = float(cmd.get("bandwidth", cmd.get("bw")))
            changed = True
        if "attenuation" in cmd or "atten" in cmd:
            att1 = att2 = float(cmd.get("attenuation", cmd.get("atten")))
            changed = True
        if "attenuation1" in cmd:
            att1 = float(cmd["attenuation1"])
            changed = True
        if "attenuation2" in cmd:
            att2 = float(cmd["attenuation2"])
            changed = True
        if changed:
            self.set_rf(freq, bw, att1, att2)

    def apply_config(self, cfg):
        freq, bw, att1, att2 = self.settings
        freq_hz = validate_rf_frequency(freq, self.device._tx_lo_source, "TX LO frequency")
        bw_hz = validate_bandwidth(bw, "TX bandwidth")
        q1, a1 = quantize_tx_attenuation(att1)
        q2, a2 = quantize_tx_attenuation(att2)
        if a1 or a2:
            _LOGGER.warning(
                "[TX ATTEN QUANTIZE] %s: attenuation adjusted to 0.25 dB step [0..89.75]: (%s, %s) -> (%.2f, %.2f) dB",
                self.name(), att1, att2, q1, q2,
            )
        cfg.tx_mask, cfg.tx_frequency, cfg.tx_bandwidth = self.mask, freq_hz, bw_hz
        cfg.tx_attenuation[:] = (q1, q2)

    def _end_reconfigure(self, reason="", ok=True):
        super()._end_reconfigure(reason=reason, ok=ok)
        if ok:
            self._on_reconfigure()

    def _on_reconfigure(self):
        # OCH reconfiguration discards unstarted TX ring data; reset pre-start state cleanly.
        if not self._tx_started:
            self._queued_payload = 0
            self._burst_open = False
            if self._zero_prefill:
                self._prefill = None

    def _send_burst(self, buf, frames, flags=0, time_ticks=0):
        accepted = _och.Size()
        api = self.device.api
        t0 = time.monotonic()
        if flags or time_ticks:
            md = _och.TxMetadata(struct_size=C.sizeof(_och.TxMetadata), flags=int(flags), time_ticks=int(time_ticks))
            rc = api.send_burst(self._stream, buf.ctypes.data, frames, C.byref(md), C.byref(accepted), 50)
        else:
            rc = api.send_burst(self._stream, buf.ctypes.data, frames, C.byref(
                _och.TxMetadata(struct_size=C.sizeof(_och.TxMetadata), flags=0, time_ticks=0)
            ), C.byref(accepted), 50)
        elapsed = time.monotonic() - t0
        if rc == _och.STOPPED:
            return -1
        if rc == _och.TIMEOUT:
            if accepted.value == 0 and elapsed < 0.002:
                time.sleep(0.002)
        else:
            api.check(rc, "send_burst")
        return accepted.value

    def _start_tx(self):
        # Short/sparse streams also start: don't require another scheduler call.
        self._start_ready.wait(0.250)
        try:
            api = self.device.api
            api.check(api.start(self._stream), "start TX")
            self._tx_started = True
        except Exception as exc:
            self._record_error(exc)

    def _maybe_trigger_start(self, closed_burst=False):
        if self._tx_started:
            return
        if closed_burst or self._queued_payload >= self._mtu_frames:
            if self._start_thread is None:
                self._start_thread = Thread(target=self._start_tx, name="OmniCore TX start")
                self._start_thread.start()
            if not self._start_ready.is_set() and (closed_burst or self._queued_payload >= self._warm_frames):
                self._start_ready.set()

    def _finish_tx(self):
        api = self.device.api
        try:
            if self._tail is not None and not self.last_error:
                flags = _och.TX_END_OF_BURST | (_och.TX_START_OF_BURST if not self._burst_open else 0)
                md = _och.TxMetadata(struct_size=C.sizeof(_och.TxMetadata), flags=flags)
                sent = _och.Size()
                rc = api.send_burst(self._stream, self._tail.ctypes.data, 1, C.byref(md), C.byref(sent), 5000)
                api.check(rc, "send TX end-of-burst")
                if sent.value != 1:
                    raise RuntimeError("OCH did not accept the final TX sample")
                self._tail = None
                self._burst_open = False
                self._queued_payload += 1
        finally:
            if self._start_thread is not None:
                self._start_ready.set()
                self._start_thread.join()
        if not self._tx_started and self._queued_payload > 0 and not self.last_error:
            api.check(api.start(self._stream), "start TX")
            self._tx_started = True
        if not self._tx_started or self.last_error:
            return
        self.device.clear_tx_burst_ack()
        api.check(api.flush(self._stream, 5000), "flush TX")
        self.device.wait_tx_burst_ack(0.2)

    def _pack_slice(self, input_items, start, stop, tail_prefix=None):
        frames = (1 if tail_prefix is not None else 0) + (stop - start)
        if self.channels == 1 and tail_prefix is None:
            buf = input_items[0][start:stop]
            return np.ascontiguousarray(buf, dtype=np.complex64)
        if len(self._scratch) < frames:
            self._scratch = np.empty((frames, self.channels), dtype=np.complex64)
        buf = self._scratch[:frames]
        offset = 0
        if tail_prefix is not None:
            buf[:1] = tail_prefix
            offset = 1
        for ch, src in enumerate(input_items):
            buf[offset:, ch] = src[start:stop]
        return buf

    def _parse_tx_tags(self, count):
        if not hasattr(self, "get_tags_in_window"):
            return {}
        tags = self.get_tags_in_window(0, 0, count)
        if not tags:
            return {}
        base = self.nitems_read(0)
        rate = float(self.actual_sample_rate or self.device.sample_rate)
        events = {}
        for tag in tags:
            rel = int(tag.offset - base)
            if not 0 <= rel < count:
                continue
            key = pmt.symbol_to_string(tag.key)
            if key not in ("tx_time", "omnicore_tx_ticks", "tx_sob", "tx_eob"):
                continue
            ev = events.setdefault(rel, {})
            if key == "tx_time":
                val = tag.value
                if pmt.is_tuple(val):
                    sec = _pmt_to_int(pmt.tuple_ref(val, 0))
                    frac = pmt.to_double(pmt.tuple_ref(val, 1))
                    ev["time_ticks"] = int(round((sec + frac) * rate))
                elif pmt.is_integer(val) or pmt.is_uint64(val):
                    ev["time_ticks"] = _pmt_to_int(val)
                ev["sob"] = True
            elif key == "omnicore_tx_ticks":
                ev["time_ticks"] = _pmt_to_int(tag.value)
                ev["sob"] = True
            elif key == "tx_sob":
                if not hasattr(pmt, "to_bool") or pmt.to_bool(tag.value):
                    ev["sob"] = True
            elif key == "tx_eob":
                if not hasattr(pmt, "to_bool") or pmt.to_bool(tag.value):
                    ev["eob"] = True
        return events

    def _transfer_tagged(self, input_items, count, events):
        consumed = 0
        pos = 0
        sorted_offsets = sorted(events)
        idx = 0
        while idx < len(sorted_offsets):
            rel = sorted_offsets[idx]
            ev = events[rel]
            if ev.get("sob") and rel > pos:
                # Flush previous open burst up to rel (without keeping a tail across a new SOB).
                prev_tail = self._tail
                prev_n = int(prev_tail is not None)
                seg_frames = prev_n + (rel - pos)
                buf = self._pack_slice(input_items, pos, rel, prev_tail)
                flags = _och.TX_START_OF_BURST if not self._burst_open else 0
                accepted = self._send_burst(buf, seg_frames, flags=flags)
                if accepted < 0:
                    return consumed if consumed else -1
                if accepted == 0:
                    return consumed
                self._tail = None
                self._queued_payload += accepted
                self._burst_open = True
                got_inputs = accepted - prev_n
                consumed += got_inputs
                pos += got_inputs
                if accepted < seg_frames:
                    self._maybe_trigger_start()
                    return consumed

            # Close out any prior untagged tail right before a SOB at pos.
            if ev.get("sob") and self._tail is not None:
                flags = _och.TX_END_OF_BURST | (_och.TX_START_OF_BURST if not self._burst_open else 0)
                accepted = self._send_burst(self._tail, 1, flags=flags)
                if accepted < 0:
                    return consumed if consumed else -1
                if accepted == 0:
                    return consumed
                self._tail = None
                self._burst_open = False
                self._queued_payload += 1
                self._maybe_trigger_start(closed_burst=True)

            # Determine where this segment ends: at the next EOB (inclusive) or next SOB (exclusive) or count.
            eob_at = None
            next_sob = None
            for scan in sorted_offsets[idx:]:
                if scan > rel and events[scan].get("sob"):
                    next_sob = scan
                    break
                if events[scan].get("eob"):
                    eob_at = scan
                    break

            if eob_at is not None:
                seg_end = eob_at + 1
                prev_tail = self._tail
                prev_n = int(prev_tail is not None)
                seg_frames = prev_n + (seg_end - pos)
                buf = self._pack_slice(input_items, pos, seg_end, prev_tail)
                flags = 0
                time_ticks = 0
                if ev.get("sob") or not self._burst_open:
                    flags |= _och.TX_START_OF_BURST
                if "time_ticks" in ev:
                    flags |= _och.TX_HAS_TIME | _och.TX_START_OF_BURST
                    time_ticks = ev["time_ticks"]
                # We can attach EOB only if all seg_frames are sent; send_burst does partial sends cleanly,
                # so mark EOB and rely on accepted == seg_frames to confirm closure.
                accepted = self._send_burst(buf, seg_frames, flags=flags | _och.TX_END_OF_BURST, time_ticks=time_ticks)
                if accepted < 0:
                    return consumed if consumed else -1
                if accepted == 0:
                    return consumed
                self._tail = None
                self._queued_payload += accepted
                got_inputs = accepted - prev_n
                consumed += got_inputs
                pos += got_inputs
                if accepted == seg_frames:
                    self._burst_open = False
                    self._maybe_trigger_start(closed_burst=True)
                    while idx < len(sorted_offsets) and sorted_offsets[idx] <= eob_at:
                        idx += 1
                    continue
                self._burst_open = True
                self._maybe_trigger_start()
                return consumed

            if next_sob is not None:
                prev_tail = self._tail
                prev_n = int(prev_tail is not None)
                seg_frames = prev_n + (next_sob - pos)
                buf = self._pack_slice(input_items, pos, next_sob, prev_tail)
                flags = 0
                time_ticks = 0
                if ev.get("sob") or not self._burst_open:
                    flags |= _och.TX_START_OF_BURST
                if "time_ticks" in ev:
                    flags |= _och.TX_HAS_TIME | _och.TX_START_OF_BURST
                    time_ticks = ev["time_ticks"]
                accepted = self._send_burst(buf, seg_frames, flags=flags | _och.TX_END_OF_BURST, time_ticks=time_ticks)
                if accepted < 0:
                    return consumed if consumed else -1
                if accepted == 0:
                    return consumed
                self._tail = None
                self._queued_payload += accepted
                got_inputs = accepted - prev_n
                consumed += got_inputs
                pos += got_inputs
                if accepted == seg_frames:
                    self._burst_open = False
                    self._maybe_trigger_start(closed_burst=True)
                    while idx < len(sorted_offsets) and sorted_offsets[idx] < next_sob:
                        idx += 1
                    continue
                self._burst_open = True
                self._maybe_trigger_start()
                return consumed

            # Segment runs to end of window with no EOB yet: keep 1 sample in _tail.
            prev_tail = self._tail
            prev_n = int(prev_tail is not None)
            frames = prev_n + (count - pos) - 1
            if frames:
                buf = self._pack_slice(input_items, pos, count - 1, prev_tail)
                flags = 0
                time_ticks = 0
                if ev.get("sob") or not self._burst_open:
                    flags |= _och.TX_START_OF_BURST
                if "time_ticks" in ev:
                    flags |= _och.TX_HAS_TIME | _och.TX_START_OF_BURST
                    time_ticks = ev["time_ticks"]
                accepted = self._send_burst(buf, frames, flags=flags, time_ticks=time_ticks)
                if accepted <= 0:
                    return consumed if consumed else accepted
                self._tail = None
                self._burst_open = True
                self._queued_payload += accepted
            else:
                accepted = 0
            got_inputs = accepted - prev_n
            consumed += got_inputs
            if accepted == frames:
                self._tail = np.array([[src[count - 1] for src in input_items]], dtype=np.complex64)
                consumed += 1
            self._maybe_trigger_start()
            return consumed

        # Remaining untagged tail after final EOB if any
        if pos < count:
            prev_tail = self._tail
            prev_n = int(prev_tail is not None)
            frames = prev_n + (count - pos) - 1
            if frames:
                buf = self._pack_slice(input_items, pos, count - 1, prev_tail)
                flags = _och.TX_START_OF_BURST if not self._burst_open else 0
                accepted = self._send_burst(buf, frames, flags=flags)
                if accepted <= 0:
                    return consumed if consumed else accepted
                self._tail = None
                self._burst_open = True
                self._queued_payload += accepted
            else:
                accepted = 0
            got_inputs = accepted - prev_n
            consumed += got_inputs
            if accepted == frames:
                self._tail = np.array([[src[count - 1] for src in input_items]], dtype=np.complex64)
                consumed += 1
            self._maybe_trigger_start()
        return consumed

    def _transfer(self, input_items, output_items):
        count = len(input_items[0])
        if not count:
            return 0
        self._tx_work_calls += 1
        self._tx_work_samples += count
        if self._prefill is None:
            wire_bytes = (2 if self.device.iq_bits == 8 else 3) * self.channels
            self._mtu_frames = max(1, (self._transfer_bytes // 16384) * (16368 // wire_bytes))
            rate = self.actual_sample_rate or self.device.sample_rate
            self._warm_frames = max(self._mtu_frames, min(rate // 10, (32 << 20) // wire_bytes))
            self._prefill = (
                np.zeros((self._mtu_frames, self.channels), np.complex64)
                if self._zero_prefill
                else np.empty((0, self.channels), np.complex64)
            )
        if len(self._prefill):
            flags = _och.TX_START_OF_BURST if not self._burst_open else 0
            sent = self._send_burst(self._prefill, len(self._prefill), flags=flags)
            if sent < 0:
                return -1
            if sent:
                self._burst_open = True
                self._queued_payload += sent
            self._prefill = self._prefill[sent:]
            if len(self._prefill):
                return 0
            self._maybe_trigger_start()

        events = self._parse_tx_tags(count)
        if events:
            return self._transfer_tagged(input_items, count, events)

        # Keep exactly one real sample to carry EOB when GNU Radio announces EOF
        # via stop(). An earlier partial send must never consume its unsent suffix.
        previous = int(self._tail is not None)
        frames = previous + count - 1
        if frames:
            if self.channels == 1 and not previous:
                buf = input_items[0]
            else:
                if len(self._scratch) < frames:
                    self._scratch = np.empty((frames, self.channels), dtype=np.complex64)
                buf = self._scratch[:frames]
                if previous:
                    buf[:1] = self._tail
                for ch, src in enumerate(input_items):
                    buf[previous:, ch] = src[:count - 1]
            flags = _och.TX_START_OF_BURST if not self._burst_open else 0
            accepted = self._send_burst(buf, frames, flags=flags)
            if accepted <= 0:
                return accepted
            self._tail = None
            self._burst_open = True
            self._queued_payload += accepted
        else:
            accepted = 0
        consumed = accepted - previous
        if accepted == frames:
            self._tail = np.array([[src[count - 1] for src in input_items]], dtype=np.complex64)
            consumed += 1
        self._maybe_trigger_start()
        return consumed
